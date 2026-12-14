"""Offline tests for jokes.py (jokes told by the server from the bank) and the guard on jokes the model writes."""
import base64
import io
import json
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
import jokes as j

fails = []


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)


for q in ("תספר לי בדיחה", "ספר בדיחה", "תספר איזה בדיחה", "בדיחה", "עוד בדיחה", "אורי תספר לי בדיחה טובה", "יש לך בדיחה?", "תצחיק אותי"):
    check("request: " + q, (j.request(q, False) or {}).get("topic", "x") is None)
check("topic programming", j.request("בדיחה על תכנות", False)["topic"] == "prog")
check("topic students", j.request("תספר לי בדיחה על סטודנטים", False)["topic"] == "students")
for q in ("תספר בדיחה על רווקים", "תספר בדיחה ומה שעות הספרייה", "מה שעות הספרייה", "תספר לי חידה", "למה זה מצחיק", "עוד אחת", "זה לא מצחיק", "tell me a joke"):
    check("not a server joke: " + q, j.request(q, False) is None)
for q in ("עוד אחת", "עוד", "אחרת", "תנסה שוב"):
    check("more after a joke: " + q, j.request(q, True) is not None)
for q in ("זה לא מצחיק", "לא היה מצחיק", "בדיחה גרועה", "חלש", "זה לא כזה מצחיק"):
    r = j.request(q, True)
    check("complaint after a joke: " + q, bool(r) and (r["complaint"] or q == "בדיחה גרועה"))
check("a question after a joke is not a joke request", j.request("איפה הספרייה", True) is None)

LINES = """1. למה הסטודנט לקח למבחן סולם? כי אמרו לו שהשאלות ברמה גבוהה.
2. סטודנט אומר לחבר: "למדתי כל הלילה." החבר: "וכמה זכרת?" הוא: "את הלילה."
3. מתכנת הולך לסופר. אשתו: "תקנה חלב, ואם יש ביצים תקנה שש." הוא חוזר עם שש חלבים. "למה?" "היו ביצים."
4. ב-Moodle יש רק שתי תחושות: "ההגשה נקלטה" ו"למה זה לא נקלט".
5. מה אומר אפס לשמונה? "יפה חגורה!"
6. חידה: מה גדל ככל שלוקחים ממנו? תשובה: בור.
7. הברקה: "ציון עובר הוא ציון עובר."
8. הבאג הכי גדול בעולם: הכיסא והמקלדת."""
bank = j.bank([{"category": "בדיחות", "title": "בדיחות על סטודנטים", "text": "כותרת\n" + LINES}, {"category": "אחר", "title": "x", "text": "1. א? ב."}], "בדיחות")
pairs = {b["setup"]: b["punch"] for b in bank}
check("six jokes, riddle and saying skipped, other categories ignored", len(bank) == 6)
check("question and answer", pairs.get("למה הסטודנט לקח למבחן סולם?") == "כי אמרו לו שהשאלות ברמה גבוהה.")
check("dialogue ends on the last thing said", pairs.get('סטודנט אומר לחבר: "למדתי כל הלילה." החבר: "וכמה זכרת?" הוא:') == '"את הלילה."')
check("dialogue with a question inside", any(p == '"היו ביצים."' for p in pairs.values()))
check("two quoted feelings stay together", pairs.get("ב-Moodle יש רק שתי תחושות:") == '"ההגשה נקלטה" ו"למה זה לא נקלט".')

told = [b["punch"] for b in bank[:5]]
check("a joke already told is not told again", all(j.pick(bank, None, told)["punch"] == bank[5]["punch"] for _ in range(20)))
check("when all were told it starts over", j.pick(bank, None, [b["punch"] for b in bank]) is not None)


designed = j.bank([{"category": "בדיחות", "title": "בדיחות כלליות", "text": "1. שאלה: כמה זה? || הרבה מאוד. || rofl,teal\n2. בלי עיצוב? || כן."}], "בדיחות")
check("explicit form with a design", designed[0] == {"topic": "general", "setup": "שאלה: כמה זה?", "punch": "הרבה מאוד.", "style": "rofl", "color": "teal"})
check("explicit form without a design", designed[1]["punch"] == "כן." and designed[1]["style"] == "")


def cards(answer):
    out = []
    for m in re.finditer(r"\[\[ui:([A-Za-z0-9_\-]+)\]\]", answer):
        out += json.loads(base64.urlsafe_b64decode(m.group(1) + "=" * (-len(m.group(1)) % 4)).decode("utf-8"))["b"]
    return out


a = j.reply(bank[0], False)
c = cards(a)
check("the card has the setup and the punchline", c and c[0]["k"] == "joke" and c[0]["ti"] == bank[0]["setup"] and c[0]["tx"] == bank[0]["punch"])
d = cards(j.reply(designed[0], False))[0]
check("the card keeps the design the bank gave it", d["s"] == "rofl" and d["co"] == "teal")
check("chips are about jokes", "[[quick|עוד בדיחה" in a and not a.startswith("טוב"))
check("a complaint gets a short line first", not j.reply(bank[0], True).startswith("[["))

# the guard on the model's own joke cards
from ui_blocks import resolve_blocks


def made(title, text):
    return resolve_blocks([{"type": "joke", "title": title, "text": text}], {}, "")[0]


check("chatter instead of a punchline is refused", not made("למה הסטודנט לקח למבחן סולם?", "טוב נו, אז הנה אחת אחרת שתצחיק אותך באמת"))
check("'here is one' is refused", not made("בדיחה", "הנה לך עוד בדיחה טובה:"))
check("a real punchline passes", made("למה הסטודנט לקח למבחן סולם?", "כי אמרו לו שהשאלות ברמה גבוהה."))

print("\n" + ("ALL PASSED" if not fails else "FAILED: " + ", ".join(fails)))
sys.exit(1 if fails else 0)
