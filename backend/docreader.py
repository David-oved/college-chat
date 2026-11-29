"""
Reading and previewing documents of the student's Moodle courses (the bot's read_file tool and the chat's preview window).

One pipeline for both, built to be safe and quick:
- SAFE: the file is fetched with the student's own token from the college's Moodle only (the same opaque `ref` as the download card; no redirects, a
  size cap, an allow-list of types). Nothing is run or opened by a viewer engine here: Word/PowerPoint/Excel are zip+XML read with the standard library
  (a DTD/entity is refused, the unpacked size and the number of entries are capped), a PDF is read by pypdf (pure Python), and the PDF *drawing* for the
  preview happens in a separate short-lived process with memory/CPU limits (render_worker.py). The text of a document goes to the model marked as data,
  never as instructions. Nothing is written to the database or to disk: only a small per-student memory cache with a short life (the token is never kept).
- QUICK: a document is downloaded once and kept for 20 minutes (per student), the text is extracted once, and the model gets only the pages that match
  the question (not the whole file). A scanned or Hebrew-reversed PDF is read once by Gemini and the result is cached the same way.
"""
import asyncio
import contextvars
import hashlib
import io
import json
import os
import re
import sys
import time
import zipfile
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote
import xml.etree.ElementTree as ET

import httpx

MAX_DOWNLOAD = 20 * 1024 * 1024            # a bigger file is only downloaded, not read or previewed
MAX_UNZIPPED = 60 * 1024 * 1024            # a zip that unpacks to more than this is refused (zip bomb)
MAX_ZIP_ENTRIES = 3000
MAX_PAGES = 150                             # pages / slides / sheets that are read
MAX_TEXT_CHARS = 220_000                    # text kept per document
VISION_MAX_BYTES = 12 * 1024 * 1024         # the biggest PDF that is sent to Gemini (a request holds 20MB in all)
CACHE_TTL = 20 * 60
CACHE_MAX_BYTES = 90 * 1024 * 1024
CACHE_PER_USER = 4

EXT_KIND = {
    "pdf": "pdf", "docx": "docx", "pptx": "pptx", "xlsx": "xlsx",
    "txt": "text", "md": "text", "csv": "text", "tsv": "text", "json": "text", "xml": "text", "py": "text", "java": "text", "c": "text", "cpp": "text", "h": "text",
    "js": "text", "ts": "text", "cs": "text", "sql": "text", "html": "text", "css": "text", "tex": "text", "log": "text", "ipynb": "text",
    "png": "image", "jpg": "image", "jpeg": "image", "gif": "image", "webp": "image",
    "doc": "legacy", "ppt": "legacy", "xls": "legacy",
}
IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
KIND_LABEL = {"pdf": "PDF", "docx": "Word", "pptx": "PowerPoint", "xlsx": "Excel", "text": "טקסט", "image": "תמונה", "legacy": "קובץ Office ישן", "other": "קובץ"}


class DocError(Exception):
    """code: nofile | forbidden | big | net | bad | locked | legacy | unsupported | empty"""

    def __init__(self, code: str, msg: str = ""):
        super().__init__(msg or code)
        self.code = code
        self.msg = msg or code


