r"""Needs: the backend running, and Microsoft Edge or Chrome installed.
   Run:  backend\.venv\Scripts\python backend\scripts\browser_checks\team_exit.py [http://localhost:8000]
   Resets the fictional DEMO data before and after.
"""
"""Browser check: a member leaves a team, the captain removes a member, and each side is told."""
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
PORT = 9343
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
    aarav, meera = tok("aarav"), tok("meera")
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

        def join_as_pitch_lead(code):
            role = next(r for r in call("/api/join/" + code, token=meera, method="GET")["open_roles"] if r["name"] == "Pitch lead")
            call("/api/join/" + code, {"role_id": role["id"], "confirm": True}, meera)

        async def open_as(token, route):
            await js(f"localStorage.setItem('ss_token', {json.dumps(token)}); location.hash={json.dumps(route)}; location.reload()")
            await asyncio.sleep(0.5)

        join_as_pitch_lead("FINPULSE-2026")
        pid = next(p for p in call("/api/projects", token=aarav, method="GET") if p["name"] == "FinPulse")["id"]
        await cmd("Page.navigate", url=BASE + "/")
        await asyncio.sleep(0.5)

        # --- the captain's project page ---------------------------------------------------------
        await open_as(aarav, f"#/project/{pid}")
        await wait("document.querySelector('[data-act=removeMember]')")
        ok("Captain sees Remove beside the member, not beside themselves, and no Leave button",
           await js("document.querySelectorAll('[data-act=removeMember]').length === 1 "
                    "&& document.querySelector('[data-act=removeMember]').dataset.name === 'Meera Nair' "
                    "&& !document.querySelector('[data-act=leaveTeam]')"))

        # --- the member leaves (from another device); the captain's screen follows ---------------
        call(f"/api/projects/{pid}/leave", {"confirm": True}, meera)
        gone = await wait("!document.querySelector('[data-act=removeMember]') && " + view + ".includes('Open roles (2)')")
        ok("Member leaves: the captain's open page drops them and shows the role open again", gone)
        left = notices(aarav, "member_left")
        ok("Captain is notified that the member left", len(left) == 1 and left[0]["title"] == "Meera Nair left FinPulse", left[0]["body"] if left else "")
        await js("location.hash='#/inbox'")
        ok("The notice is in the captain's inbox and opens the project",
           await wait(f"[...document.querySelectorAll('#view a.card')].some(a => a.textContent.includes('Meera Nair left FinPulse') && a.getAttribute('href') === '#/project/{pid}')"))

        # --- the captain removes a member ----------------------------------------------------------
        join_as_pitch_lead("FINPULSE-2026")
        await js(f"location.hash='#/project/{pid}'")
        await wait("document.querySelector('[data-act=removeMember]')")
        await js("document.querySelector('[data-act=removeMember]').click()")
        await wait("document.querySelector('dialog[open]')")
        dialog = await js("document.querySelector('dialog[open]').textContent")
        ok("Removing asks for confirmation and says what will happen",
           "Remove Meera Nair from the team?" in dialog and "join code" in dialog and "told straight away" in dialog)
        ok("Nothing is changed before the captain confirms",
           len(next(p for p in call("/api/projects", token=aarav, method="GET") if p["id"] == pid)["roster"]) == 2)
        await js("document.querySelector('#confirm-yes').click()")
        removed = await wait("!document.querySelector('dialog[open]') && !document.querySelector('[data-act=removeMember]') && "
                             + view + ".includes('Open roles (2)')")
        project = next(p for p in call("/api/projects", token=aarav, method="GET") if p["id"] == pid)
        new_code = project["join_code"]
        ok("After confirming, the member is off the roster and the role is open", removed and len(project["roster"]) == 1)
        ok("The join code changed and the page shows the new one",
           new_code != "FINPULSE-2026" and await wait(view + f".includes({json.dumps(new_code)})") and "FINPULSE-2026" not in await js(view), new_code)
        told = notices(meera, "member_removed")
        ok("The removed member is notified", len(told) == 1 and told[0]["title"] == "You were removed from FinPulse", told[0]["body"] if told else "")

        # --- what the removed member sees -----------------------------------------------------------
        await open_as(meera, "#/inbox")
        ok("The notice is in the member's inbox",
           await wait("[...document.querySelectorAll('#view a.card')].some(a => a.textContent.includes('You were removed from FinPulse'))"))
        await js(f"location.hash='#/project/{pid}'")
        await wait(view + ".includes('Roster (1)')")
        ok("Their project page has no team buttons, no join code and no Leave button",
           await js("!document.querySelector('[data-act=leaveTeam]') && !document.querySelector('#qr-box') "
                    f"&& !document.querySelector('a[href=\"#/project/{pid}/tasks\"]')") and new_code not in await js(view))

        # --- a member leaves from their own screen ---------------------------------------------------
        join_as_pitch_lead(new_code)
        await wait("document.querySelector('[data-act=leaveTeam]')")
        ok("A member sees Leave this team, and no Remove buttons",
           await js("Boolean(document.querySelector('[data-act=leaveTeam]')) && !document.querySelector('[data-act=removeMember]')"))
        await js("document.querySelector('[data-act=leaveTeam]').click()")
        await wait("document.querySelector('dialog[open]')")
        dialog = await js("document.querySelector('dialog[open]').textContent")
        await js("document.querySelector('#confirm-no, dialog[open] button:not(#confirm-yes)').click()")
        await wait("!document.querySelector('dialog[open]')")
        ok("Leaving asks for confirmation; cancelling keeps them on the team",
           "Leave FinPulse?" in dialog and "Aarav Mehta is told" in dialog
           and len(next(p for p in call("/api/projects", token=aarav, method="GET") if p["id"] == pid)["roster"]) == 2)
        await js("document.querySelector('[data-act=leaveTeam]').click()")
        await wait("document.querySelector('dialog[open]')")
        await js("document.querySelector('#confirm-yes').click()")
        out = await wait("!document.querySelector('[data-act=leaveTeam]') && " + view + ".includes('Roster (1)')")
        ok("After confirming, they are off the team and the page says so", out and await js("document.querySelector('#toast').textContent.includes('You left FinPulse')"))
        ok("The captain gets a second, separate notice", len(notices(aarav, "member_left")) == 2)
        ok("No JavaScript errors", await js("__errs.length === 0"), await js("JSON.stringify(__errs)"))
    finally:
        close_browser(proc)
    call("/api/demo/reset")


asyncio.run(main())
print(f"\n{sum(steps)}/{len(steps)} team exit checks passed")
sys.exit(0 if steps and all(steps) else 1)
