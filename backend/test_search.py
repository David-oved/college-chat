"""Offline regression tests for the pure parts of the knowledge search (no database, no network).
Run: python test_search.py"""
import io
import sys

if hasattr(sys.stdout, "buffer"):                        # the Windows console code page cannot print Russian / Arabic
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import rag_engine as r

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " " + str(extra)))
    if not cond:
        fails.append(name)


# ---- follow-up questions are searched together with the question before them
check("follow-up: short Hebrew", r.contextual_query("ומה לגבי ההרשמה אליהם?", "מה המחירים של מעונות רווקים בקמפוס לב") is not None)
check("follow-up: English", "dorms" in (r.contextual_query("and how much does it cost?", "Tell me about the dorms at Lev campus") or ""))
check("follow-up: French", r.contextual_query("et quel est le prix ?", "Parle-moi des résidences") is not None)
check("follow-up: Russian", r.contextual_query("а сколько это стоит", "Расскажи про общежитие") is not None)
check("follow-up: pronoun in a longer question", r.contextual_query("מתי היא פתוחה בימי שישי בערב", "איפה הספרייה") is not None)
check("follow-up: a full new question is NOT mixed with the old one", r.contextual_query("מה ההבדל בין מדעי המחשב להנדסת תוכנה מבחינת נקודות זכות ומשך", "מה המחירים של המעונות") is None)
check("follow-up: nothing before it", r.contextual_query("ומה העלות", "") is None)
check("follow-up: the card marker of the previous message is cut", "[" not in (r.contextual_query("ואיך נרשמים", "שעות הספרייה\n\n[הסטודנט לחץ על פריט]") or ""))
check("follow-up: same text twice -> None", r.contextual_query("שעות הספרייה", "שעות הספרייה") is None)

# ---- merging result lists
a = [{"id": 1, "title": "a"}, {"id": 2, "title": "b"}]
b = [{"id": 2, "title": "b"}, {"id": 3, "title": "c"}, {"id": 4, "title": "d"}]
m = r.merge_chunk_lists(a, b, limit=5)
check("merge: best of each first, no duplicates", [x["id"] for x in m] == [1, 2, 3, 4], m)
check("merge: the limit", len(r.merge_chunk_lists(a, b, limit=2)) == 2)
check("merge: empty lists", r.merge_chunk_lists([], []) == [])

# ---- several topics in one question, in other languages
t = r.split_topics("How do I get to Lev campus and what is the dorm policy?")
check("topics: English two questions", len(t) == 2, t)
t = r.split_topics("Comment venir au campus et quelles sont les règles des résidences ?")
check("topics: French two questions", len(t) == 2, t)
t = r.split_topics("Как добраться до кампуса и какие правила в общежитии?")
check("topics: Russian two questions", len(t) == 2, t)
t = r.split_topics("How much does tuition cost and where can I park")
check("topics: English without a question mark", len(t) == 2, t)
check("topics: one English question stays whole", r.split_topics("How do I register for the second exam date?") == ["How do I register for the second exam date?"])
check("topics: 'and' inside one topic stays whole", len(r.split_topics("What are the library opening hours and rules")) == 1)
check("topics: the student's own data is not searched", r.split_topics("What are my grades and how much is tuition") == ["What are my grades and how much is tuition"], r.split_topics("What are my grades and how much is tuition"))
check("topics: Hebrew is as before", len(r.split_topics("איך מגיעים לקמפוס ומה מדיניות המעונות")) == 2)

# ---- the answer is written in the language of the question (a Russian question was once answered in Hebrew)
for q, want in [("Как оплатить обучение?", "Russian"), ("كيف أسجل في الدراسة؟", "Arabic"), ("Comment payer les frais ?", "Français"), ("How do I pay tuition", "English"),
                ("¿Cómo puedo pagar la matrícula?", "same language"), ("Wie bezahle ich die Studiengebühren", "same language"), ("如何缴纳学费", "same language"),
                ("እንዴት መመዝገብ እችላለሁ", "Amharic")]:
    note = r._answer_language_note(q)
    check("language note: " + q, want in note, note[:80])