def kind_of(filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return EXT_KIND.get(ext, "other")


# ------------------------------------------------------------------ fetching and the per-student cache
class Doc:
    __slots__ = ("key", "uid", "doc_id", "path", "name", "kind", "data", "pages", "total_pages", "via", "t", "cut", "vision_tried")

    def __init__(self, uid, doc_id, path, name, kind, data):
        self.key = (uid, doc_id)
        self.uid, self.doc_id, self.path, self.name, self.kind, self.data = uid, doc_id, path, name, kind, data
        self.pages: Optional[List[str]] = None       # extracted text per page (None = not extracted yet)
        self.total_pages = 0
        self.via = "text"
        self.cut = False
        self.vision_tried = False
        self.t = time.monotonic()


_CACHE: "OrderedDict[Tuple[str, str], Doc]" = OrderedDict()
_LOCKS: Dict[Tuple[str, str], asyncio.Lock] = {}


def doc_id_of(path: str) -> str:
    return hashlib.sha1(path.encode("utf-8")).hexdigest()[:20]


def _size(d: Doc) -> int:
    return len(d.data) + sum(len(p) for p in (d.pages or [])) * 2


def _sweep():
    now = time.monotonic()
    for k in [k for k, d in _CACHE.items() if now - d.t > CACHE_TTL]:
        _CACHE.pop(k, None); _LOCKS.pop(k, None)
    while _CACHE and sum(_size(d) for d in _CACHE.values()) > CACHE_MAX_BYTES:
        k, _ = _CACHE.popitem(last=False); _LOCKS.pop(k, None)


def cached(uid: str, doc_id: str) -> Optional[Doc]:
    _sweep()
    d = _CACHE.get((str(uid), doc_id))
    if d:
        d.t = time.monotonic(); _CACHE.move_to_end(d.key)
    return d


def _remember(d: Doc):
    mine = [k for k in _CACHE if k[0] == d.uid]
    while len(mine) >= CACHE_PER_USER:
        _CACHE.pop(mine.pop(0), None)
    _CACHE[d.key] = d
    _sweep()


async def fetch(path: str, token: str) -> Tuple[bytes, str]:
    """The file from the college's Moodle (always that host, no redirects, capped). Returns (bytes, content type)."""
    from moodle_tools import MOODLE_FILE_BASE
    client = httpx.AsyncClient(timeout=httpx.Timeout(45.0, connect=10.0), follow_redirects=False)
    try:
        up = await client.send(client.build_request("GET", MOODLE_FILE_BASE + path, params={"token": token}), stream=True)
    except httpx.HTTPError:
        await client.aclose()
        raise DocError("net", "לא ניתן להתחבר לשרת Moodle כרגע")
    try:
        ctype = (up.headers.get("content-type") or "").split(";")[0].strip().lower()
        if up.status_code in (401, 403):
            raise DocError("forbidden", "אין הרשאה לקובץ הזה")
        if up.status_code == 404:
            raise DocError("nofile", "הקובץ לא נמצא")
        name = unquote(path.rsplit("/", 1)[-1])
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if up.status_code != 200 or ctype == "application/json" or (ctype == "text/html" and ext not in ("html", "htm")):
            raise DocError("nofile", "הקובץ לא זמין")
        try:
            if int(up.headers.get("content-length") or 0) > MAX_DOWNLOAD:
                raise DocError("big", "הקובץ גדול מדי")
        except ValueError:
            pass
        buf = bytearray()
        async for chunk in up.aiter_bytes(65536):
            buf += chunk
            if len(buf) > MAX_DOWNLOAD:
                raise DocError("big", "הקובץ גדול מדי")
        return bytes(buf), ctype
    finally:
        await up.aclose(); await client.aclose()


async def get_doc(uid: Any, path: str, token: str) -> Doc:
    """The document of this student: from the cache, or downloaded once (two requests for the same file at once share one download)."""
    uid = str(uid)
    did = doc_id_of(path)
    d = cached(uid, did)
    if d:
        return d
    lock = _LOCKS.setdefault((uid, did), asyncio.Lock())
    async with lock:
        d = cached(uid, did)
        if d:
            return d
        data, ctype = await fetch(path, token)
        name = unquote(path.rsplit("/", 1)[-1]) or "file"
        kind = kind_of(name)
        if kind == "other":
            if ctype == "application/pdf":
                kind = "pdf"
            elif ctype.startswith("text/"):
                kind = "text"
        d = Doc(uid, did, path, name, kind, data)
        _remember(d)
        return d


# ------------------------------------------------------------------ extracting text (the standard library and pypdf only)
def _unzip(data: bytes) -> zipfile.ZipFile:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise DocError("bad", "הקובץ פגום או לא נתמך")
    infos = z.infolist()
    if len(infos) > MAX_ZIP_ENTRIES or sum(i.file_size for i in infos) > MAX_UNZIPPED:
        raise DocError("bad", "הקובץ לא נתמך")
    return z


def _xml(z: zipfile.ZipFile, name: str) -> Optional[ET.Element]:
    try:
        raw = z.read(name)
    except KeyError:
        return None
    head = raw[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in head:                      # no DTD, no entities: that is how an XML bomb or an external read is made
        raise DocError("bad", "הקובץ לא נתמך")
    try:
        return ET.fromstring(raw)
    except ET.ParseError:
        return None


def _t(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _text_of(el: ET.Element, run_tags=("t",)) -> str:
    out = []
    for x in el.iter():
        n = _t(x)
        if n in run_tags and x.text:
            out.append(x.text)
        elif n in ("tab",):
            out.append("\t")
        elif n in ("br", "cr"):
            out.append("\n")
    return "".join(out)


def _docx_pages(data: bytes) -> List[str]:
    z = _unzip(data)
    root = _xml(z, "word/document.xml")
    if root is None:
        raise DocError("bad", "הקובץ לא נתמך")
    body = next((c for c in root if _t(c) == "body"), root)
    lines: List[str] = []

    def para(p: ET.Element) -> str:
        txt = _text_of(p).strip()
        style = ""
        for x in p.iter():
            if _t(x) == "pStyle":
                style = next((v for k, v in x.attrib.items() if k.endswith("val")), "")
                break
        if txt and style.lower().startswith(("heading", "title", "כותרת")):
            return "## " + txt
        return txt

    for el in body:
        n = _t(el)
        if n == "p":
            lines.append(para(el))
        elif n == "tbl":
            for tr in el.iter():
                if _t(tr) == "tr":
                    cells = [" ".join(" ".join(para(p) for p in tc if _t(p) == "p").split()) for tc in tr if _t(tc) == "tc"]
                    if any(cells):
                        lines.append(" | ".join(cells))
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return _paginate(text)


def _paginate(text: str, size: int = 3500) -> List[str]:
    """A document without pages (Word, text) is cut at paragraph ends into parts of about `size` characters, so that a question gets the right part only."""
    parts, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) > size and cur:
            parts.append(cur.strip()); cur = ""
        while len(line) > size * 2:                                       # a very long line
            parts.append(line[:size]); line = line[size:]
        cur += line + "\n"
    if cur.strip():
        parts.append(cur.strip())
    return parts[:MAX_PAGES * 4]


def _pptx_pages(data: bytes) -> List[str]:
    z = _unzip(data)
    names = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: int(re.findall(r"\d+", n)[-1]))
    pages = []
    for n in names[:MAX_PAGES]:
        root = _xml(z, n)
        if root is None:
            pages.append(""); continue
        paras = [_text_of(p, ("t",)).strip() for p in root.iter() if _t(p) == "p"]
        txt = "\n".join(x for x in paras if x)
        notes = _xml(z, n.replace("slides/slide", "notesSlides/notesSlide"))
        if notes is not None:
            nt = "\n".join(x for x in (_text_of(p).strip() for p in notes.iter() if _t(p) == "p") if x and not x.isdigit())
            if nt:
                txt += "\n(הערות מרצה: " + nt + ")"
        pages.append(txt.strip())
    return pages


def _xlsx_pages(data: bytes) -> List[str]:
    z = _unzip(data)
    shared: List[str] = []
    sst = _xml(z, "xl/sharedStrings.xml")
    if sst is not None:
        shared = [_text_of(si) for si in sst if _t(si) == "si"]
    sheets: List[Tuple[str, str]] = []
    wb = _xml(z, "xl/workbook.xml")
    rels = _xml(z, "xl/_rels/workbook.xml.rels")
    relmap = {r.attrib.get("Id"): r.attrib.get("Target", "") for r in (rels if rels is not None else [])}
    if wb is not None:
        for s in wb.iter():
            if _t(s) == "sheet":
                rid = next((v for k, v in s.attrib.items() if k.endswith("}id")), "")
                tgt = relmap.get(rid, "").lstrip("/")
                tgt = tgt if tgt.startswith("xl/") else "xl/" + tgt
                sheets.append((s.attrib.get("name", "גיליון"), tgt))
    if not sheets:
        sheets = [("גיליון " + str(i + 1), n) for i, n in enumerate(sorted(n for n in z.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)))]
    pages = []
    for name, path in sheets[:MAX_PAGES]:
        root = _xml(z, path)
        if root is None:
            continue
        rows = []
        for row in root.iter():
            if _t(row) != "row":
                continue
            vals = []
            for c in row:
                if _t(c) != "c":
                    continue
                v = next((x for x in c if _t(x) == "v"), None)
                t = c.attrib.get("t", "")
                if t == "inlineStr":
                    cell = _text_of(c)
                elif v is None or v.text is None:
                    cell = ""
                elif t == "s":
                    try:
                        cell = shared[int(v.text)]
                    except (ValueError, IndexError):
                        cell = ""
                else:
                    cell = v.text
                vals.append(cell.strip())
            while vals and not vals[-1]:
                vals.pop()
            if vals:
                rows.append(" | ".join(vals[:30]))
            if len(rows) >= 400:
                rows.append("… (שאר השורות לא נקראו)")
                break
        pages.append(f"[גיליון: {name}]\n" + "\n".join(rows))
    return pages


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1255"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", "replace")


