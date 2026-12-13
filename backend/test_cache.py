"""Offline tests of the answer cache and the line to the model (no database, no network). Run: python test_cache.py"""
import asyncio
import io
import sys
import time

if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import answer_cache as ac
import rag_engine as r

fails = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else " " + str(extra)))
    if not cond:
        fails.append(name)


# ---- which questions may be answered from the cache
k = ac.key_for("מה שעות הפתיחה של הספרייה?", None, "he", True)
check("a plain college question has a key", bool(k), k)
check("the same question written differently has the same key", ac.key_for("אורי, מה שעות הפתיחה של הספרייה", None, "he", True) == k)
check("another language is another key", ac.key_for("מה שעות הפתיחה של הספרייה?", None, "en", True) != k)
for w in ["היי", "תודה רבה", "למה", "ספר לי בדיחה", "יש לי קראש על דוד", "מה הציונים שלי", "מה המטלות שלי השבוע", "כן", "א" * 300]:
    check("no key for: " + w[:30], ac.key_for(w, None, "he", True) is None, w[:30])
check("no key for a card press", ac.key_for("מה שעות\n\n[הסטודנט לחץ על פריט]", None, "he", True) is None)
check("no key when a card context came with it", ac.key_for("מה שעות הפתיחה של הספרייה", {"f": "x"}, "he", True) is None)

# ---- which finished answers may be kept for other students
ok_ans = "הספרייה פתוחה בימים א׳-ה׳ בין 8:00 ל-20:00, ובימי שישי עד 13:00."
check("a knowledge-base answer is stored", ac.storable(ok_ans, "moodle_123", False, False, True))
check("not with an earlier conversation", not ac.storable(ok_ans, "moodle_123", True, False, True))
check("not for a student with memories", not ac.storable(ok_ans, "moodle_123", False, True, True))
check("not without knowledge-base material", not ac.storable(ok_ans, "moodle_123", False, False, False))
check("not when the student's name is in it", not ac.storable("שלום דוד, הספרייה פתוחה בימים א׳-ה׳ בין 8:00 ל-20:00.", "דוד עובד", False, False, True))
check("not a failure message", not ac.storable("לא הצלחתי למצוא תשובה, נסה שוב בעוד רגע בבקשה.", "u", False, False, True))
check("not an answer with a file", not ac.storable("הנה הטופס: [[file:abc|טופס.pdf|1KB]] מלא אותו בבקשה.", "u", False, False, True))
check("a card answer is stored", ac.storable("[[ui:eyJiIjpbeyJrIjoiaG91cnMifV19]]\n\n[[quick|עוד שאלה]]", "u", False, False, True))
check("a name that is only a number does not block", ac.storable(ok_ans, "moodle_12345", False, False, True))

# ---- the personal events of the stream
check("a search is not personal", not ac.personal_event('\x01{"s":"tool","name":"search_college_info"}\x02'))
check("a Moodle tool is personal", ac.personal_event('\x01{"s":"tool","name":"get_my_grades"}\x02'))
check("a memory note is personal", ac.personal_event('\x01{"s":"mem","op":"add"}\x02'))
check("steps and the queue are not personal", not ac.personal_event('\x01{"s":"kb"}\x02') and not ac.personal_event('\x01{"s":"queue","n":3}\x02'))

# ---- the cache itself
c = ac.AnswerCache(ttl=1, max_entries=3)
c.put("a", "1")
check("a stored answer comes back", c.get("a") == "1" and c.hits == 1)
time.sleep(1.1)
check("an old answer is gone", c.get("a") is None)
for i in range(5):
    c.put("k%d" % i, str(i))
check("the cache is bounded, the oldest go first", len(c) == 3 and c.get("k0") is None and c.get("k4") == "4")
c.clear()
check("clear empties it", len(c) == 0 and c.get(None) is None)