check("language note: Hebrew gets none", r._answer_language_note("איך משלמים שכר לימוד") == "")
check("language note: only numbers get none", r._answer_language_note("12345 ?") == "")
check("language note: the card marker is not part of the question", r._answer_language_note("איך משלמים\n\n[Как оплатить]") == "")

# ---- the words of a question that a chunk must contain to be lifted (hybrid search)
from db import Database
qw = Database.query_words
check("query words: question words are dropped, the names stay", "לוסיה" in qw("מי זו לוסיה קמינוס") and "קמינוס" in qw("מי זו לוסיה קמינוס") and "מי" not in qw("מי זו לוסיה קמינוס") and "זו" not in qw("מי זו לוסיה קמינוס"))
check("query words: Hebrew prefixes are also tried off", "ספרייה" in qw("מה שעות הפתיחה בספרייה") and "בספרייה" in qw("מה שעות הפתיחה בספרייה"))
check("query words: GTA 6 keeps its name", "gta" in qw("מה זה GTA 6"))
check("query words: nothing to search for gives nothing", qw("מה זה") == [] and qw("") == [])
check("query words: no wildcard characters get through", all("%" not in w and "_" not in w for w in qw("100% שכר_לימוד")))


# ---- jokes come in a random order (a model asked for "a joke" takes the first one)
import random as _r
jk = {"category": "בדיחות והומור", "title": "t", "text": "מאגר בדיחות.\n1. אלף\n2. בית\n3. גימל\n4. דלת\n5. הא\nהנחיה: ספר אחת."}
orders = set()
for seed in range(30):
    out = r.shuffle_jokes(jk, _r.Random(seed))["text"].split("\n")
    orders.add(out[1])
    if seed < 2:
        check("jokes: header, closing line and numbers stay (seed %d)" % seed, out[0] == "מאגר בדיחות." and out[-1] == "הנחיה: ספר אחת." and sorted(x.split(". ", 1)[1] for x in out[1:6]) == ["אלף", "בית", "גימל", "דלת", "הא"] and [x.split(".")[0] for x in out[1:6]] == ["1", "2", "3", "4", "5"])
check("jokes: the first joke changes between requests", len(orders) >= 3, orders)
check("jokes: other categories are untouched", r.shuffle_jokes({"category": "מעונות", "text": "1. א\n2. ב\n3. ג"})["text"] == "1. א\n2. ב\n3. ג")
check("jokes: a chunk without a list is untouched", r.shuffle_jokes({"category": "בדיחות והומור", "text": "רק טקסט"})["text"] == "רק טקסט")

# ---- greetings and thanks in every language are not searched
for w in ["היי", "תודה רבה", "thanks a lot", "Hello!", "merci beaucoup", "Привет", "спасибо большое", "شكرا", "مرحبا!", "السلام عليكم", "bonsoir", "good morning"]:
    check("smalltalk: " + w, r._is_smalltalk(w))
for w in ["מה שעות הספרייה", "thanks for the library hours, but when does it close", "спасибо, а где парковка", "Hello, how do I register?"]:
    check("not smalltalk: " + w, not r._is_smalltalk(w))

# jokes are told only when one was asked for
for w in ["ספר לי בדיחה", "תצחיק אותי", "משהו מצחיק", "יש לך חידה?", "תספר בדיחה על מתכנתים", "tell me a joke", "make me laugh", "raconte une blague", "расскажи анекдот"]:
    check("asks for a joke: " + w, r.wants_joke(w), w)
for w in ["תגיד אבא שלך גנן?", "יש לי קראש עליו", "איך להתחיל איתו בשיעור", "אתה מצחיק", "מה שעות הספרייה", "למה", "עוד אחת"]:
    check("does not ask for a joke: " + w, not r.wants_joke(w), w)
import base64 as _b64, json as _json
_blk = _b64.urlsafe_b64encode(_json.dumps({"b": [{"k": "joke", "s": "laugh", "ti": "x", "tx": "y"}]}).encode()).decode().rstrip("=")
check("the last message was a joke card", r.last_bot_told_joke([{"role": "user", "content": "ספר בדיחה"}, {"role": "assistant", "content": "[[ui:" + _blk + "]]"}]))
check("the last message was not a joke card", not r.last_bot_told_joke([{"role": "assistant", "content": "[[ui:" + _blk + "]]"}, {"role": "user", "content": "תודה"}, {"role": "assistant", "content": "בכיף"}]))