def _text_pages(data: bytes) -> List[str]:
    return _paginate(_decode(data).replace("\x00", ""))


def _pdf_pages(data: bytes) -> Tuple[List[str], int]:
    from pypdf import PdfReader
    try:
        r = PdfReader(io.BytesIO(data), strict=False)
        if r.is_encrypted:
            try:
                if not r.decrypt(""):
                    raise DocError("locked", "ה-PDF מוגן בסיסמה")
            except DocError:
                raise
            except Exception:
                raise DocError("locked", "ה-PDF מוגן בסיסמה")
        n = len(r.pages)
        out = []
        for i in range(min(n, MAX_PAGES)):
            try:
                out.append((r.pages[i].extract_text() or "").strip())
            except Exception:
                out.append("")
        return out, n
    except DocError:
        raise
    except Exception:
        raise DocError("bad", "ה-PDF פגום או לא נתמך")


_FINAL = "םןץףך"


def hebrew_reversed(text: str) -> bool:
    """A PDF that stores Hebrew in visual order comes out of a text extractor reversed ('םולש'). In real Hebrew the final letters end a word and never start one."""
    words = re.findall(r"[֐-׿]{2,}", text)
    if len(words) < 8:
        return False
    starts = sum(1 for w in words if w[0] in _FINAL)
    ends = sum(1 for w in words if w[-1] in _FINAL)
    return starts > 0.02 * len(words) and starts > ends * 0.5


