"""Offline tests for reading documents (no network, no database). Run: python test_docreader.py"""
import asyncio
import io
import sys
import zipfile

if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import docreader as dr

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " " + str(extra)))
    if not cond:
        fails.append(name)


def zipped(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for k, v in files.items():
            z.writestr(k, v)
    return b.getvalue()


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
DOCX = zipped({"word/document.xml": f'<?xml version="1.0"?><w:document {W}><w:body>'
               '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>תרגיל 3 - רקורסיה</w:t></w:r></w:p>'
               '<w:p><w:r><w:t>כתבו פונקציה שמחשבת עצרת.</w:t></w:r></w:p>'
               '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>שאלה</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>ניקוד</w:t></w:r></w:p></w:tc></w:tr>'
               '<w:tr><w:tc><w:p><w:r><w:t>1</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>40</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
               '</w:body></w:document>'})
d = dr.Doc("u", "x", "p/a.docx", "a.docx", "docx", DOCX)
dr.extract_sync(d)
t = "\n".join(d.pages)
check("docx: heading, paragraph and table rows are read", "## תרגיל 3 - רקורסיה" in t and "כתבו פונקציה שמחשבת עצרת." in t and "שאלה | ניקוד" in t and "1 | 40" in t, t)

A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
PPTX = zipped({
    "ppt/slides/slide1.xml": f'<p:sld xmlns:p="p" {A}><a:p><a:r><a:t>מבוא לגרפים</a:t></a:r></a:p></p:sld>',
    "ppt/slides/slide2.xml": f'<p:sld xmlns:p="p" {A}><a:p><a:r><a:t>אלגוריתם דייקסטרה</a:t></a:r></a:p></p:sld>',
    "ppt/slides/slide10.xml": f'<p:sld xmlns:p="p" {A}><a:p><a:r><a:t>סיכום</a:t></a:r></a:p></p:sld>',
    "ppt/notesSlides/notesSlide2.xml": f'<p:notes xmlns:p="p" {A}><a:p><a:r><a:t>להדגים על הלוח</a:t></a:r></a:p></p:notes>'})
d = dr.Doc("u", "x", "p/a.pptx", "a.pptx", "pptx", PPTX)
dr.extract_sync(d)
check("pptx: slides in numeric order with notes", d.pages[0] == "מבוא לגרפים" and "דייקסטרה" in d.pages[1] and "להדגים על הלוח" in d.pages[1] and d.pages[2] == "סיכום" and len(d.pages) == 3, d.pages)

S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
XLSX = zipped({
    "xl/workbook.xml": f'<workbook {S}><sheets><sheet name="ציונים" sheetId="1" r:id="rId1"/></sheets></workbook>',
    "xl/_rels/workbook.xml.rels": '<Relationships xmlns="r"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
    "xl/sharedStrings.xml": f'<sst {S}><si><t>שם</t></si><si><t>דנה</t></si></sst>',
    "xl/worksheets/sheet1.xml": f'<worksheet {S}><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><v>95</v></c></row><row r="2"><c r="A2" t="s"><v>1</v></c><c r="B2"><v>88</v></c></row></sheetData></worksheet>'})
d = dr.Doc("u", "x", "p/a.xlsx", "a.xlsx", "xlsx", XLSX)
dr.extract_sync(d)
check("xlsx: sheet name and rows", "[גיליון: ציונים]" in d.pages[0] and "שם | 95" in d.pages[0] and "דנה | 88" in d.pages[0], d.pages)

# hostile files
try:
    dr.extract_sync(dr.Doc("u", "x", "p", "a.docx", "docx", zipped({"word/document.xml": '<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaa">]><w:document xmlns:w="w"><w:body/></w:document>'})))
    ok = False
except dr.DocError:
    ok = True
check("xml with a DTD/entity is refused", ok)
try:
    dr.extract_sync(dr.Doc("u", "x", "p", "a.docx", "docx", b"not a zip at all"))
    ok = False
except dr.DocError as e:
    ok = e.code == "bad"
check("a broken file gives a clean error", ok)
big = io.BytesIO()
with zipfile.ZipFile(big, "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("word/document.xml", b"0" * (dr.MAX_UNZIPPED + 10))
try:
    dr.extract_sync(dr.Doc("u", "x", "p", "a.docx", "docx", big.getvalue()))
    ok = False
except dr.DocError:
    ok = True
check("a zip that unpacks too big is refused", ok)
try:
    dr.extract_sync(dr.Doc("u", "x", "p", "a.doc", "legacy", b"x"))
    ok = False
except dr.DocError as e:
    ok = e.code == "legacy"
check("an old .doc is told so", ok)

# text files: utf-8 and the old Hebrew code page
d = dr.Doc("u", "x", "p", "a.txt", "text", "שלום עולם\nשורה שנייה".encode("cp1255"))
dr.extract_sync(d)
check("text: cp1255 is decoded", "שלום עולם" in d.pages[0], d.pages)
d = dr.Doc("u", "x", "p", "a.py", "text", "print('שלום')".encode("utf-8"))
dr.extract_sync(d)
check("text: utf-8 is decoded", "שלום" in d.pages[0])

# Hebrew that came out reversed
check("reversed Hebrew is detected", dr.hebrew_reversed(" ".join(["םולש", "םיילשורי", "ןוחטב", "ףסכ", "ךלמ", "ןתנ", "םידמול", "םיטנדוטס", "הרואל"] * 2)))
check("normal Hebrew is not flagged", not dr.hebrew_reversed(" ".join(["שלום", "ירושלים", "בטחון", "כסף", "מלך", "נתן", "לומדים", "סטודנטים", "לאורך"] * 2)))
check("short text is never flagged", not dr.hebrew_reversed("םולש"))

# choosing the pages for a question
pages = [("עמוד %d: " % i) + ("מילים כלליות " * 120) for i in range(1, 21)]
pages[6] += " אלגוריתם דייקסטרה למסלולים קצרים"
txt, nums, whole = dr.pick(pages, "מה זה דייקסטרה", 0, 6000)
check("pick: the page that matches the question is included", 7 in nums and not whole and "דייקסטרה" in txt, nums)
check("pick: the budget is respected", len(txt) < 6000 + 2000, len(txt))
txt, nums, whole = dr.pick(pages, "", 0, 6000)
check("pick: no question gives the beginning", nums[0] == 1 and not whole)
txt, nums, whole = dr.pick(pages, "", 15, 6000)
check("pick: part continues from a page", nums[0] == 15, nums)
txt, nums, whole = dr.pick(["קצר"], "x", 0, 6000)
check("pick: a short document is whole", whole and nums == [1])

# a PDF (needs PyMuPDF to be made here; the server reads it with pypdf and draws it in render_worker)
try:
    import pymupdf as fitz
    doc = fitz.open()
    pg = doc.new_page()
    pg.insert_text((72, 72), "Hello document reading test", fontsize=14)
    pdf = doc.tobytes()
    d = dr.Doc("u", "x", "p/a.pdf", "a.pdf", "pdf", pdf)
    dr.extract_sync(d)
    check("pdf: text is read with pypdf", "Hello document reading test" in d.pages[0] and d.total_pages == 1, d.pages)
    info = asyncio.run(dr.render_pdf(pdf, "info"))
    check("render worker: info", b'"pages": 1' in info, info)
    jpg = asyncio.run(dr.render_pdf(pdf, "page", 1, 600))
    check("render worker: a JPEG of the page", jpg[:3] == b"\xff\xd8\xff" and len(jpg) > 2000, jpg[:10])
    try:
        asyncio.run(dr.render_pdf(b"%PDF-garbage", "page", 1, 600)); ok = False
    except dr.DocError:
        ok = True
    check("render worker: a broken file gives a clean error", ok)
except ImportError:
    print("SKIP pdf tests (no PyMuPDF here)")

# the cache is per student
async def cache_test():
    d1 = dr.Doc("u1", dr.doc_id_of("a/b.pdf"), "a/b.pdf", "b.pdf", "pdf", b"123")
    dr._remember(d1)
    return dr.cached("u1", dr.doc_id_of("a/b.pdf")) is d1 and dr.cached("u2", dr.doc_id_of("a/b.pdf")) is None
check("cache: another student never gets it", asyncio.run(cache_test()))

print("\n" + ("ALL PASSED" if not fails else "FAILED: " + ", ".join(fails)))
sys.exit(1 if fails else 0)
