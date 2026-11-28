r"""Needs: the backend running, and Microsoft Edge or Chrome installed.
   Run:  backend\.venv\Scripts\python backend\scripts\browser_checks\stale_join_preview.py [http://localhost:8000]
   Resets the fictional DEMO data before and after.
"""
"""Browser check: a role filled after the join preview opened; and the offline screen message."""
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
PORT = 9340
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
    zoya, meera = tok("zoya"), tok("meera")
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

        async def wait(expr, timeout=8):
            end = time.time() + timeout
            while time.time() < end:
                if await js(f"Boolean({expr})"):
                    return True
                await asyncio.sleep(0.15)
            return False

        await cmd("Page.enable"); await cmd("Runtime.enable")
        await cmd("Page.navigate", url=BASE + "/")
        await asyncio.sleep(0.5)
        await js(f"localStorage.setItem('ss_token', {json.dumps(zoya)}); location.hash='#/join/FINPULSE-2026'; location.reload()")
        await wait("document.querySelector('input[name=role_id]:not([disabled])')")
        # Zoya picks Pitch lead and ticks confirm (a ticked choice is never redrawn underneath her)...
        await js("document.querySelector('input[name=role_id]:not([disabled])').checked = true; document.querySelector('input[name=confirm]').checked = true")
        role_id = int(await js("document.querySelector('input[name=role_id]:checked').value"))
        # ...meanwhile Meera takes that role...
        call("/api/join/FINPULSE-2026", {"role_id": role_id, "confirm": True}, meera)
        await asyncio.sleep(1.0)
        ok("Preview with a ticked choice is not redrawn under the user", await js("Boolean(document.querySelector('input[name=role_id]:checked'))"))
        # ...and Zoya's confirm is refused by the server; the preview refreshes without that role.
        await js("document.querySelector('form[data-form=joinTeam] button[type=submit]').click()")
        got = await wait("document.querySelector('#toast').innerText.includes('filled')")
        toast = await js("document.querySelector('#toast').innerText")
        await wait("!document.querySelector('#view').textContent.includes('Pitch lead')")
        text = await js("document.querySelector('#view').textContent")
        ok("Role filled after the preview opened: join refused with a clear message", got, toast)
        ok("Preview refreshes and no longer offers the filled role", "Pitch lead" not in text and "Frontend developer" in text)
        roster = call("/api/join/FINPULSE-2026", token=zoya, method="GET")["project"]["roster"]
        ok("Roster has exactly one Pitch lead (Meera)", [m["name"] for m in roster if m["role"] == "Pitch lead"] == ["Meera Nair"])

        # Opening another screen with no connection shows a plain message, not a raw error.
        await cmd("Network.enable")
        await cmd("Network.emulateNetworkConditions", offline=True, latency=0, downloadThroughput=0, uploadThroughput=0)
        await js("window.dispatchEvent(new Event('offline')); location.hash='#/invitations'")
        got = await wait("document.querySelector('#view').textContent.includes('This screen needs a connection')")
        ok("Offline navigation shows a plain 'needs a connection' message", got and "Failed to fetch" not in await js("document.querySelector('#view').textContent"))
        await cmd("Network.emulateNetworkConditions", offline=False, latency=0, downloadThroughput=-1, uploadThroughput=-1)
        await js("window.dispatchEvent(new Event('online'))")
        ok("Back online the screen loads by itself", await wait("document.querySelector('#view h1') && document.querySelector('#view h1').innerText==='Invitations'"))
    finally:
        close_browser(proc)
    call("/api/demo/reset")


asyncio.run(main())
print(f"\n{sum(steps)}/{len(steps)} checks passed")
sys.exit(0 if steps and all(steps) else 1)