# banter gets a short warm text answer, with no cards
for w in ["תגיד אבא שלך גנן?", "יש לי קראש על דוד", "מי רווק פה", "do you have a girlfriend", "אתה נשוי?"]:
    check("banter: " + w, r.is_banter(w), w)
for w in ["מה שעות הספרייה", "איך נרשמים לקורס", "מי זה דוד", "ספר לי בדיחה", "אני רוצה ליצור קשר עם המזכירות", "תן לי את המייל של דוד"]:
    check("not banter: " + w, not r.is_banter(w), w)
_bh = [{"role": "user", "content": "יש לי קראש על דוד"}, {"role": "assistant", "content": "חח"}]
check("banter: a pointing-back question after banter", r.is_banter("איך להתחיל איתו בשיעור?", _bh))
check("banter: a pointing-back question without banter before it is not", not r.is_banter("איפה אפשר למצוא אותו", [{"role": "user", "content": "מה שעות הספרייה"}]))
check("banter: a joke request about it is a joke request", not r.is_banter("ספר לי בדיחה על רווקים"))
_jh = [{"role": "user", "content": "ספר בדיחה על רווקים"}, {"role": "assistant", "content": "[[ui:" + _blk + "]]"}]
check("banter: another one after a joke about bachelors is not banter", not r.is_banter("עוד אחת", _jh))
check("banter note names no cards and no contact details", "בלי show_ui" in r.banter_note("יש לי קראש על דוד") and r.banter_note("מה שעות הספרייה") == "")
check("the user turn carries the banter note", "בלי show_ui" in r._build_chat_user_turn("יש לי קראש על דוד", [], "", None, "", []).split("שאלת הסטודנט (הנוכחית)")[1])

# a question that cannot be understood without the conversation is read together with the last messages
for w in ["למה", "ולמה?", "איך", "אז למה", "למה זה", "תסביר", "תרחיב קצת", "עוד", "why?", "how", "ומה עם ההרשמה", "מה זה אומר", "איפה זה", "pourquoi", "почему"]:
    check("needs context: " + w, r.needs_context(w), w)
for w in ["מה שעות הספרייה", "איך נרשמים לקורס מבוא", "כמה עולה שכר לימוד", "when does the semester start", "מה ההבדל בין מדעי המחשב להנדסת תוכנה"]:
    check("stands alone: " + w, not r.needs_context(w), w)
hist = [{"role": "user", "content": "מה השם שלך"}, {"role": "assistant", "content": "קוראים לי אורי."}]
nt = r.followup_note("למה", hist)
check("follow-up note names the last question and the last answer", "מה השם שלך" in nt and "קוראים לי אורי" in nt and "בלי לשאול מה הוא התכוון" in nt, nt)
check("no note for a whole question", r.followup_note("מה שעות הספרייה", hist) == "")
check("no note without a conversation", r.followup_note("למה", []) == "")
check("the user turn carries the note next to the question", "קוראים לי אורי" in r._build_chat_user_turn("למה", [], "", None, "", hist).split("שאלת הסטודנט (הנוכחית)")[1])

# the bot's own name as a vocative is smalltalk, not a question about a person named Uri
for w in ["ממצב אורי", "מה המצב אורי", "מה נשמע אורי", "היי אורי", "אורי", "שלום אורי!", "hi Uri", "how are you Uri", "what's up", "ça va Uri ?", "מה קורה אחי", "מה המצב כפרה"]:
    check("smalltalk with the bot's name: " + w, r._is_smalltalk(w))
for w in ["מי זה אורי", "מה אורי עושה בלב", "למה קוראים לך אורי", "who is Uri", "אורי מה שעות הפתיחה של הספרייה"]:
    check("not smalltalk (a real question): " + w, not r._is_smalltalk(w))

print("\n" + ("ALL PASSED" if not fails else "FAILED: " + ", ".join(fails)))
sys.exit(1 if fails else 0)
