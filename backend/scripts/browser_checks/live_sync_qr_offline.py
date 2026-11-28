r"""Needs: the backend running, and Microsoft Edge or Chrome installed.
   Run:  backend\.venv\Scripts\python backend\scripts\browser_checks\live_sync_qr_offline.py [http://localhost:8000]
   Resets the fictional DEMO data before and after.
"""
"""Phase 3 web checks in headless Edge: QR, live sync between two signed-in tabs, offline guard."""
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
OUT = os.path.join(tempfile.gettempdir(), "squadsync_checks"); os.makedirs(OUT, exist_ok=True)
exe = next(b for b in [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                       r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                       r"C:\Program Files\Google\Chrome\Application\chrome.exe"] if os.path.exists(b))
PORT = 9335
steps = []
def ok(name, cond, detail=""):
    steps.append(bool(cond)); print(("PASS  " if cond else "FAIL  ") + name + (f"  -- {detail}" if detail else ""), flush=True)


def call(path, body=None, token=None, method="POST"):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})})
    return json.load(urllib.request.urlopen(req))


def login(name):
    return call("/api/auth/login", {"email": f"{name}@squadsync.demo", "password": "demo1234"})["token"]


class Tab:
    def __init__(self, ws):
        self.ws, self.seq, self.errors = ws, 0, []

    async def cmd(self, method, **params):
        self.seq += 1
        await self.ws.send(json.dumps({"id": self.seq, "method": method, "params": params}))
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("method") == "Runtime.exceptionThrown":
                self.errors.append(str(msg["params"]["exceptionDetails"].get("exception", {}).get("description"))[:200])
            if msg.get("id") == self.seq:
                return msg.get("result", {})

    async def js(self, expr):
        r = await self.cmd("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise RuntimeError(str(r["exceptionDetails"])[:300])
        return r["result"].get("value")

    async def wait(self, expr, what, timeout=8):
        end = time.time() + timeout
        while time.time() < end:
            if await self.js(f"Boolean({expr})"):
                return True
            await asyncio.sleep(0.15)
        print("   timed out:", what, "|", str(await self.js("document.querySelector('#view').textContent"))[:200])
        return False

    async def open_as(self, token, hash_):
        await self.cmd("Runtime.enable"); await self.cmd("Page.enable")
        await self.cmd("Page.navigate", url=BASE + "/")
        await asyncio.sleep(0.5)
        await self.js(f"localStorage.setItem('ss_token', {json.dumps(token)}); location.hash = {json.dumps(hash_)}; location.reload()")
        await asyncio.sleep(0.8)


async def new_tab(context_id=None):
    url = f"http://127.0.0.1:{PORT}/json/new?about:blank"
    info = json.load(urllib.request.urlopen(urllib.request.Request(url, method="PUT")))
    return Tab(await websockets.connect(info["webSocketDebuggerUrl"], max_size=50_000_000))


async def main():
    call("/api/demo/reset")
    aarav, ananya = login("aarav"), login("ananya")
    pid = next(p for p in call("/api/projects?q=FinPulse", token=aarav, method="GET"))["id"]

    # Two separate browser profiles = two clients (captain and recipient).
    procs = []
    tabs = []
    for i in range(2):
        port = PORT + i
        procs.append(subprocess.Popen([exe, "--headless=new", f"--remote-debugging-port={port}", "--no-first-run",
                                       "--disable-gpu", "--window-size=412,900", f"--user-data-dir={new_profile()}",
                                       "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    try:
        for i in range(2):
            for _ in range(40):
                try:
                    pages = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT + i}/json")); break
                except Exception:
                    time.sleep(0.25)
            tabs.append(Tab(await websockets.connect(next(t for t in pages if t["type"] == "page")["webSocketDebuggerUrl"], max_size=50_000_000)))
        cap, rec = tabs

        # --- QR on the project page
        await cap.open_as(aarav, f"#/project/{pid}")
        await cap.wait("document.querySelector('#qr-box svg')", "qr svg")
        t = await cap.js("document.querySelector('#view').textContent")
        ok("Project page shows the team QR, the join code and a link", "FINPULSE-2026" in t and "/#/join/FINPULSE-2026" in t
           and await cap.js("document.querySelector('#qr-box svg').getBoundingClientRect().width > 150"))
        r = await cap.cmd("Page.captureScreenshot", format="png")
        import base64
        box = await cap.js("(()=>{const b=document.querySelector('#qr-box');b.scrollIntoView();const r=b.getBoundingClientRect();return [r.x,r.y,r.width,r.height]})()")
        r = await cap.cmd("Page.captureScreenshot", format="png", clip={"x": box[0], "y": box[1], "width": box[2], "height": box[3], "scale": 3})
        open(os.path.join(OUT, "qr_web.png"), "wb").write(base64.b64decode(r["data"]))

        # --- scan result parsing (the web half of scanning)
        await cap.js("location.hash='#/join'")
        await cap.wait("document.querySelector('#code')", "join page")
        await cap.js("window.onQrResult('squadsync://join/FINPULSE-2026')")
        await cap.wait("location.hash==='#/join/FINPULSE-2026'", "preview route")
        ok("A scanned team QR opens the preview (no automatic join)", await cap.wait("document.querySelector('#view').textContent.includes('already on this team')", "preview"))
        await cap.js("location.hash='#/join'; ")
        await asyncio.sleep(0.4)
        await cap.js("window.onQrResult('https://example.com/menu.pdf')")
        ok("A QR that is not a team code is rejected with a message",
           await cap.js("location.hash==='#/join' && document.querySelector('#toast').innerText.includes('not a SquadSync team code')"))
        await cap.js("location.hash='#/join/NOPE-0000'")
        ok("An invalid join code shows an error", await cap.wait("document.querySelector('#view').textContent.includes('not valid')", "invalid"))

        # --- live sync: captain on dashboard, recipient on invitations list; no reloads, no waiting for polls
        await cap.js(f"location.hash='#/project/{pid}/dashboard'")
        await cap.wait("document.querySelector('#live-state') && document.querySelector('#live-state').innerText==='Live updates on'", "live pill")
        ok("Dashboard reports live updates are on", await cap.js("document.querySelector('#live-state').innerText") == "Live updates on")
        await rec.open_as(ananya, "#/invitations")
        await rec.wait("document.querySelector('#view').textContent.includes('No invitations yet')", "empty list")

        out = call("/api/assistant/message", {"project_id": pid, "text": "frontend developer and pitch lead on Sunday 2 to 6 PM", "force_demo": True}, aarav)
        role = next(x for x in out["result"]["roles"] if x["role_name"] == "Frontend developer")
        draft = call("/api/assistant/draft", {"project_id": pid, "conversation_id": out["conversation_id"],
                                              "selections": [{"role_id": role["role_id"], "user_id": role["recommended"]["user_id"]}]}, aarav)["drafts"][0]
        t0 = time.time()
        got = await cap.wait("document.querySelectorAll('.tile')[4].innerText.startsWith('1')", "draft tile", timeout=4)
        ok("Captain's dashboard shows the new draft live", got, f"{time.time() - t0:.1f}s after the write")
        still_empty = await rec.js("document.querySelector('#view').textContent.includes('No invitations yet') && document.querySelector('#unread').hidden")
        ok("Recipient's open screen still shows nothing while it is a draft", still_empty)

        call(f"/api/invitations/{draft['id']}/approve", {"confirm": True}, aarav)
        t0 = time.time()
        got = await rec.wait("document.querySelector('#view').textContent.includes('Sent · awaiting reply') && document.querySelector('#unread').innerText==='1'", "live invitation", timeout=4)
        ok("Recipient sees the approved invitation and unread badge live", got, f"{time.time() - t0:.1f}s after approval")
        await cap.wait("document.querySelectorAll('.tile')[3].innerText.startsWith('1')", "pending tile", timeout=4)

        call(f"/api/invitations/{draft['id']}/accept", {}, ananya)
        t0 = time.time()
        got = await cap.wait("document.querySelectorAll('.tile')[0].innerText.startsWith('2') && document.querySelector('#sec-roster').innerText.includes('Ananya Iyer')", "live roster", timeout=4)
        ok("Captain's dashboard shows the new member live", got, f"{time.time() - t0:.1f}s after acceptance")

        # --- polling fallback: kill the socket and block reconnects, change data, the screen still catches up
        await cap.js("window.WebSocket = function(){ throw new Error('blocked for test'); }; liveSync.socket.close()")
        await cap.wait("document.querySelector('#live-state').innerText==='Refreshing every 8 seconds'", "fallback pill")
        meera = login("meera")
        pitch = next(x for x in call(f"/api/projects/{pid}", token=aarav, method="GET")["open_roles"])
        call("/api/join/FINPULSE-2026", {"role_id": pitch["id"], "confirm": True}, meera)
        got = await cap.wait("document.querySelectorAll('.tile')[0].innerText.startsWith('3')", "polled roster", timeout=12)
        ok("With the live socket down, polling still updates the dashboard", got)

        # --- inbox labels + push status without Firebase
        await rec.js("location.hash='#/inbox'")
        await rec.wait("document.querySelector('#view h1').innerText==='Inbox' && document.querySelector('#view .card.link')", "inbox")
        t = await rec.js("document.querySelector('#view').textContent")
        # This account has no phone registered, so its item is an inbox update whether or not the server has Firebase.
        ok("Inbox works and is honest about push (item is labelled an inbox update, not a push)",
           ("not set up on this server" in t or "none of your phones is registered" in t) and "inbox update (no remote push)" in t)

        # --- offline guard
        await rec.cmd("Network.enable")
        await rec.cmd("Network.emulateNetworkConditions", offline=True, latency=0, downloadThroughput=0, uploadThroughput=0)
        await rec.js("window.dispatchEvent(new Event('offline'))")
        await asyncio.sleep(0.3)
        banner = await rec.js("!document.querySelector('#offline-banner').hidden && navigator.onLine === false")
        await rec.js("document.querySelector('[data-act=logout]') && (location.hash='#/join')")
        await asyncio.sleep(0.2)
        await rec.js("(()=>{const b=document.createElement('button');b.dataset.act='accept';b.id='t-accept';document.body.appendChild(b);b.click()})()")
        blocked = await rec.js("document.querySelector('#toast').innerText.includes('offline')")
        ok("Offline: banner shown and server actions are refused with a message", banner and blocked)
        await rec.cmd("Network.emulateNetworkConditions", offline=False, latency=0, downloadThroughput=-1, uploadThroughput=-1)
        await rec.js("window.dispatchEvent(new Event('online'))")
        ok("Back online: banner goes away", await rec.wait("document.querySelector('#offline-banner').hidden", "banner hidden"))
        ok("No JavaScript errors", not cap.errors and not rec.errors, "; ".join((cap.errors + rec.errors)[:2]))
    finally:
        for p in procs:
            close_browser(p)
    call("/api/demo/reset")


asyncio.run(main())
print(f"\n{sum(steps)}/{len(steps)} Phase 3 web checks passed")
sys.exit(0 if steps and all(steps) else 1)
