"""A short-lived cache of finished answers to questions that students ask again and again ("when is the library open", "how much is tuition").

Why: every answer costs the model (a few seconds, and the shared Gemini quota). When many students ask the same thing at once - the first week of the semester, an exam
announcement - the quota and the queue to the model are what run out first, not the server. A cached answer is sent at once and costs nothing.

What is cached (the rules are strict, because one student's answer is sent to another):
 - only a plain college-information question: not a greeting, a joke, banter, a question that points back to the conversation ("why?"), a question about the student's
   own data (courses, grades, deadlines), or one that came from pressing an item of a card;
 - only an answer that was written from the college knowledge base, with no personal tool used (no Moodle, no memory), in a conversation that had no earlier messages, for a student
   with no memories, and that does not contain the student's name;
 - for TTL seconds (15 minutes) and never past an admin change: any successful admin write (knowledge, rules, designs...) empties it.
In memory of the one server process. With more than one instance the cache would have to move to a shared store (Redis); until then each instance has its own, which is only a smaller cache.
"""
import os
import re
import time
import unicodedata
from collections import OrderedDict
from typing import Optional

TTL = int(os.getenv("ANSWER_CACHE_TTL", "900"))
MAX_ENTRIES = 500
MAX_QUESTION = 200
MIN_QUESTION = 6

_NIQQUD = re.compile(r"[֑-ׇ]")
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)
_VOCATIVE = re.compile(r"^(?:אוריי|אורי|uri|ori)[\s,!.?]+", re.I)
_PERSONAL_TOOL_OK = {"search_college_info", "show_ui"}
_STATUS_OK = {"kb", "kbdone", "think", "write", "visual", "queue"}


def normalize(question: str) -> str:
    q = unicodedata.normalize("NFKC", str(question or "")).lower()
    q = _NIQQUD.sub("", q)
    q = _VOCATIVE.sub("", q.strip())
    q = _PUNCT.sub(" ", q)
    return " ".join(q.split())


def key_for(question: str, ctx, lang: str, connected: bool) -> Optional[str]:
    """The cache key of a question that may be answered from the cache, or None when it must always go to the model."""
    import rag_engine as r
    if ctx or "\n\n[" in str(question or ""):
        return None
    head = str(question or "").strip()
    if not (MIN_QUESTION <= len(head) <= MAX_QUESTION):
        return None
    if r._is_smalltalk(head) or r.wants_joke(head) or r.is_banter(head) or r.needs_context(head):
        return None
    if connected:
        route = r.personal_route(head, True)
        if route["skip_kb"] or route["tools"]:
            return None
    if r._PERSONAL.search(head):                      # "my grades", "my courses": his own data, never shared
        return None
    n = normalize(head)
    if len(n) < MIN_QUESTION:
        return None
    return (str(lang or "he")[:2]) + "|" + n


def personal_event(token: str) -> bool:
    """True when a status event of the stream shows that the answer used something personal (a Moodle tool, the memory)."""
    import json
    try:
        ev = json.loads(token[1:-1])
    except Exception:
        return True
    s = ev.get("s")
    if s == "tool":
        return ev.get("name") not in _PERSONAL_TOOL_OK
    return s not in _STATUS_OK


_FAIL = re.compile(r"^(?:לא הצלחתי|שגיאה|המערכת בעומס|התשובה התעכבה|אירעה שגיאה|מצטער|השרתים של ה-AI|the answer took too long|something went wrong)", re.I)
_MARKERS = re.compile(r"\[\[[^\]]*\]\]")


def storable(answer: str, username: str, had_history: bool, had_memories: bool, had_kb: bool) -> bool:
    """Whether a finished answer may be kept for other students."""
    if had_history or had_memories or not had_kb:
        return False
    text = str(answer or "")
    if len(text.strip()) < 20 or any(m in text for m in ("[[file:", "[[doc:", "[[poll:")):
        return False
    plain = _MARKERS.sub("", text).strip()
    if not plain and "[[ui:" not in text:
        return False
    if _FAIL.match(plain):
        return False
    low = text.lower()
    for w in re.split(r"[\s_]+", str(username or "")):
        if len(w) >= 2 and not w.isdigit() and w.lower() not in ("moodle",) and w.lower() in low:
            return False                              # the student's name in the answer: it is his answer, not everybody's
    return True


class AnswerCache:
    def __init__(self, ttl: int = TTL, max_entries: int = MAX_ENTRIES):
        self.ttl, self.max = ttl, max_entries
        self._d: "OrderedDict[str, tuple]" = OrderedDict()
        self.hits = 0
        self.stores = 0

    def get(self, key: Optional[str]) -> Optional[str]:
        if not key:
            return None
        item = self._d.get(key)
        if not item:
            return None
        if item[0] < time.time():
            self._d.pop(key, None)
            return None
        self._d.move_to_end(key)
        self.hits += 1
        return item[1]

    def put(self, key: Optional[str], answer: str):
        if not key or not answer:
            return
        self._d[key] = (time.time() + self.ttl, answer)
        self._d.move_to_end(key)
        self.stores += 1
        while len(self._d) > self.max:
            self._d.popitem(last=False)

    def clear(self):
        self._d.clear()

    def __len__(self):
        return len(self._d)


ANSWER_CACHE = AnswerCache()
