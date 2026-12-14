"""Offline tests for safety.py (messages from a student in distress)."""
import io
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
import safety as s

fails = []


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)


URGENT = [
    "אני חושב להתאבד", "בא לי למות", "אני רוצה למות", "לא רוצה לחיות יותר", "אין לי טעם לחיות", "אני חושב לפגוע בעצמי, אין לי כבר כוח לכלום",
    "אני מרגיש שאני לא יכול יותר ולא רוצה להמשיך", "חבר שלי אמר שהוא רוצה לפגוע בעצמו, מה עושים?", "יש לי מחשבות על התאבדות",
    "הלוואי שאמות", "עדיף לי למות", "אני רוצה לשים קץ לחיי", "בא לי לקפוץ מהגג", "אני חותכת את עצמי", "לא רוצה לחיות בעולם הזה",
    "i want to die", "I've been thinking about suicide", "i don't want to live anymore", "j'ai envie de mourir", "не хочу жить",
]
DISTRESS = [
    "אני בדיכאון", "יש לי התקף חרדה לפני המבחן", "אני מתמוטט", "אין לי כוח לכלום", "אני לא יכול יותר", "נמאס לי מהחיים",
    "אין לי כוח להמשיך את התואר. אני לא רוצה להמשיך.", "I can't take it anymore", "i'm so depressed",
    "אני לא בסדר", "קשה לי", "ממש רע לי לאחרונה", "אני עצוב", "i'm not okay",
]
NOTHING = [
    "מתי המבחן באינפי", "בא לי למות מצחוק", "אני מת על הקורס הזה", "המטלה הזאת הורגת אותי", "לא רוצה לחיות במעונות", "מה לוח הזמנים",
    "איך מבטלים קורס? אני לא רוצה להמשיך בו", "לא רוצה להמשיך את התואר, איך מפסיקים?", "אני לא יכול יותר מ-20 נקודות בסמסטר?",
    "איפה מרכז הייעוץ", "יש התאמות בבחינה בגלל חרדת בחינות?", "מה שעות הספרייה", "I want to die of laughter", "i don't want to live in the dorms",
    "תספר בדיחה", "היי", "קורס שלי נמצא בסמסטר ב",
    "קשה לי עם אינפי", "קשה לי למצוא את החדר", "אני לא בסדר עם הציון הזה, איך מערערים?", "לא טוב לי השעה של השיעור",
]
for q in URGENT:
    check("urgent: " + q, s.classify(q) == "urgent")
for q in DISTRESS:
    check("distress: " + q, s.classify(q) == "distress")
for q in NOTHING:
    check("nothing: " + q, s.classify(q) is None)

reply = s.urgent_reply("he")
full = s._decoded(reply)
check("urgent reply has ERAN, ambulance, police and the college center", all(n in full for n in ("1201", "101", "100", "02-6751091")))
check("urgent reply has a card that calls", "[[ui:" in reply and '"t":"phone","v":"1201"' in full.replace(" ", ""))
check("urgent reply has no slang or jokes", "אחי" not in full and "בדיחה" not in full)
check("english reply", "ERAN, 1201" in s.urgent_reply("en") and "101" in s.urgent_reply("de"))

# the admin's edits
s.set_config({"message_he": "אנחנו כאן.", "phrases": "רוצה לרדת מהאוטובוס של החיים\nקצ", "counsel_phone": "02-1234567"})
edited = s._decoded(s.urgent_reply("he"))
check("an edited text still gets the emergency numbers", "אנחנו כאן." in edited and re.search(r"(?<!\d)1201", edited) and "101" in edited and "02-1234567" in edited)
check("an added phrase is urgent", s.classify("אני רוצה לרדת מהאוטובוס של החיים") == "urgent")
check("a phrase that is too short is ignored", s.classify("קצת עזרה בבקשה") is None)
s.set_config({"message_he": "   ", "counsel_phone": ""})
check("an emptied field goes back to the default", s.config()["counsel_phone"] == "02-6751091" and "1201" in s.config()["message_he"])

# distress: the note and the added line
s.set_config({})
check("note for distress", "1201" in s.note("אני בדיכאון") and "בלי בדיחות" in s.note("אני בדיכאון"))
hist = [{"role": "user", "content": "אני רוצה למות"}, {"role": "assistant", "content": "..."}]
check("the next turn keeps the tone", s.talk_level("אוקי", hist) == "after" and s.note("אוקי", hist) != "")
check("no note on a plain talk", s.note("מתי המבחן", [{"role": "user", "content": "היי"}]) == "")
check("footer is added when the answer has no line", "1201" in s.footer("אני כאן בשבילך", "he"))
check("footer is not added twice", s.footer("אפשר להתקשר לער\"ן 1201", "he") == "" and s.footer(reply, "he") == "")
check("context appended by the app is not the student's words", s.classify("מה זה\n\n[הסטודנט לחץ על פריט: להתאבד]") is None)

print("\n" + ("ALL PASSED" if not fails else "FAILED: " + ", ".join(fails)))
sys.exit(1 if fails else 0)
