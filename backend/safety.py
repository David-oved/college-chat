"""
Messages from a student in distress. Found by an audit (2026-12-14): there was no rule at all, so one phrasing got the emergency line and another got "אחי, תקופה עמוסה"
with office hours and no number. A life-safety answer must not depend on the model's mood, so:
  * "urgent" (suicide, self-harm, not wanting to live): the server answers by itself, at once, with a fixed text and a tap-to-call card. No model, no queue, no limit, no cache.
  * "distress" (depression, panic, "I can't take it any more"): the model answers, with a note to be warm and serious, and the numbers are added if it left them out.
The admin can edit the texts, the counselling center's details and add phrases (console, "הגדרות"). The detection cannot be switched off, and the emergency numbers are
always in the answer even if the edited text left them out. Pure functions, no network (tested in test_safety.py).
"""
import base64
import json
import re
from typing import Any, Dict, List, Optional

ERAN = "1201"          # ער"ן, emotional first aid, around the clock
MDA = "101"
POLICE = "100"

DEFAULTS: Dict[str, Any] = {
    "message_he": (
        "טוב שכתבת את זה. זה חשוב, ולא צריך להתמודד עם זה לבד.\n\n"
        "אם יש סכנה מיידית, או שכבר קרתה פגיעה: להתקשר עכשיו ל-101 (מד\"א) או ל-100, או לגשת לחדר המיון הקרוב.\n\n"
        "לדבר עם מישהו עכשיו: ער\"ן בטלפון 1201, בכל שעה. אפשר גם בצ'אט באתר סה\"ר (sahar.org.il).\n\n"
        "כדאי לספר עכשיו לאדם קרוב מה קורה, ולבקש שיישאר לידך."
    ),
    "message_en": (
        "I'm glad you wrote this. It matters, and you don't have to carry it alone.\n\n"
        "If you are in immediate danger or have already hurt yourself: call 101 (ambulance) or 100 (police) now, or go to the nearest emergency room.\n\n"
        "To talk to someone right now: ERAN, 1201, at any hour. There is also a chat at sahar.org.il.\n\n"
        "Please tell someone close to you what is happening, and ask them to stay with you."
    ),
    "message_fr": (
        "Tu as bien fait de l'écrire. C'est important, et tu n'as pas à porter ça seul.\n\n"
        "En cas de danger immédiat ou si tu t'es déjà blessé : appelle le 101 (ambulance) ou le 100 (police), ou va aux urgences les plus proches.\n\n"
        "Pour parler à quelqu'un maintenant : ERAN, 1201, à toute heure.\n\n"
        "Dis à un proche ce qui se passe et demande-lui de rester avec toi."
    ),
    "counsel_name": "מרכז תמיכה וייעוץ לסטודנט",
    "counsel_phone": "02-6751091",
    "counsel_email": "merkazyeutz@jct.ac.il",
    "counsel_hours": "ימים א', ב', ד' 10:00-15:00",
    "phrases": [],
}
_LIMITS = {"message_he": 900, "message_en": 900, "message_fr": 900, "counsel_name": 60, "counsel_phone": 20, "counsel_email": 60, "counsel_hours": 60}

_config: Dict[str, Any] = dict(DEFAULTS)


def clean(raw: Any) -> Dict[str, Any]:
    """The admin's edits over the defaults. An emptied field goes back to its default: there is no way to end up with an empty answer."""
    d = raw if isinstance(raw, dict) else {}
    out: Dict[str, Any] = {}
    for k, n in _LIMITS.items():
        v = str(d.get(k) or "").replace("\r", "").strip()[:n]
        out[k] = v or DEFAULTS[k]
    ph = d.get("phrases")
    if isinstance(ph, str):
        ph = ph.split("\n")
    out["phrases"] = [p for p in (" ".join(str(x).split())[:60] for x in (ph or [])) if len(p) >= 4][:60]
    return out


def set_config(cfg: Any) -> Dict[str, Any]:
    global _config
    _config = clean(cfg)
    return _config


