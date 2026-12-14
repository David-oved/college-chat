"""
Jokes told by the server from the jokes bank (the knowledge base category the admin edits), not written by the model. Found by use (2026-12-15): after "that's not funny"
the model sent a card with the joke's question as its title and "OK, here is another one that will really make you laugh" where the punchline should be. A plain request
for a joke ("tell me a joke", "another one", "not funny" after a joke) now gets a whole joke from the bank: setup, punchline, not one already told in this talk.
Anything more than that (a subject the bank does not have, a riddle, a joke together with a question, another language) goes to the model as before.
Pure functions, no network (tested in test_jokes.py).
"""
import random
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

_PRE = r"(?:(?:היי|אורי|נו|אז|טוב|יאללה|אוקי|אוקיי|בבקשה|אחי)[ ,!]+)*"
_ASK = r"(?:(?:תספר|ספר|תספרי|ספרי|תגיד|תן|תני|תביא|תזרוק|יש לך|אפשר|בוא נשמע|רוצה(?: לשמוע)?|אני רוצה(?: לשמוע)?)(?: לי| לנו)? )?"
_REQUEST = re.compile(
    "^" + _PRE + _ASK + r"(?:עוד )?(?:איזה |איזו )?בדיחה(?: (?:אחרת|טובה|מצחיקה|נוספת|קצרה|קרש|חדשה|יותר טובה))*"
    r"(?: (?:על |בנושא |ל)(?P<topic>[א-תa-zA-Z\- ]{2,30}?))?(?: (?:בבקשה|אורי|אחי))*[ ?!.]*$")
_MAKE_LAUGH = re.compile("^" + _PRE + r"(?:תצחיק אותי|תצחיקי אותי|תעשה לי לצחוק)[ ?!.]*$")
_MORE = re.compile("^" + _PRE + r"(?:עוד(?: (?:אחת|בדיחה|אחד))?|(?:אחת? )?(?:אחרת|נוספת)|תנסה שוב|שוב|עוד פעם|תביא עוד|עוד אחת בבקשה)[ ?!.]*$")
_NOT_FUNNY = re.compile(r"לא(?: (?:כזה|כל כך|ממש|היה|הייתה|באמת))* מצחיק|לא צחקתי|^(?:זה |זו |איזו? )?(?:בדיחה )?(?:ממש )?(?:גרוע(?:ה)?|חלש(?:ה)?|קרש|על הפנים|יבש(?:ה)?)[ ?!.]*$|בדיחה (?:גרועה|חלשה|יבשה)")

_TOPICS = (("prog", re.compile(r"תכנות|מתכנת|מחשב|קוד|moodle|מודל|באג|הנדסת תוכנה")),
           ("students", re.compile(r"סטודנט|מבחן|מבחנים|לימוד|מרצה|מרצים|תואר|סמסטר|קמפוס|אוניברסיט|מכללה")),
           ("general", re.compile(r"אבא|כלליות|כללית")))


def _head(text: Any) -> str:
    return " ".join(str(text or "").split("\n\n[")[0].split())


def request(question: Any, told_before: bool) -> Optional[Dict[str, Any]]:
    """{"topic": None|"prog"|"students"|"general", "complaint": bool} when the message is only asking for a joke, else None.
    told_before: the bot's last answer was a joke card."""
    q = _head(question)
    if not q or len(q) > 60:
        return None
    m = _REQUEST.match(q)
    if m:
        topic = m.group("topic")
        if topic:
            found = next((k for k, p in _TOPICS if p.search(topic)), None)
            return {"topic": found, "complaint": False} if found else None
        return {"topic": None, "complaint": False}
    if _MAKE_LAUGH.match(q):
        return {"topic": None, "complaint": False}
    if told_before and _MORE.match(q):
        return {"topic": None, "complaint": False}
    if told_before and _NOT_FUNNY.search(q) and len(q.split()) <= 7:
        return {"topic": None, "complaint": True}
    return None


# ---------------------------------------------------------------- the bank
_NUMBERED = re.compile(r"^\s*\d+[.)]\s+(.*\S)\s*$")
_LAST_QUOTE = re.compile(r'^(.*[:?.!"]) ("[^"]+"\.?)$')


def split_joke(line: str) -> Optional[Tuple[str, str]]:
    """(setup, punchline) of one line of the bank; None when it is not a joke with both (a riddle, a saying)."""
    s = " ".join(str(line or "").split())
    if s.startswith(("חידה", "הברקה")):
        return None
    if " || " in s:                                             # the bank's explicit form: setup || punchline [|| style,colour]
        parts = [p.strip() for p in s.split(" || ")]
        return (parts[0], parts[1]) if parts[0] and parts[1] else None
    m = _LAST_QUOTE.match(s)                                    # a dialogue: the last thing said is the punchline
    if m:
        return m.group(1).strip(), m.group(2).strip()
    if "?" in s and s.index("?") < len(s) - 1 and ':"' not in s.replace(": ", ":"):
        i = s.index("?")
        return s[:i + 1].strip(), s[i + 1:].strip()
    if ": " in s:
        a, b = s.split(": ", 1)
        return a.strip() + ":", b.strip()
    return None


def bank(chunks: Iterable[Dict[str, Any]], category: str) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    for c in chunks:
        if c.get("category") != category:
            continue
        title = str(c.get("title") or "")
        topic = "prog" if re.search(r"תכנות|מתכנת", title) else "students" if re.search(r"סטודנט|מבחנ|לימוד", title) else "general"
        for line in str(c.get("text") or "").split("\n"):
            m = _NUMBERED.match(line)
            parts = split_joke(m.group(1)) if m else None
            if parts and parts[0] and parts[1]:
                fields = [f.strip() for f in m.group(1).split(" || ")]
                look = [x.strip() for x in fields[2].split(",")] if len(fields) > 2 else []
                out.append({"topic": topic, "setup": parts[0], "punch": parts[1],
                            "style": look[0] if look else "", "color": look[1] if len(look) > 1 else ""})
    return out


def pick(jokes: List[Dict[str, str]], topic: Optional[str], told: Iterable[str], rnd=None) -> Optional[Dict[str, str]]:
    pool = [j for j in jokes if not topic or j["topic"] == topic] or list(jokes)
    if not pool:
        return None
    seen = set(told)
    fresh = [j for j in pool if j["punch"] not in seen]
    return (rnd or random).choice(fresh or pool)


def reply(joke: Dict[str, str], complaint: bool, rnd=None) -> str:
    """The whole answer: the card, built and checked like any other, and the chips."""
    from ui_blocks import encode_blocks, resolve_blocks
    blocks, _ = resolve_blocks([{"type": "joke", "title": joke["setup"], "text": joke["punch"], "style": joke.get("style") or "",
                                 "color": joke.get("color") or "orange"}], {}, "")
    if not blocks:
        return ""
    text = ""
    if complaint:
        text = (rnd or random).choice(("טוב, זו הייתה חלשה. ננסה אחרת:", "מקבל את הביקורת. עוד ניסיון:", "בסדר, זו לא עבדה. אולי זו:")) + "\n\n"
    return text + f"[[ui:{encode_blocks(blocks)}]]\n\n[[quick|עוד בדיחה|בדיחה על תכנות|בדיחה על סטודנטים]]"
