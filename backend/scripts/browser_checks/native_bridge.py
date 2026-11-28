r"""Needs: the backend running, and Microsoft Edge or Chrome installed.
   Run:  backend\.venv\Scripts\python backend\scripts\browser_checks\native_bridge.py [http://localhost:8000]
   Resets the fictional DEMO data before and after.
"""
"""Web side of the native bridge, checked in headless Edge with a FAKE window.SquadSyncNative.
This proves the web UI calls the bridge correctly; it does not exercise the real Android code."""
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
                       r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                       r"C:\Program Files\Google\Chrome\Application\chrome.exe"] if os.path.exists(b))
PORT = 9334
proc = subprocess.Popen([exe, "--headless=new", f"--remote-debugging-port={PORT}", "--no-first-run", "--disable-gpu",
                         f"--user-data-dir={new_profile()}", "about:blank"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
steps = []
# The server may have a live AI key. These checks must be repeatable and must not spend the key's
# free quota, so every assistant request made by the page is switched to demo mode on its way out.
FORCE_DEMO = """(() => { const realFetch = window.fetch; window.fetch = (url, options) => {
  try { if (String(url).includes('/api/assistant/message') && options && options.body) {
    const body = JSON.parse(options.body); body.force_demo = true; options = { ...options, body: JSON.stringify(body) }; } }
  catch (e) {} return realFetch(url, options); }; })()"""


def post(path, body=None, token=None):
    req = urllib.request.Request(BASE + path, method="POST", data=json.dumps(body or {}).encode(),
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": "Bearer " + token} if token else {})})
    return json.load(urllib.request.urlopen(req))


async def main():
    for _ in range(40):
        try:
            tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json")); break
        except Exception:
            time.sleep(0.25)
    async with websockets.connect(next(t for t in tabs if t["type"] == "page")["webSocketDebuggerUrl"], max_size=50_000_000) as ws:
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
            if "exceptionDetails" in r:
                raise RuntimeError(str(r["exceptionDetails"])[:400])
            return r["result"].get("value")

        async def wait(expr, what, timeout=8):
            end = time.time() + timeout
            while time.time() < end:
                if await js(f"Boolean({expr})"):
                    return
                await asyncio.sleep(0.15)
            raise RuntimeError("timed out: " + what + " | " + str(await js("document.querySelector('#view').textContent"))[:300])

        async def settles(expr, timeout=8):
            """True once expr holds. Polls, because a request to a remote database can take a second."""
            end = time.time() + timeout
            while time.time() < end:
                if await js(f"Boolean({expr})"):
                    return True
                await asyncio.sleep(0.15)
            return False

        def ok(name, cond, detail=""):
            steps.append(bool(cond)); print(("PASS  " if cond else "FAIL  ") + name + (f"  -- {detail}" if detail else ""))

        post("/api/demo/reset")
        token = post("/api/auth/login", {"email": "aarav@squadsync.demo", "password": "demo1234"})["token"]
        fake = """window.__calls = [];
          window.__bio = 'ok';
          window.SquadSyncNative = {
            getToken: () => window.__token === undefined ? %s : window.__token,
            getTheme: () => 'dark',
            setTheme: (t) => __calls.push('setTheme:' + t),
            openProfile: () => __calls.push('openProfile'),
            startVoice: () => { __calls.push('startVoice'); setTimeout(() => window.onVoiceResult('find a frontend developer for sunday 2 to 6 pm'), 50); },
            confirmBiometric: (r) => { __calls.push('confirmBiometric:' + r); setTimeout(() => window.onBiometricResult(window.__bio === 'ok', window.__bio), 50); },
            onLogout: () => __calls.push('onLogout'),
            requireLogin: () => __calls.push('requireLogin'),
          };""" % json.dumps(token)
        await cmd("Page.enable"); await cmd("Runtime.enable")
        await cmd("Page.addScriptToEvaluateOnNewDocument", source=fake)
        await cmd("Page.addScriptToEvaluateOnNewDocument", source=FORCE_DEMO)
        await cmd("Page.navigate", url=BASE + "/")
        await wait("document.querySelector('#feed-list')", "feed via native token")
        ok("App mode: signed in from the native token, no web login screen, nothing in localStorage",
           await js("location.hash !== '#/login' && !localStorage.getItem('ss_token') && document.documentElement.classList.contains('in-app')"))
        ok("App mode: web takes its theme from the native setting",
           await js("document.documentElement.dataset.theme === 'dark'"))
        ok("App mode: web brand/theme/sign-out controls are hidden (native toolbar has them)",
           await js("getComputedStyle(document.querySelector('.top-actions')).display === 'none'"))
        await js("document.querySelector('[data-nav=profile]').click()")
        ok("Profile tab opens the native profile screen", await js("__calls.includes('openProfile') && location.hash !== '#/profile'"))

        pid = await js("fetch('/api/projects?q=FinPulse',{headers:{Authorization:'Bearer '+SquadSyncNative.getToken()}}).then(r=>r.json()).then(p=>p[0].id)")
        await js(f"location.hash='#/project/{pid}/assistant'")
        await wait("document.querySelector('[data-act=voice]')", "mic button")
        await js("document.querySelector('[data-act=voice]').click()")
        await wait("document.querySelector('#goal').value.includes('frontend developer')", "voice transcript")
        ok("Voice: transcript fills the box and is NOT submitted automatically",
           await js("__calls.includes('startVoice') && !document.querySelector('#assist-result .banner')"))
        await js("document.querySelector('form[data-form=askAssistant] button[type=submit]').click()")
        await wait("document.querySelector('input[name=pick]:checked')", "matches")
        await js("document.querySelector('form[data-form=draftSelected] button[type=submit]').click()")
        await wait("document.querySelector('#drafts a.btn')", "draft")
        await js("document.querySelector('#drafts a.btn').click()")
        await wait("document.querySelector('[data-act=approve]')", "review")

        await js("window.__bio = 'cancelled'; document.querySelector('[data-act=approve]').click()")
        await asyncio.sleep(1.0)
        ok("Approval gate: cancelled biometric sends nothing",
           await settles("__calls.some(c => c.startsWith('confirmBiometric')) && document.querySelector('#view').textContent.includes('Draft · not sent') && !document.querySelector('dialog[open]')"),
           await js("JSON.stringify([__calls.filter(c => c.startsWith('confirmBiometric')).length, document.querySelector('#view').textContent.includes('Draft · not sent'), !!document.querySelector('dialog[open]')])"))
        await js("window.__bio = 'unavailable'; document.querySelector('[data-act=approve]').click()")
        await wait("document.querySelector('dialog[open]')", "fallback confirm dialog")
        ok("Approval gate: no biometrics on the phone falls back to the confirm step", True)
        await js("document.querySelector('#confirm button[value=no]').click()")
        await asyncio.sleep(0.4)
        await js("window.__bio = 'ok'; document.querySelector('[data-act=approve]').click()")
        await wait("document.querySelector('#view').textContent.includes('Sent · awaiting reply')", "sent")
        ok("Approval gate: successful biometric sends the invitation", True)

        # Session rejected by the server -> hand control back to the native sign-in
        post("/api/auth/logout", token=token)
        await js("__calls.length = 0; location.hash = '#/feed'")
        await wait("__calls.includes('requireLogin')", "requireLogin after 401")
        ok("Expired session asks the native shell to sign in again", True)
    post("/api/demo/reset")


try:
    asyncio.run(main())
finally:
    close_browser(proc)
print(f"\n{sum(steps)}/{len(steps)} bridge checks passed")
sys.exit(0 if all(steps) and steps else 1)
