r"""Needs: the backend running, and Microsoft Edge or Chrome installed.
   Run:  backend/.venv/Scripts/python backend/scripts/browser_checks/tasks_meetings.py [http://localhost:8000]
   Checks the tasks, stars and meetings screens in the real web UI. Resets the fictional DEMO data before and after.
"""
import asyncio, json, os, subprocess, sys, tempfile, time, urllib.request
from datetime import datetime, timedelta, timezone

import websockets

# Each run uses a throwaway browser profile. Killing only the launcher leaves the browser's child
# processes (and the profile, about 90 MB) behind, so stop every process using the profile and delete it.
PROFILES = []


def new_profile():
    PROFILES.append(tempfile.mkdtemp(prefix="squadsync_check_"))
    return PROFILES[-1]


def close_browser(process):
    import shutil
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
    for folder in PROFILES:
        name = os.path.basename(folder)
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*" + name + "*' "
                        "-and $_.Name -match 'msedge|chrome' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force "
                        "-ErrorAction SilentlyContinue }"], capture_output=True)
    time.sleep(1)
    for folder in PROFILES:
        shutil.rmtree(folder, ignore_errors=True)


BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
OUT = os.path.join(tempfile.gettempdir(), "squadsync_checks"); os.makedirs(OUT, exist_ok=True)
exe = next(b for b in [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                       r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                       r"C:\Program Files\Google\Chrome\Application\chrome.exe"] if os.path.exists(b))
PORT = 9342
steps = []
LINK = "https://meet.google.com/abc-defg-hij"
# Assistant requests made by the page run in demo mode: repeatable, and no AI quota is spent.
FORCE_DEMO = """(() => { const realFetch = window.fetch; window.fetch = (url, options) => {
  try { if (String(url).includes('/api/assistant/message') && options && options.body) {
    const body = JSON.parse(options.body); body.force_demo = true; options = { ...options, body: JSON.stringify(body) }; } }
  catch (e) {} return realFetch(url, options); }; })()"""


def ok(name, cond, detail=""):
    steps.append(bool(cond)); print(("PASS  " if cond else "FAIL  ") + name + (f"  -- {detail}" if detail else ""), flush=True)


def call(path, body=None, token=None, method="POST"):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})})
    return json.load(urllib.request.urlopen(req))


def soon(minutes):
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