# ---- the admin changing something empties it (the ASGI middleware of main.py)
async def middleware_test():
    import main
    ac.ANSWER_CACHE.put("x", "y")
    sent = []

    async def app_ok(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})

    async def app_bad(scope, receive, send):
        await send({"type": "http.response.start", "status": 401, "headers": []})

    async def snd(m):
        sent.append(m)

    mw = main._AdminWriteClearsCache
    await mw(app_ok)({"type": "http", "method": "GET", "path": "/api/admin/prompt"}, None, snd)
    check("an admin read keeps the cache", ac.ANSWER_CACHE.get("x") == "y")
    await mw(app_ok)({"type": "http", "method": "PUT", "path": "/api/chat/stream/v2"}, None, snd)
    check("a write outside the admin keeps the cache", ac.ANSWER_CACHE.get("x") == "y")
    await mw(app_bad)({"type": "http", "method": "PUT", "path": "/api/admin/prompt"}, None, snd)
    check("a refused admin write keeps the cache", ac.ANSWER_CACHE.get("x") == "y")
    await mw(app_ok)({"type": "http", "method": "PUT", "path": "/api/admin/prompt"}, None, snd)
    check("a successful admin write empties the cache", ac.ANSWER_CACHE.get("x") is None and len(sent) == 4)


asyncio.run(middleware_test())


# ---- the line to the model: first in, first out, and a waiting request knows its place
async def gate_test():
    g = r._Gate(2)
    order = []
    infos = []

    async def job(name, hold):
        info = {}
        r.QUEUE_INFO.set(info)
        infos.append((name, info))
        async with g:
            order.append(name)
            await asyncio.sleep(hold)

    tasks = [asyncio.create_task(job(n, 0.15)) for n in "ABCDE"]
    await asyncio.sleep(0.05)
    waiting = {n: i.get("waiting") for n, i in infos}
    check("the first two get a place at once, the rest wait", [waiting.get(n) for n in "ABCDE"] == [None, None, True, True, True], waiting)
    pos = {n: g.position(i["ticket"]) for n, i in infos if i.get("waiting")}
    check("the places are 1, 2, 3 in the order they came", pos == {"C": 1, "D": 2, "E": 3}, pos)
    check("the line is counted", g.waiting == 3)
    await asyncio.gather(*tasks)
    check("served in the order they came", order == list("ABCDE"), order)
    check("nobody is left in the line", g.waiting == 0 and all(not i.get("waiting") for _, i in infos))

    # a request that gives up while waiting leaves the line without breaking the numbers
    g2 = r._Gate(1)
    started = asyncio.Event()

    async def holder():
        async with g2:
            started.set()
            await asyncio.sleep(0.3)

    async def waiter():
        r.QUEUE_INFO.set({})
        async with g2:
            pass

    h = asyncio.create_task(holder())
    await started.wait()
    w = asyncio.create_task(waiter())
    await asyncio.sleep(0.05)
    check("one waits", g2.waiting == 1)
    w.cancel()
    try:
        await w
    except asyncio.CancelledError:
        pass
    check("it left the line", g2.waiting == 0)
    await h
    async with g2:
        pass
    check("the gate still works after a request gave up", True)


asyncio.run(gate_test())

# ---- regression (found live, 2026-12-13): the answer must run inside ONE task. Reading each token with its own task (ensure_future / wait_for per token) gives every token a COPY
# of the context, so the Moodle cards dictionary (a context variable set in the first token's task) is gone for the next ones and "my open tasks" came back with no list.
src = open("main.py", encoding="utf-8").read()
check("the chat answer is pumped by one task through a queue", "_pump()" in src and "out_q.get()" in src)
check("no task per token any more", "ensure_future(_next())" not in src and "it.__anext__()" not in src)


async def context_test():
    import contextvars
    cv = contextvars.ContextVar("cv", default=None)

    async def gen():
        cv.set({"items": 1})                       # like start_cards(): set once, inside the generator
        yield "a"
        yield "b" if cv.get() else "LOST"
        yield "c" if cv.get() else "LOST"

    q = asyncio.Queue()

    async def pump():
        async for t in gen():
            await q.put(t)
        await q.put(None)

    task = asyncio.ensure_future(pump())
    got = []
    while True:
        t = await q.get()
        if t is None:
            break
        got.append(t)
    await task
    return got


check("a context variable set inside the answer survives to the last token", asyncio.run(context_test()) == ["a", "b", "c"])

print("\n" + ("ALL PASSED" if not fails else "FAILED: " + ", ".join(fails)))
sys.exit(1 if fails else 0)