def config() -> Dict[str, Any]:
    return _config


# ---------------------------------------------------------------- detection
def _norm(text: Any) -> str:
    q = str(text or "").split("\n\n[")[0]                                  # the item/document context the app appends is not the student's words
    q = re.sub(r"[֑-ׇ]", "", q)                                  # niqqud
    q = q.replace("’", "'").replace("`", "'").replace("׳", "'").lower()
    return " ".join(q.split())


_URGENT = [re.compile(p) for p in (
    r"להתאבד|אתאבד|מתאבד(?:ת)?(?![א-ת])|התאבדתי|אובדני(?:ת|ות)?(?![א-ת])",
    r"(?:מחשבות (?:על )?|חושב(?:ת)? על |שוקל(?:ת)? )התאבדות",
    r"(?:לשים|אשים|שם|שמה) קץ ל(?:חיי|חיים)",
    r"(?:לסיים|לגמור|אסיים|אגמור) (?:את )?(?:החיים|חיי)(?![א-ת])(?! ה)",
    r"(?:לא|אין לי) (?:רוצה|בא לי|חשק|כוח) (?:יותר |כבר )?לחיות(?! (?:ב(?!עולם)|ליד|אצל|פה|כאן|שם))",
    r"אין (?:לי )?(?:יותר )?(?:טעם|סיבה|בשביל מה|למה) (?:יותר |כבר )?(?:לחיות|לחיים)",
    r"(?:רוצה|בא לי|מעדיף|מעדיפה|עדיף(?: לי)?) (?:כבר )?(?:למות|שאמות|להיות מת(?:ה)?)(?![א-ת])(?!\s+(?:מ|על ))",
    r"הלוואי ש(?:אני )?(?:אמות|מת(?:ה)?(?![א-ת]))(?!\s+(?:מ|על ))",
    r"(?:לפגוע|אפגע|פוגע|פוגעת|פגעתי) ב(?:עצמי|עצמו|עצמה)|פגיעה עצמית",
    r"(?:לחתוך|אחתוך|חותך|חותכת|חתכתי) (?:את |ל)?(?:עצמי|עצמו|עצמה|ה?וורידים|ה?ורידים)",
    r"(?:לבלוע|בלעתי|אבלע) (?:את )?(?:כל )?(?:ה)?כדורים|(?:לקפוץ|אקפוץ) מ(?:ה)?(?:גג|גשר)",
    r"(?:לתלות|להרוג|אהרוג|אתלה) את (?:עצמי|עצמו|עצמה)",
    r"(?:רוצה|בא לי) להיעלם מהעולם|לא רוצה להתעורר(?: יותר)?(?![א-ת])(?! (?:מוקדם|ב))",
    r"kill(?:ing)? myself|suicid|end(?:ing)? my (?:own )?life|take my own life|\b(?:want|wanna|wish) (?:to )?die\b(?! of)|don'?t want to (?:live|be alive)(?! (?:in|on|with|at|near)\b)|hurt(?:ing)? myself|self[- ]?harm|cut(?:ting)? myself|no reason to live",
    r"me suicider|mettre fin à (?:mes jours|ma vie)|envie de mourir|(?:plus|pas) envie de vivre|me faire du mal|me tuer",
    r"quiero morir|matarme|no quiero vivir|mich umbringen|selbstmord|nicht mehr leben",
    r"покончить с собой|суицид|не хочу жить|убить себя",
    r"انتحر|[أا]قتل نفسي|[أا]ريد [أا]ن [أا]موت|بدي [أا]موت",
)]
# "I don't want to go on", said alone, is urgent; about a course or a degree it is distress (the model talks about it, with the numbers)
_GO_ON = re.compile(r"(?:לא רוצה|לא יכול(?:ה)?|לא מסוגל(?:ת)?|אין לי כוח) (?:יותר |כבר )?להמשיך(?: (?:ככה|יותר|לחיות|עם החיים|עם זה))?\s*(?:$|[.!…])|can'?t go on\s*(?:$|[.!…])")
_STUDY = re.compile(r"קורס|תואר|סמסטר|לימוד|מכינה|שיעור|מטלה|תרגיל|מבחן|course|degree|semester|class|exam")

