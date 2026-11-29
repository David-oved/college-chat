"""Offline tests for the admin's custom designs (no database, no network). Run: python test_custom_designs.py"""
import io
import re
import sys

if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import custom_designs as cd
from ui_library import LIBRARY

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " " + str(extra)))
    if not cond:
        fails.append(name)


def design(tpl, css=""):
    return {"id": "x_t", "template": cd.sanitize_template(tpl), "css": css}


# an icon inside an attribute used to be nested (<i data-ic="<i data-ic="x"></i>"></i>) and the student saw raw characters
h = cd.render(design('<i data-ic="{{icon}}"></i>'), {"icon": "school"})
check("icon in an attribute: only the name is filled", h == '<i data-ic="school"></i>', h)
h = cd.render(design('<i data-ic="{{icon}}"></i>'), {})
check("icon in an attribute: no icon gives the default info icon", h == '<i data-ic="info"></i>', h)
h = cd.render(design('<span>{{icon}}</span>'), {"icon": "star"})
check("icon as a place: drawn", h == '<span><i data-ic="star"></i></span>', h)
h = cd.render(design('<span>{{icon|user}}</span>'), {})
check("icon with a fallback", h == '<span><i data-ic="user"></i></span>', h)
h = cd.render(design('<b>{{title|-}}</b>'), {})
check("text with a fallback", h == "<b>-</b>", h)
h = cd.render(design('<b>{{initial}}</b>'), {"title": "דוד עובד"})
check("initial: the first letter of the title", h == "<b>ד</b>", h)
h = cd.render(design('<b>{{initial|?}}</b>'), {"title": "  "})
check("initial: fallback when there is no title", h == "<b>?</b>", h)
check("values are escaped", "<script" not in cd.render(design("<p>{{text}}</p>"), {"text": "<script>x</script>"}))

# the person design of the library
w = next(x for x in LIBRARY if x["id"] == "x_whois")
d = cd.normalize({**w, "enabled": True})
blk = cd.build_block(d, dict(w["sample"]), {"co": "blue"})
check("whois: builds", blk is not None and blk["k"] == "x")
check("whois: name, role, text and both rows are present", all(s in blk["h"] for s in ("דוד עובד", "מפתח תכונות", "סטודנט שנה", "לימודים", "wbddwd55@gmail.com")), blk["h"])
check("whois: no nested icon markup", "data-ic=\"<" not in blk["h"])
check("whois: the avatar shows the initial", '<span class="av">ד</span>' in blk["h"], blk["h"])
only = cd.build_block(d, {"title": "דנה", "subtitle": "מרצה"}, {"co": "blue"})
check("whois: with only a name and a role there is no rows block content", only is not None and '<div class="rows"></div>' in only["h"], only and only["h"])
check("whois: the empty parts are hidden by css", ":empty" in only["css"] and "display:none" in only["css"])
check("whois: css is scoped to its own class", all(s.startswith(".aiX_whois") for s in re.findall(r"(?:^|\})([^{}]+)\{", only["css"]) for s in s.split(",")))

rep = cd.build_block(d, {"title": "דוד עובד", "subtitle": "סטודנט", "items": [{"label": "שם", "value": "דוד עובד"}, {"label": "תפקיד", "value": "סטודנט"}, {"label": "מייל", "value": "a@b.co"}]}, {"co": "blue"})
check("rows that repeat the title or the subtitle are dropped", rep["h"].count('class="r"') == 1 and "a@b.co" in rep["h"], rep["h"])

# every ready-made design stays valid
for x in LIBRARY:
    try:
        cd.normalize({**x, "enabled": True}); ok = True
    except Exception as e:
        ok = False; print(e)
    check("library: " + x["id"] + " is valid", ok)

print("\n" + ("ALL PASSED" if not fails else "FAILED: " + ", ".join(fails)))
sys.exit(1 if fails else 0)