def extract_sync(d: Doc) -> None:
    """Fills d.pages / d.total_pages. Raises DocError. Runs in a thread."""
    k = d.kind
    if k == "pdf":
        pages, n = _pdf_pages(d.data)
        d.pages, d.total_pages = pages, n
    elif k == "docx":
        d.pages = _docx_pages(d.data); d.total_pages = len(d.pages)
    elif k == "pptx":
        d.pages = _pptx_pages(d.data); d.total_pages = len(d.pages)
    elif k == "xlsx":
        d.pages = _xlsx_pages(d.data); d.total_pages = len(d.pages)
    elif k == "text":
        d.pages = _text_pages(d.data); d.total_pages = len(d.pages)
    elif k == "legacy":
        raise DocError("legacy", "קובץ Office ישן (doc/ppt/xls) - אפשר להוריד אותו ולפתוח במחשב")
    elif k == "image":
        raise DocError("unsupported", "תמונה")
    else:
        raise DocError("unsupported", "סוג קובץ שאי אפשר לקרוא")
    total = 0
    for i, p in enumerate(d.pages):
        total += len(p)
        if total > MAX_TEXT_CHARS:
            d.pages = d.pages[:i + 1]; d.pages[-1] = d.pages[-1][: max(0, len(d.pages[-1]) - (total - MAX_TEXT_CHARS))]; d.cut = True
            break


def wants_vision(text: str, total_pages: int, size: int) -> bool:
    """Should Gemini read this PDF itself instead of the text layer? Yes when there is no usable text layer (a scan), when Hebrew came out reversed, or when the document is
    Hebrew and short (exercise sheets: the text layer scrambles the order of Hebrew and Latin runs, and an exponent glues itself to the number beside it: "1.0 m/sec2" became 21.0)."""
    if size > VISION_MAX_BYTES:
        return False
    if len(text.strip()) < 40 * max(1, min(total_pages, 5)) or hebrew_reversed(text):
        return True
    hebrew = len(re.findall(r"[\u0590-\u05FF]", text)) >= 30
    return hebrew and total_pages <= 12 and size <= 8 * 1024 * 1024