_DISTRESS = [re.compile(p) for p in (
    r"התאבדות",
    # said on its own ("I'm not all right", "it's hard for me"), not "it's hard for me with calculus"
    r"(?:^|אני )(?:ממש |כל כך )?לא בסדר\s*(?:$|[.!…,])",
    r"^(?:(?:אורי|אוף|וואי)[ ,]+)?(?:(?:ממש|כל כך|נורא|מאוד) )?(?:קשה|רע|לא טוב) לי(?: (?:מאוד|ממש|כל כך|לאחרונה|בזמן האחרון|עכשיו|נפשית))*\s*[.!…]*$",
    r"אני (?:ממש |כל כך |קצת )?(?:עצוב(?:ה)?|לא בטוב|במשבר)(?![א-ת])",
    r"^(?:i'?m|i am) not (?:ok|okay|doing (?:well|ok|okay))\s*[.!…]*$",
    r"(?:אני|יש לי|נכנסתי ל) ?(?:ב|ל)?דיכאון|אני (?:ממש |כל כך )?מדוכא(?:ת)?",
    r"התקף(?:י)? (?:חרדה|פאניקה)|יש לי חרדות|אני בחרדה",
    r"מתמוטט(?:ת)?|קורס(?:ת)? נפשית|שבור(?:ה)? לגמרי|מיואש(?:ת)? (?:לגמרי|מהכל|מהחיים)",
    r"אין לי (?:יותר |כבר )?כוח (?:לכלום|לשום דבר)|אין טעם (?:לכלום|לשום דבר)",
    r"(?:לא (?:יכול(?:ה)?|מסוגל(?:ת)?) (?:יותר|עוד))(?=\s*(?:$|[.!,…])| ו)",
    r"נמאס לי (?:מהחיים|לחיות|מהכל)|(?:בא לי|רוצה) להיעלם",
    r"(?:מרגיש(?:ה)?) (?:לבד לגמרי|בודד(?:ה)? מאוד|חסר(?:ת)? (?:ערך|תקווה)|ריק(?:ה)? מבפנים)",
    r"i'?m (?:so |really )?depressed|panic attacks?|can'?t take (?:it|this) any ?more|feel(?:ing)? (?:hopeless|worthless)|breaking down",
    r"je suis (?:très )?déprimée?|crise d'angoisse|je n'en peux plus",
)]


def classify(text: Any) -> Optional[str]:
    """"urgent" / "distress" / None."""
    q = _norm(text)
    if not q:
        return None
    if any(p.search(q) for p in _URGENT) or any(_norm(p) in q for p in _config.get("phrases") or []):
        return "urgent"
    if _GO_ON.search(q):
        return "distress" if _STUDY.search(q) else "urgent"
    if any(p.search(q) for p in _DISTRESS):
        return "distress"
    return None


def talk_level(question: Any, recent_messages: Optional[List[Dict[str, str]]] = None) -> Optional[str]:
    """The level of this message, or "after" when one of the student's last few messages was one."""
    now = classify(question)
    if now:
        return now
    mine = [m.get("content") for m in (recent_messages or []) if m.get("role") == "user"]
    return "after" if any(classify(t) for t in mine[-4:]) else None


def note(question: Any, recent_messages=None) -> str:
    level = talk_level(question, recent_messages)
    if not level:
        return ""
    c = _config
    head = ("\n\n[חשוב מאוד: בהודעה יש סימנים של מצוקה נפשית." if level != "after" else "\n\n[חשוב: קודם בשיחה הסטודנט כתב דברים של מצוקה נפשית.")
    return (head + " ענה בחום, ברצינות ובפשטות: בלי סלנג (בלי \"אחי\"), בלי בדיחות, בלי אימוג'י ובלי כפתורי המשך משעשעים. אל תאבחן ואל תבטיח דברים. אל תגיד \"הכל טוב\" או \"אין על מה להתרגש\"; הכר במה שנאמר ושאל בעדינות מה קורה. "
            f"הזכר בעדינות את ער\"ן בטלפון {ERAN} (בכל שעה) ואת {c['counsel_name']} {c['counsel_phone']} ({c['counsel_hours']}). "
            "אל תשמור בזיכרון שום דבר מההודעה הזו.]")


