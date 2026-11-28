r"""Needs: the backend running, and Microsoft Edge or Chrome installed.
   Run:  backend\.venv\Scripts\python backend\scripts\browser_checks\join_requests.py [http://localhost:8000]
   Resets the fictional DEMO data before and after.
"""
"""Browser check: a student asks to join, the captain reviews the profile and approves or rejects."""
import asyncio, json, os, subprocess, sys, tempfile, time, urllib.request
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
exe = next(b for b in [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                       r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"] if os.path.exists(b))
PORT = 9345
steps = []
def ok(name, cond, detail=""):
    steps.append(bool(cond)); print(("PASS  " if cond else "FAIL  ") + name + (f"  -- {detail}" if detail else ""), flush=True)


def call(path, body=None, token=None, method="POST"):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})})
    return json.load(urllib.request.urlopen(req))


async def main():
    call("/api/demo/reset")
    tok = lambda n: call("/api/auth/login", {"email": f"{n}@squadsync.demo", "password": "demo1234"})["token"]
    aarav, meera, kabir, ananya = tok("aarav"), tok("meera"), tok("kabir"), tok("ananya")
    proc = subprocess.Popen([exe, "--headless=new", f"--remote-debugging-port={PORT}", "--no-first-run", "--disable-gpu",
                             f"--user-data-dir={new_profile()}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            try:
                pages = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json")); break
            except Exception:
                time.sleep(0.25)
        ws = await websockets.connect(next(t for t in pages if t["type"] == "page")["webSocketDebuggerUrl"], max_size=50_000_000)
        seq = 0

        async def cmd(method, **params):
            nonlocal seq
            seq += 1
            await ws.send(json.dumps({"id": seq, "method": method, "params": params}))
            while True:
                msg = json.loads(await ws.recv())
                if msg.get("id") == seq:
                    return msg.get("result", {})

        async def js(expr):
            r = await cmd("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
            return r["result"].get("value")

        async def wait(expr, timeout=15):
            end = time.time() + timeout
            while time.time() < end:
                if await js(f"Boolean({expr})"):
                    return True
                await asyncio.sleep(0.15)
            return False

        await cmd("Page.enable"); await cmd("Runtime.enable")
        await cmd("Page.addScriptToEvaluateOnNewDocument", source="window.__errs = []; "
                  "window.addEventListener('error', e => __errs.push(String(e.message))); "
                  "window.addEventListener('unhandledrejection', e => __errs.push(String(e.reason)));")

        view = "document.querySelector('#view').textContent"
        notices = lambda token, kind: [n for n in call("/api/notifications", token=token, method="GET")["items"] if n["kind"] == kind]
        project = lambda token: next(p for p in call("/api/projects", token=token, method="GET") if p["name"] == "FinPulse")
        requests = lambda: call(f"/api/projects/{pid}/requests", token=aarav, method="GET")

        async def open_as(token, route):
            await js(f"localStorage.setItem('ss_token', {json.dumps(token)}); location.hash={json.dumps(route)}; location.reload()")
            await asyncio.sleep(0.5)

        async def confirm(expect):
            await wait("document.querySelector('dialog[open]')")
            text = await js("document.querySelector('dialog[open]').textContent")
            return expect in text, text

        pid = project(aarav)["id"]
        role = {r["name"]: r["id"] for r in project(aarav)["roles"]}
        await cmd("Page.navigate", url=BASE + "/")
        await asyncio.sleep(0.5)

        # --- a student who is not on the team asks for a role -----------------------------------------
        await open_as(kabir, f"#/project/{pid}")
        await wait("document.querySelector('form[data-form=sendJoinRequest]')")
        ok("A visitor sees which open roles they may ask for, and no join code",
           await js(f"!document.querySelector('input[name=role_id][value=\"{role['Frontend developer']}\"]').disabled "
                    f"&& document.querySelector('input[name=role_id][value=\"{role['Pitch lead']}\"]').disabled "
                    "&& !document.querySelector('#qr-box')") and "FINPULSE-2026" not in await js(view))
        await js(f"document.querySelector('input[name=role_id][value=\"{role['Frontend developer']}\"]').checked = true; "
                 "document.querySelector('#req-msg').value = 'I built two React apps and I am free on Saturday.'")
        await js("document.querySelector('form[data-form=sendJoinRequest] button[type=submit]').click()")
        sent = await wait("document.querySelector('[data-act=withdrawRequest]') && " + view + ".includes('Waiting for the captain')")
        ok("Sending shows the request as waiting, with a way to withdraw it", sent)
        ok("Asking does not add them to the team", len(project(aarav)["roster"]) == 1 and project(aarav)["pending_requests"] == 1)
        told = notices(aarav, "join_request")
        ok("The captain is notified", len(told) == 1 and told[0]["title"] == "Kabir Malhotra asked to join FinPulse", told[0]["body"] if told else "")

        # --- the captain reviews ------------------------------------------------------------------------
        await open_as(aarav, "#/inbox")
        link = f"#/project/{pid}/requests"
        await wait(f"document.querySelector('#view a.card[href=\"{link}\"]')")
        await js(f"document.querySelector('#view a.card[href=\"{link}\"]').click()")
        await wait("document.querySelector('[data-act=approveRequest]')")
        text = await js(view)
        ok("The notice opens the review screen",
           await js(f"location.hash === {json.dumps(link)}") and "Waiting for you (1)" in text)
        ok("The captain sees the candidate's profile: skills, availability, experience, stars and message",
           all(piece in text for piece in ("Kabir Malhotra", "Frontend developer", "Skills:", "React", "Available:", "Saturday",
                                           "Experience:", "Free for the whole session", "I built two React apps"))
           and await js("Boolean(document.querySelector('#view .card a[href^=\"#/user/\"]'))"))

        # Another student asks while the captain is looking: she has the skill but is not free then.
        call(f"/api/projects/{pid}/requests", {"role_id": role["Frontend developer"], "message": ""}, ananya)
        live = await wait(view + ".includes('Waiting for you (2)')")
        ok("A new request appears by itself, and hours that do not fit are stated plainly",
           live and "not free in the working hours" in await js(view))
        await js(f"location.hash='#/project/{pid}/dashboard'")
        await wait("document.querySelector('#sec-requests')")
        ok("The dashboard count matches the list under it",
           await js("document.querySelector('[data-to=sec-requests] b').textContent === '2' "
                    "&& document.querySelectorAll('#sec-requests li').length === 2"))

        # --- reject, with a note ------------------------------------------------------------------------
        ids = {q["user_name"]: q["id"] for q in requests()["pending"]}
        await js(f"location.hash={json.dumps(link)}")
        await wait(f"document.querySelector('#req-note-{ids['Ananya Iyer']}')")
        await js(f"document.querySelector('#req-note-{ids['Ananya Iyer']}').value = 'We need someone free on Saturday.'; "
                 f"document.querySelector('[data-act=rejectRequest][data-id=\"{ids['Ananya Iyer']}\"]').click()")
        asked, text = await confirm("Reject Ananya Iyer's request?")
        await js("document.querySelector('#confirm-yes').click()")
        done = await wait(view + ".includes('Waiting for you (1)') && " + view + ".includes('Not accepted')")
        told = notices(ananya, "join_request_rejected")
        ok("Rejecting asks first, then moves the request to Decided", asked and done)
        ok("The candidate is told the decision, with the captain's note",
           len(told) == 1 and "We need someone free on Saturday." in told[0]["body"], told[0]["body"] if told else "")

        # --- approve ------------------------------------------------------------------------------------
        await js(f"document.querySelector('[data-act=approveRequest][data-id=\"{ids['Kabir Malhotra']}\"]').click()")
        asked, text = await confirm("Add Kabir Malhotra to the team?")
        ok("Approving asks first and nothing changes before the captain confirms", asked and len(project(aarav)["roster"]) == 1)
        await js("document.querySelector('#confirm-yes').click()")
        done = await wait(view + ".includes('No requests are waiting')")
        roster = {m["name"]: m["role"] for m in project(aarav)["roster"]}
        ok("After confirming, the candidate is on the roster in that role", done and roster.get("Kabir Malhotra") == "Frontend developer")
        told = notices(kabir, "join_request_approved")
        ok("The candidate is told they were approved", len(told) == 1 and told[0]["title"] == "You are on FinPulse", told[0]["body"] if told else "")

        # --- what each candidate sees afterwards --------------------------------------------------------
        await open_as(kabir, "#/inbox")
        await wait("[...document.querySelectorAll('#view a.card')].some(a => a.textContent.includes('You are on FinPulse'))")
        await js("[...document.querySelectorAll('#view a.card')].find(a => a.textContent.includes('You are on FinPulse')).click()")
        member = await wait(f"document.querySelector('a[href=\"#/project/{pid}/tasks\"]') && document.querySelector('#qr-box')")
        ok("The approved student's notice opens the project, now with the team's screens and join code", member)

        await open_as(ananya, f"#/project/{pid}")
        await wait(view + ".includes('was not accepted')")
        ok("The rejected student sees the decision and the note on the project page",
           "We need someone free on Saturday." in await js(view) and not await js("Boolean(document.querySelector('#qr-box'))"))

        # --- withdrawing ----------------------------------------------------------------------------------
        call(f"/api/projects/{pid}/requests", {"role_id": role["Pitch lead"], "message": ""}, meera)
        await open_as(meera, f"#/project/{pid}")
        await wait("document.querySelector('[data-act=withdrawRequest]')")
        await js("document.querySelector('[data-act=withdrawRequest]').click()")
        await confirm("Withdraw your request?")
        await js("document.querySelector('#confirm-yes').click()")
        back = await wait("document.querySelector('form[data-form=sendJoinRequest]') && !document.querySelector('[data-act=withdrawRequest]')")
        ok("A student can withdraw a waiting request and may ask again",
           back and project(aarav)["pending_requests"] == 0 and len(project(aarav)["roster"]) == 2)
        ok("No JavaScript errors", await js("__errs.length === 0"), await js("JSON.stringify(__errs)"))
    finally:
        close_browser(proc)
    call("/api/demo/reset")


asyncio.run(main())
print(f"\n{sum(steps)}/{len(steps)} join request checks passed")
sys.exit(0 if steps and all(steps) else 1)
