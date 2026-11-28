r"""Needs: the backend running, and Microsoft Edge or Chrome installed.
   Run:  backend\.venv\Scripts\python backend\scripts\browser_checks\web_flow.py [http://localhost:8000]
   Resets the fictional DEMO data before and after.
"""
"""Drive the real web UI in headless Edge/Chrome over the DevTools protocol."""
import asyncio, base64, json, os, subprocess, sys, tempfile, time, urllib.request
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
BROWSERS = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe"]
exe = next(b for b in BROWSERS if os.path.exists(b))
PORT = 9333
proc = subprocess.Popen([exe, "--headless=new", f"--remote-debugging-port={PORT}", "--window-size=412,900",
                         "--no-first-run", "--disable-gpu", f"--user-data-dir={new_profile()}", "about:blank"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
steps = []
# The server may have a live AI key. These checks must be repeatable and must not spend the key's
# free quota, so every assistant request made by the page is switched to demo mode on its way out.
FORCE_DEMO = """(() => { const realFetch = window.fetch; window.fetch = (url, options) => {
  try { if (String(url).includes('/api/assistant/message') && options && options.body) {
    const body = JSON.parse(options.body); body.force_demo = true; options = { ...options, body: JSON.stringify(body) }; } }
  catch (e) {} return realFetch(url, options); }; })()"""


async def main():
    for _ in range(40):
        try:
            tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json"))
            break
        except Exception:
            time.sleep(0.25)
    ws_url = next(t for t in tabs if t["type"] == "page")["webSocketDebuggerUrl"]
    async with websockets.connect(ws_url, max_size=50_000_000) as ws:
        seq = 0
        errors = []

        async def cmd(method, **params):
            nonlocal seq
            seq += 1
            await ws.send(json.dumps({"id": seq, "method": method, "params": params}))
            while True:
                msg = json.loads(await ws.recv())
                if msg.get("method") == "Runtime.exceptionThrown":
                    errors.append(msg["params"]["exceptionDetails"].get("exception", {}).get("description", "?")[:300])
                if msg.get("method") == "Runtime.consoleAPICalled" and msg["params"]["type"] == "error":
                    errors.append("console: " + str(msg["params"]["args"][0].get("value"))[:300])
                if msg.get("id") == seq:
                    return msg.get("result", {})

        async def js(expr):
            r = await cmd("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
            if "exceptionDetails" in r:
                raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description", str(r))[:400])
            return r["result"].get("value")

        async def wait(expr, what, timeout=8):
            end = time.time() + timeout
            while time.time() < end:
                if await js(f"Boolean({expr})"):
                    return
                await asyncio.sleep(0.15)
            raise RuntimeError(f"timed out waiting for: {what}\nVIEW: " + (await js("document.querySelector('#view').textContent"))[:600])

        async def settles(expr, timeout=8):
            """True once expr holds. Polls, because a request to a remote database can take a second."""
            end = time.time() + timeout
            while time.time() < end:
                if await js(f"Boolean({expr})"):
                    return True
                await asyncio.sleep(0.15)
            return False

        async def shot(name):
            await asyncio.sleep(1.0)          # let entrance animations finish before the picture
            m = await cmd("Page.getLayoutMetrics")
            h = min(int(m["cssContentSize"]["height"]) + 10, 4000)
            r = await cmd("Page.captureScreenshot", format="png", captureBeyondViewport=True,
                          clip={"x": 0, "y": 0, "width": 412, "height": h, "scale": 1})
            open(os.path.join(OUT, name + ".png"), "wb").write(base64.b64decode(r["data"]))

        def ok(name, cond, detail=""):
            steps.append((name, bool(cond), detail))
            print(("PASS  " if cond else "FAIL  ") + name + (f"  -- {detail}" if detail else ""))

        text = lambda: js("document.querySelector('#view').textContent")
        click = lambda sel: js(f"document.querySelector({json.dumps(sel)}).click()")

        async def sign_in(email):
            await js("localStorage.removeItem('ss_token'); sessionStorage.clear(); location.hash='#/login'; location.reload()")
            await wait("document.querySelector('#email')", "login form")
            await js(f"document.querySelector('#email').value={json.dumps(email)}; document.querySelector('#password').value='demo1234'")
            await click("#auth-submit")
            await wait("location.hash==='#/feed' && document.querySelector('#feed-list .card')", "feed after login")

        async def yes():
            await wait("document.querySelector('dialog[open]')", "confirm dialog")
            await click("#confirm-yes")

        await cmd("Runtime.enable"); await cmd("Page.enable")
        await cmd("Page.addScriptToEvaluateOnNewDocument", source=FORCE_DEMO)
        urllib.request.urlopen(urllib.request.Request(BASE + "/api/demo/reset", method="POST"))
        await cmd("Emulation.setDeviceMetricsOverride", width=412, height=900, deviceScaleFactor=1, mobile=True)
        await cmd("Page.navigate", url=BASE + "/")
        await wait("document.querySelector('#email')", "login page")
        t = await text()
        ok("Login page shows demo accounts and assistant mode", "Aarav Mehta" in t and ("Demo mode" in t or "Live ·" in t))
        await shot("01_login")

        await sign_in("aarav@squadsync.demo")
        t = await text()
        ok("Feed lists my team and all projects", "My teams" in t and "ChainLedger" in t and "You are captain" in t)
        await js("document.querySelector('#f-skill').value='Solidity'")
        await click("#filters button[type=submit]")
        ok("Skill filter narrows the feed", await settles("document.querySelectorAll('#feed-list .card').length === 1"))

        pid = await js("fetch('/api/projects?q=FinPulse',{headers:{Authorization:'Bearer '+localStorage.ss_token}}).then(r=>r.json()).then(p=>p[0].id)")
        await js(f"location.hash='#/project/{pid}'")
        await wait("document.querySelector('#view h1') && document.querySelector('#view h1').innerText==='FinPulse'", "project page")
        t = await text()
        ok("Project page: goal, captain, roster, open roles, hours, join code",
           all(x in t for x in ["Aarav Mehta", "Saturday 2–6 PM", "Open roles (2)", "FINPULSE-2026", "Pitch lead"]))
        await shot("02_project")

        await js(f"location.hash='#/project/{pid}/assistant'")
        await wait("document.querySelector('#goal')", "assistant")
        await js("document.querySelector('#goal').value='I already handle Python and backend. Find a frontend developer and a pitch teammate for Saturday from 2 to 6 PM.'")
        await click("form[data-form=askAssistant] button[type=submit]")
        await wait("document.querySelector('#assist-result .banner')", "assistant result")
        t = await text()
        ok("Saturday: full proposal with Kabir + Meera, reasons and kickoff plan",
           all(x in t for x in ["Full proposal", "Kabir Malhotra", "Meera Nair", "Why this person?", "2-hour kickoff plan", "Saturday 2–6 PM"])
           and "Ananya" not in t)
        ok("Interpretation is shown and editable", await js("document.querySelector('#i-day').value==='5' && document.querySelector('#i-start').value==='14:00'"))
        await shot("03_saturday")

        await js("document.querySelector('#i-day').value='6'")
        await click("form[data-form=rerun] button[type=submit]")
        await wait("document.querySelector('#view').textContent.includes('Ananya Iyer')", "sunday result")
        t = await text()
        ok("Sunday: Ananya replaces Kabir, Meera stays, Rohan partial 2 hours / 50%, Kabir dropped out",
           all(x in t for x in ["Ananya Iyer", "Meera Nair", "Dropped out after your change", "Kabir Malhotra",
                                "Partial matches", "Rohan Verma", "Sunday 3–5 PM", "2 hours of 4 hours", "50%"]))
        await shot("04_sunday")

        # Near-miss
        await js("document.querySelector('#goal').value='Find a React developer and a Solidity developer for Sunday 2 to 6 PM'")
        await click("form[data-form=askAssistant] button[type=submit]")
        await wait("document.querySelector('#view').textContent.includes('Near-miss')", "near-miss")
        t = await text()
        ok("Missing skill: near-miss view with gap and suggested adjustment",
           "1 of 2 roles covered" in t and "No student lists Solidity" in t and "Not covered" in t)
        await shot("05_near_miss")

        # Back to the two project roles, draft Ananya only
        await js("document.querySelector('#goal').value='Find a frontend developer and a pitch lead for Sunday 2 to 6 PM'")
        await click("form[data-form=askAssistant] button[type=submit]")
        await wait("document.querySelectorAll('input[name=pick]:checked').length===2", "two picks")
        await js("[...document.querySelectorAll('input[name=pick]:checked')][1].checked=false")
        await click("form[data-form=draftSelected] button[type=submit]")
        await wait("document.querySelector('#drafts')", "drafts card")
        t = await js("document.querySelector('#drafts').innerText")
        ok("Draft step reports 1 draft, 0 sent", "Drafts created: 1" in t and "sent: 0" in t and "Ananya Iyer" in t)
        await click("#drafts a.btn")
        await wait("document.querySelector('#msg')", "draft review")
        t = await text()
        ok("Draft review: editable message, why, and window-change notice",
           "Nothing has been sent" in t and "Why this person?" in t and "Sunday 2–6 PM" in t and "currently Saturday 2–6 PM" in t)
        inv_hash = await js("location.hash")
        await shot("06_draft_review")

        # Recipient sees nothing yet (checked through the API with Ananya's own login)
        n = await js("fetch('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({email:'ananya@squadsync.demo',password:'demo1234'})}).then(r=>r.json()).then(o=>fetch('/api/notifications',{headers:{Authorization:'Bearer '+o.token}})).then(r=>r.json()).then(o=>o.items.length)")
        ok("Recipient inbox is still empty while it is a draft", n == 0, f"notifications={n}")

        await js("document.querySelector('#msg').value='Hi Ananya, edited by the captain. Join FinPulse?'")
        await click("[data-act=approve]")
        await yes()
        await wait("document.querySelector('#view').textContent.includes('Sent · awaiting reply')", "sent state")
        ok("Approve & send after confirm step shows Sent", True)

        await js(f"location.hash='#/project/{pid}/dashboard'")
        await wait("document.querySelector('#sec-pending')", "dashboard")
        tiles = await js("[...document.querySelectorAll('.tile')].map(t=>t.innerText.replace(/\\n+/g,' '))")
        ok("Dashboard: 1 pending invitation, role still open", tiles[2].startswith("2") and tiles[3].startswith("1"), str(tiles))

        # Recipient on the web
        await sign_in("ananya@squadsync.demo")
        try:      # the badge is filled by its own request, which can land a moment after the feed on a slow link
            await wait("document.querySelector('#unread').innerText==='1'", "unread badge", timeout=6)
            badge = True
        except RuntimeError:
            badge = False
        ok("Recipient sees unread badge", badge)
        await js("location.hash='#/inbox'")
        await wait("document.querySelector('#view .card.link')", "inbox item")
        await shot("07_inbox")
        await click("#view .card.link")
        await wait("document.querySelector('[data-act=accept]')", "accept button")
        t = await text()
        ok("Recipient sees the captain's edited message", "edited by the captain" in t)
        await click("[data-act=accept]")
        await wait("location.hash.startsWith('#/project/') && document.querySelector('#view').textContent.includes('Roster (2)')", "project after accept")
        t = await text()
        ok("After accepting: roster shows Ananya as Frontend developer, 1 open role", "Ananya Iyer" in t and "Open roles (1)" in t and "Sunday 2–6 PM" in t)

        # Captain dashboard updated
        await sign_in("aarav@squadsync.demo")
        await js(f"location.hash='#/project/{pid}/dashboard'")
        await wait("document.querySelector('#sec-pending')", "dashboard")
        tiles = await js("[...document.querySelectorAll('.tile')].map(t=>t.innerText.replace(/\\n+/g,' '))")
        t = await text()
        ok("Captain dashboard updated: team 2, filled 2, open 1, pending 0",
           [x.split(' ')[0] for x in tiles] == ['2', '2', '1', '0', '0', '0'] and "Ananya Iyer" in t, str(tiles))
        await shot("08_dashboard")

        # Join by code as Meera + profile edit
        await sign_in("meera@squadsync.demo")
        await js("location.hash='#/join/FINPULSE-2026'")
        await wait("document.querySelector('input[name=role_id]')", "join preview")
        await js("document.querySelector('input[name=role_id]').checked=true; document.querySelector('input[name=confirm]').checked=true")
        await click("form[data-form=joinTeam] button[type=submit]")
        await wait("document.querySelector('#view').textContent.includes('Roster (3)')", "joined")
        ok("Join with team code fills the last role", "Every role is filled" in await text())

        await js("location.hash='#/profile'")
        await wait("document.querySelector('#u-skills')", "profile")
        await js("document.querySelector('#u-skills').value='Pitching, Storytelling, Market research, Canva'")
        await click("form[data-form=saveProfile] button[type=submit]")
        await asyncio.sleep(0.8)
        saved = await js("fetch('/api/me',{headers:{Authorization:'Bearer '+localStorage.ss_token}}).then(r=>r.json()).then(u=>u.skills.join(','))")
        ok("Profile edit is saved to the shared account", "Canva" in saved, saved)
        await shot("09_profile")

        await click("[data-act=theme]")
        ok("Theme toggle switches and persists", await js("document.documentElement.dataset.theme===localStorage.ss_theme && !!localStorage.ss_theme"))
        await js("location.hash='#/feed'")
        await wait("document.querySelector('#feed-list')", "feed")
        await shot("10_feed_other_theme")
        wide = await js("document.documentElement.scrollWidth > window.innerWidth")
        ok("No horizontal scroll at phone width (412px)", not wide)
        ok("No JavaScript errors during the run", not errors, "; ".join(errors[:3]))

    urllib.request.urlopen(urllib.request.Request(BASE + "/api/demo/reset", method="POST"))


try:
    asyncio.run(main())
finally:
    close_browser(proc)
bad = [s for s in steps if not s[1]]
print(f"\n{len(steps) - len(bad)}/{len(steps)} UI checks passed")
sys.exit(1 if bad else 0)