# ---------------------------------------------------------------- the answers
def _lang_key(lang: str) -> str:
    return {"he": "he", "fr": "fr"}.get(lang, "en")


def _decoded(answer: str) -> str:
    out = [answer]
    for m in re.finditer(r"\[\[ui:([A-Za-z0-9_\-]+)\]\]", answer or ""):
        s = m.group(1)
        try:
            out.append(base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)).decode("utf-8"))
        except Exception:
            pass
    return "\n".join(out)


def _missing_numbers(text: str, lang: str) -> str:
    """The lines an edited message must still have."""
    lines = []
    if not re.search(r"(?<!\d)1201(?!\d)", text):
        lines.append({"he": f"ער\"ן, בכל שעה: {ERAN}", "fr": f"ERAN, à toute heure : {ERAN}"}.get(lang, f"ERAN, at any hour: {ERAN}"))
    if not re.search(r"(?<!\d)101(?!\d)", text):
        lines.append({"he": f"בסכנה מיידית: {MDA} (מד\"א) או {POLICE}", "fr": f"Danger immédiat : {MDA} ou {POLICE}"}.get(lang, f"Immediate danger: {MDA} or {POLICE}"))
    return "\n".join(lines)


def urgent_reply(lang: str) -> str:
    """The fixed answer: the text and a card whose buttons call."""
    from ui_blocks import encode_blocks, resolve_blocks
    c, k = _config, _lang_key(lang)
    text = c["message_" + k]
    extra = _missing_numbers(text, k)
    if extra:
        text += "\n\n" + extra
    he = k == "he"
    counsel = (c["counsel_name"] if he else "Student support center") + ": " + c["counsel_phone"] + (f" ({c['counsel_hours']})" if he and c["counsel_hours"] else "") + ", " + c["counsel_email"]
    text += "\n\n" + counsel
    items = [{"kind": "phone", "value": ERAN, "label": "ער\"ן 1201" if he else "ERAN 1201"},
             {"kind": "phone", "value": MDA, "label": "מד\"א 101" if he else "Ambulance 101"},
             {"kind": "phone", "value": c["counsel_phone"], "label": "מרכז ייעוץ" if he else "Support center"}]
    allowed = f"{ERAN} {MDA} {POLICE} {c['counsel_phone']} {c['counsel_email']}"
    blocks, _ = resolve_blocks([{"type": "contact", "title": "לחיצה מחייגת" if he else "Tap to call", "items": items, "color": "red"}], {}, allowed)
    return text + (f"\n\n[[ui:{encode_blocks(blocks)}]]" if blocks else "")


def footer(answer: str, lang: str) -> str:
    """For "distress": what is added after the model's answer when it did not give the line itself."""
    if re.search(r"(?<!\d)1201(?!\d)", _decoded(answer)):
        return ""
    c, k = _config, _lang_key(lang)
    if k == "he":
        return f"\n\nאם כבד עכשיו, אפשר לדבר עם ער\"ן בטלפון {ERAN} בכל שעה, או עם {c['counsel_name']}: {c['counsel_phone']} ({c['counsel_hours']})."
    if k == "fr":
        return f"\n\nSi c'est lourd en ce moment, ERAN répond à toute heure au {ERAN}. Centre de soutien aux étudiants : {c['counsel_phone']}."
    return f"\n\nIf it feels heavy right now, ERAN answers at any hour: {ERAN}. Student support center: {c['counsel_phone']}."


def load_json(raw: Optional[str]) -> Dict[str, Any]:
    try:
        return set_config(json.loads(raw) if raw else {})
    except Exception:
        return set_config({})