async def main():
    call("/api/demo/reset")
    tok = lambda n: call("/api/auth/login", {"email": f"{n}@squadsync.demo", "password": "demo1234"})["token"]
    aarav, meera = tok("aarav"), tok("meera")
    project = call("/api/projects?q=FinPulse", token=aarav, method="GET")[0]
    pid = project["id"]
    pitch = next(r for r in project["open_roles"] if r["name"] == "Pitch lead")
    call("/api/join/FINPULSE-2026", {"role_id": pitch["id"], "confirm": True}, meera)
    meera_id = call("/api/me", token=meera, method="GET")["id"]

    proc = subprocess.Popen([exe, "--headless=new", f"--remote-debugging-port={PORT}", "--no-first-run", "--disable-gpu",
                             "--window-size=412,900", f"--user-data-dir={new_profile()}", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            try:
                pages = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json")); break
            except Exception:
                time.sleep(0.25)
        ws = await websockets.connect(next(t for t in pages if t["type"] == "page")["webSocketDebuggerUrl"], max_size=50_000_000)
        seq = 0
        errors = []

        async def cmd(method, **params):
            nonlocal seq
            seq += 1
            await ws.send(json.dumps({"id": seq, "method": method, "params": params}))
            while True:
                msg = json.loads(await ws.recv())
                if msg.get("method") == "Runtime.exceptionThrown":
                    errors.append(str(msg["params"]["exceptionDetails"].get("exception", {}).get("description"))[:200])
                if msg.get("id") == seq:
                    return msg.get("result", {})

        async def js(expr):
            r = await cmd("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
            if "exceptionDetails" in r:
                raise RuntimeError(str(r["exceptionDetails"])[:300])
            return r["result"].get("value")

        async def wait(expr, timeout=10):
            end = time.time() + timeout
            while time.time() < end:
                if await js(f"Boolean({expr})"):
                    return True
                await asyncio.sleep(0.15)
            print("   timed out:", expr[:90], "|", str(await js("document.querySelector('#view').textContent"))[:200])
            return False

        async def shot(name):
            import base64
            await asyncio.sleep(1.0)
            m = await cmd("Page.getLayoutMetrics")
            h = min(int(m["cssContentSize"]["height"]) + 10, 4000)
            r = await cmd("Page.captureScreenshot", format="png", captureBeyondViewport=True,
                          clip={"x": 0, "y": 0, "width": 412, "height": h, "scale": 1})
            open(os.path.join(OUT, name + ".png"), "wb").write(base64.b64decode(r["data"]))

        async def become(token, route):
            await js(f"localStorage.setItem('ss_token', {json.dumps(token)}); sessionStorage.clear(); location.hash = {json.dumps(route)}; location.reload()")
            await asyncio.sleep(0.8)

        async def yes():
            await wait("document.querySelector('dialog[open]')")
            await js("document.querySelector('#confirm-yes').click()")

        text = "document.querySelector('#view').textContent"
        await cmd("Runtime.enable"); await cmd("Page.enable")
        await cmd("Page.addScriptToEvaluateOnNewDocument", source=FORCE_DEMO)
        await cmd("Emulation.setDeviceMetricsOverride", width=412, height=900, deviceScaleFactor=1, mobile=True)
        await cmd("Page.navigate", url=BASE + "/")
        await asyncio.sleep(0.6)

        # ---- reputation is visible where people are listed
        await become(aarav, f"#/project/{pid}")
        await wait("document.querySelector('.rep')")
        t = await js(text)
        ok("Project page: Tasks and Meetings buttons, roster shows each member's stars",
           "Tasks and stars" in t and "Meetings" in t and "14 stars · 3 tasks" in t and "No stars yet" in t)

        await js(f"location.hash='#/project/{pid}/assistant'")
        await wait("document.querySelector('#goal')")
        await js("document.querySelector('#goal').value='Find a frontend developer for Sunday 2 to 6 PM'; document.querySelector('form[data-form=askAssistant] button[type=submit]').click()")
        await wait("document.querySelector('#assist-result .rep')")
        t = await js("document.querySelector('#assist-result').textContent")
        ok("Match suggestions show reputation as evidence (Ananya 10 stars, Rohan 3 stars)",
           "10 stars · 2 tasks" in t and "3 stars · 1 task" in t and "Reputation: 10 stars from 2 approved tasks" in t)

        # ---- tasks: assign -> done -> approve with stars
        await js(f"location.hash='#/project/{pid}/tasks'")
        await wait("document.querySelector('details.compose')")
        await js("document.querySelector('details.compose').open = true; document.querySelector('#t-title').value='Draft the pitch deck';"
                 f"document.querySelector('#t-who').value='{meera_id}'; document.querySelector('form[data-form=createTask] button[type=submit]').click()")
        got = await wait(f"{text}.includes('To do (1)') && {text}.includes('Draft the pitch deck')")
        ok("Captain assigns a task to a teammate", got)
        task_id = call(f"/api/projects/{pid}/tasks", token=aarav, method="GET")["tasks"][0]["id"]
        ok("An open task offers no way to award stars", not await js("Boolean(document.querySelector('[data-act=awardStars]'))"))

        call(f"/api/tasks/{task_id}/submit", {}, meera)             # Meera marks it done on her own device
        got = await wait(f"{text}.includes('Waiting for review (1)') && document.querySelectorAll('[data-act=awardStars]').length === 5", 6)
        ok("Captain's screen updates live when the teammate marks it done, with five star choices", got)
        await shot("t1_review")
        await js("document.querySelector('#note-%d').value='Clear story.'; document.querySelector('[data-act=awardStars][data-stars=\"4\"]').click()" % task_id)
        await wait("document.querySelector('dialog[open]')")
        ok("Awarding stars asks for confirmation first", "Award 4 stars to Meera Nair?" in await js("document.querySelector('#confirm-title').textContent"))
        await js("document.querySelector('#confirm-yes').click()")
        got = await wait(f"{text}.includes('Approved (1)') && document.querySelector('.stars') && document.querySelector('.stars').getAttribute('aria-label') === '4 of 5 stars'")
        ok("Task is approved and shows 4 of 5 stars with the captain's note", got and "Clear story." in await js(text))

        await js(f"location.hash='#/user/{meera_id}'")
        await wait(f"{text}.includes('Contribution history')")
        t = await js(text)
        ok("Teammate's profile shows the new total and the history behind it",
           "18 stars · 4 tasks" in t and "Draft the pitch deck" in t and "FinPulse · approved by Aarav Mehta" in t
           and "LabLink · approved by Neha Joshi" in t)
        await shot("t2_history")

        # ---- meetings: member asks, captain accepts with a link
        await js(f"location.hash='#/project/{pid}/meetings'")
        await wait("document.querySelector('details.compose')")
        asked = call(f"/api/projects/{pid}/meetings", {"topic": "Pitch run-through", "purpose": "discussion",
                                                       "starts_at": soon(40), "duration_min": 30}, meera)
        got = await wait(f"{text}.includes('Waiting for the captain (1)') && document.querySelector('[data-act=acceptMeeting]')", 6)
        ok("A teammate's meeting request appears live for the captain to accept or decline", got)
        await js(f"document.querySelector('#link-{asked['id']}').value='not a link'; document.querySelector('[data-act=acceptMeeting]').click()")
        got = await wait("document.querySelector('#toast').textContent.includes('not a Google Meet link')")
        ok("A link that is not a Google Meet link is refused", got)
        await js(f"document.querySelector('#link-{asked['id']}').value='{LINK}'; document.querySelector('[data-act=acceptMeeting]').click()")
        got = await wait(f"{text}.includes('Upcoming (1)') && document.querySelector('a.btn.primary[href=\"{LINK}\"]')")
        t = await js(text)
        ok("Accepting schedules it: Join Google Meet button, time in IST, and a starts-soon label",
           got and "Join Google Meet" in t and "IST" in t and "Starts in" in t)

        # captain's own request is scheduled at once
        await js("document.querySelector('details.compose').open = true; document.querySelector('#m-topic').value='Weekly update';"
                 "document.querySelector('form[data-form=requestMeeting] button[type=submit]').click()")
        got = await wait(f"{text}.includes('Upcoming (2)') && {text}.includes('Weekly update')")
        ok("The captain's own request is scheduled straight away, link to be added later",
           got and "No Meet link yet." in await js(text))
        ok("The form offers a way to create a Meet link",
           await js("Boolean(document.querySelector('form[data-form=requestMeeting] a[href=\"https://meet.google.com/new\"]'))"))
        await shot("t3_meetings")

        await js("location.hash='#/feed'")
        await wait("document.querySelector('#feed-list .card')")
        ok("Projects screen lists upcoming meetings", "Upcoming meetings" in await js(text) and "Pitch run-through" in await js(text))

        # ---- the teammate's side: notifications open the right screens
        await become(meera, "#/inbox")
        await wait("document.querySelector('#view h1') && document.querySelector('#view h1').textContent === 'Inbox' && document.querySelector('#view .card.link')")
        t = await js(text)
        hrefs = await js("[...document.querySelectorAll('#view .card.link')].map(a => a.getAttribute('href'))")
        ok("Teammate's inbox has the star award and both meeting notices",
           "You earned 4 stars" in t and "Meeting scheduled: Pitch run-through" in t and "Meeting scheduled: Weekly update" in t)
        ok("Each notice links to its own screen", f"#/project/{pid}/meetings" in hrefs and f"#/project/{pid}/tasks" in hrefs, str(sorted(set(hrefs))))
        await js("[...document.querySelectorAll('#view .card.link')].find(a => a.textContent.includes('Pitch run-through')).click()")
        got = await wait(f"location.hash === '#/project/{pid}/meetings' && {text}.includes('Join Google Meet')")
        ok("Opening the meeting notice shows the meeting with its Join button", got)
        ok("A teammate cannot accept or award: no captain controls on their screens",
           not await js("Boolean(document.querySelector('[data-act=acceptMeeting], [data-act=awardStars]'))"))
        ok("No JavaScript errors", not errors, "; ".join(errors[:2]))
        await ws.close()
    finally:
        close_browser(proc)
    call("/api/demo/reset")


asyncio.run(main())
print(f"\n{sum(steps)}/{len(steps)} task and meeting checks passed")
sys.exit(0 if steps and all(steps) else 1)