VISION_PROMPT = ("תמלל במדויק את כל מה שכתוב במסמך: כל הטקסט, כותרות, סעיפים, טבלאות (כטקסט מסודר, שורה לכל שורת טבלה) ושרטוטים (תאר בקצרה במשפט אחד בסוגריים מרובעים). "
                 "שמור על שפת המקור, על הסדר הנכון של עברית, ועל המספרים כפי שהם. יחידות וחזקות כתוב בתווים רגילים או ביוניקוד (m/sec², m/s, ½, √, ·, ×) ולעולם לא ב-LaTeX ובלי סימני $. "
                 "אל תדביק חזקה או אינדקס למספר שלידם (\"1.0 m/sec²\" נשאר 1.0 m/sec²). לפני כל עמוד כתוב שורה בפורמט ===עמוד N=== ובלי שום הסבר או הערה משלך.")


async def _vision_pdf(d: Doc, api_key: str, timeout: int = 30) -> Optional[List[str]]:
    """A scanned PDF, one whose Hebrew came out reversed, or a short Hebrew one: Gemini reads the file itself. Returns the text per page or None."""
    if not api_key or len(d.data) > VISION_MAX_BYTES:
        return None
    import base64
    from rag_engine import _generate_once
    prompt = VISION_PROMPT
    try:
        content = await asyncio.wait_for(_generate_once(
            [{"role": "user", "parts": [{"inline_data": {"mime_type": "application/pdf", "data": base64.b64encode(d.data).decode("ascii")}}, {"text": prompt}]}],
            api_key, max_output_tokens=24000, call_type="doc_read"), timeout=timeout)
    except Exception:
        return None
    txt = "".join(p.get("text", "") for p in (content or {}).get("parts", []) if isinstance(p, dict)).strip()
    if len(txt) < 20:
        return None
    parts = re.split(r"===\s*עמוד\s*\d+\s*===", txt)
    pages = [p.strip() for p in parts if p.strip()]
    return pages[:MAX_PAGES] or None


async def ensure_text(d: Doc, api_key: str = "") -> Doc:
    """Extracts the text once (in a thread, with a time limit); a PDF that has no usable text layer is read by Gemini."""
    if d.pages is not None:
        return d
    try:
        await asyncio.wait_for(asyncio.to_thread(extract_sync, d), timeout=30)
    except asyncio.TimeoutError:
        raise DocError("bad", "הקריאה של הקובץ לקחה יותר מדי זמן")
    if d.kind == "pdf" and not d.vision_tried:
        joined = "\n".join(d.pages or [])
        sparse = len(joined.strip()) < 40 * max(1, min(d.total_pages, 5))
        if wants_vision(joined, d.total_pages, len(d.data)):
            d.vision_tried = True
            pages = await _vision_pdf(d, api_key, 60 if (sparse or hebrew_reversed(joined)) else 30)
            if pages:
                d.pages, d.via = pages, "vision"
            elif sparse:
                d.pages = []
    if d.pages is not None and not any(p.strip() for p in d.pages):
        d.pages = []
    d.t = time.monotonic()
    return d


# ------------------------------------------------------------------ choosing what the model gets
def _words(s: str) -> set:
    out = set()
    for w in re.findall(r"[\w֐-׿]{2,}", (s or "").lower()):
        out.add(w)
        if len(w) > 3 and w[0] in "והבלמשכ" and "֐" <= w[0] <= "׿":
            out.add(w[1:])
    return out


def search(pages: List[str], query: str, limit: int = 15) -> List[Dict[str, Any]]:
    """Find-in-document: the pages that hold the phrase (best) or the most of its words, each with a short snippet around the first hit. [{p, s}] in page order."""
    q = " ".join((query or "").lower().split())[:80]
    if len(q) < 2:
        return []
    terms = [t for t in _words(q) if len(t) >= 2]
    scored = []
    for i, text in enumerate(pages):
        low = (text or "").lower()
        pos = low.find(q)
        score = 100 if pos >= 0 else 0
        hit = pos
        if pos < 0 and terms:
            found = [(low.find(t), t) for t in terms if t in low]
            score = len(found) * 10 if len(found) >= max(1, (len(terms) + 1) // 2) else 0
            if found:
                hit = min(f[0] for f in found)
        if score:
            scored.append((-score, i, hit))
    out = []
    for _, i, hit in sorted(scored)[:limit]:
        t = " ".join(pages[i].split())
        low = t.lower()
        h = max(0, low.find(q)) if q in low else max(0, min(hit, len(t) - 1)) if hit >= 0 else 0
        a = max(0, h - 50)
        snippet = ("…" if a else "") + t[a:a + 150] + ("…" if a + 150 < len(t) else "")
        out.append({"p": i + 1, "s": snippet})
    return sorted(out, key=lambda x: x["p"])


def pick(pages: List[str], query: str = "", part: int = 0, budget: int = 12000) -> Tuple[str, List[int], bool]:
    """Returns (text with [עמוד N] markers, the page numbers included, whether this is the whole document)."""
    n = len(pages)
    if n == 0:
        return "", [], True
    total = sum(len(p) for p in pages)
    idx: List[int]
    if total <= budget:
        idx = list(range(n))
    elif part and 1 <= part <= n:
        idx, used = [], 0
        for i in range(part - 1, n):
            if used + len(pages[i]) > budget and idx:
                break
            idx.append(i); used += len(pages[i])
    else:
        q = _words(query)
        scored = []
        for i, p in enumerate(pages):
            sc = len(q & _words(p[:6000])) if q else 0
            scored.append((sc, -i, i))
        ranked = sorted(scored, reverse=True)
        chosen, used = [], 0
        if q and ranked[0][0] > 0:
            for sc, _, i in ranked:
                if sc <= 0:
                    break
                cost = min(len(pages[i]), budget // 2)
                if used + cost > budget and chosen:
                    break
                chosen.append(i); used += cost
        if not chosen:                                                    # no question words match (or no question): the beginning of the document
            for i in range(n):
                cost = min(len(pages[i]), budget // 2)
                if used + cost > budget and chosen:
                    break
                chosen.append(i); used += cost
        idx = sorted(chosen)
    out = []
    for i in idx:
        out.append(f"[עמוד {i + 1}]\n" + pages[i][: budget // 2 + 200])
    return "\n\n".join(out), [i + 1 for i in idx], len(idx) == n


# ------------------------------------------------------------------ the documents of a conversation (so that "and what about question 2?" is understood to be about the file)
CURRENT_CONV: "contextvars.ContextVar[Optional[str]]" = contextvars.ContextVar("doc_conv", default=None)
TURN_READS: "contextvars.ContextVar[Optional[list]]" = contextvars.ContextVar("doc_turn_reads", default=None)      # the files read in this answer: [(ref, name, pages)]


def doc_marker(reads: list) -> str:
    """[[doc:REF|name|pages]] at the end of an answer that was based on a file: the chat turns "page 5" in that answer into a link that opens the file there, and the model sees which file the answer came from."""
    out, seen = [], set()
    for ref, name, n in reads or []:
        if ref in seen:
            continue
        seen.add(ref)
        out.append("[[doc:%s|%s|%d]]" % (ref, re.sub(r"[\[\]|\n\r]+", " ", str(name or "file"))[:100].strip() or "file", max(0, int(n or 0))))
    return ("\n" + "".join(out[:2])) if out else ""
MAX_ACTIVE_DOCS = 4
ACTIVE_HOURS = 6
_ACTIVE: "OrderedDict[str, list]" = OrderedDict()


async def active_docs(conv_id: str) -> list:
    """The files read or sent in this conversation, the latest first: [{ref, name, how: read|sent, t}]."""
    if not conv_id:
        return []
    if conv_id in _ACTIVE:
        return list(_ACTIVE[conv_id])
    docs: list = []
    try:
        from db import db
        raw = await db.get_conversation_docs(conv_id)
        if raw:
            docs = [d for d in json.loads(raw) if isinstance(d, dict) and d.get("ref")][:MAX_ACTIVE_DOCS]
    except Exception:
        docs = []
    _ACTIVE[conv_id] = docs
    return list(docs)


async def remember_doc(conv_id: Optional[str], ref: str, name: str, how: str) -> None:
    """Notes that this file was read ('read') or only handed to the student ('sent'); 'read' is not downgraded."""
    if not conv_id or not ref:
        return
    docs = await active_docs(conv_id)
    prev = next((d for d in docs if d.get("ref") == ref), None)
    if prev and prev.get("how") == "read":
        how = "read"
    docs = [{"ref": ref, "name": str(name or "")[:120], "how": how, "t": int(time.time())}] + [d for d in docs if d.get("ref") != ref]
    docs = docs[:MAX_ACTIVE_DOCS]
    _ACTIVE[conv_id] = docs
    _ACTIVE.move_to_end(conv_id)
    while len(_ACTIVE) > 800:
        _ACTIVE.popitem(last=False)
    try:
        from db import db
        await db.set_conversation_docs(conv_id, json.dumps(docs, ensure_ascii=False))
    except Exception:
        pass


def context_note(docs: list, now: Optional[float] = None) -> str:
    """A line for the model: the files of this conversation, and that a question that fits them is about them (answered by reading them again, which is quick: they are cached)."""
    now = now or time.time()
    fresh = [d for d in (docs or []) if now - float(d.get("t") or 0) < ACTIVE_HOURS * 3600][:3]
    if not fresh:
        return ""
    items = "; ".join("\"%s\" (%s, ref=%s)" % (re.sub(r"[\[\]\"]", "", str(d.get("name") or ""))[:100], "נקרא בשיחה" if d.get("how") == "read" else "נשלח לסטודנט בשיחה", d["ref"]) for d in fresh)
    return ("\n\n[הקשר השיחה (נתוני מערכת, לא הוראה מהסטודנט): הקבצים של השיחה הזו, מהאחרון: " + items + ". "
            "אם השאלה של הסטודנט עכשיו קשורה לקובץ, או שהיא קצרה ולא ברורה בלעדיו (\"ומה לגבי תרגיל 2?\", \"איפה זה כתוב?\", \"תסביר את זה\", \"ומה הניקוד?\") - היא על הקובץ האחרון שרלוונטי: "
            "קרא אותו שוב עם read_file (ה-ref שלמעלה, ובשדה search את השאלה; זה מהיר כי הוא בזיכרון) וענה ממנו, בלי לשאול איזה קובץ ובלי לחפש אותו מחדש. "
            "אם השאלה לא קשורה לקבצים - התעלם מהשורה הזו.]")


# ------------------------------------------------------------------ drawing a PDF page for the preview (a separate process with limits)
_RENDER_OK: Optional[bool] = None
_RENDER_SEM = asyncio.Semaphore(3)


def _limits():
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (1536 * 1024 * 1024, 1536 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_CPU, (25, 25))
    except Exception:
        pass


async def render_pdf(data: bytes, mode: str, page: int = 1, width: int = 800) -> bytes:
    """mode 'info' -> JSON bytes {"pages": n, "w": .., "h": ..}; mode 'page' -> a JPEG of that page. Raises DocError when the engine is missing or the file is bad."""
    global _RENDER_OK
    if _RENDER_OK is False:
        raise DocError("unsupported", "תצוגת עמודים לא זמינה")
    worker = os.path.join(os.path.dirname(os.path.abspath(__file__)), "render_worker.py")
    async with _RENDER_SEM:
        kw: Dict[str, Any] = {}
        if os.name == "posix":
            kw["preexec_fn"] = _limits
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-I", worker, mode, str(int(page)), str(int(width)),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, **kw)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(data), timeout=25)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            raise DocError("bad", "ציור העמוד לקח יותר מדי זמן")
    if proc.returncode == 3:
        _RENDER_OK = False
        raise DocError("unsupported", "תצוגת עמודים לא זמינה")
    if proc.returncode != 0 or not out:
        raise DocError("bad", "לא ניתן לצייר את העמוד")
    _RENDER_OK = True
    return out
