"""Phase 1 checks against a RUNNING server (real HTTP, real SQLite file).

    backend\\.venv\\Scripts\\python backend\\scripts\\verify_phase1.py http://localhost:8000

It calls POST /api/demo/reset first and again at the end, so only fictional demo rows are touched.
"""
import sys
import threading

import httpx

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8000"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""))


def login(client: httpx.Client, who: str) -> dict:
    r = client.post("/api/auth/login", json={"email": f"{who}@squadsync.demo", "password": "demo1234"})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['token']}"}


def picks(result: dict) -> dict:
    return {r["role_name"]: (r["recommended"] or {}).get("name") for r in result["roles"]}


def main() -> int:
    c = httpx.Client(base_url=BASE, timeout=20)
    c.post("/api/demo/reset").raise_for_status()
    mode = c.get("/api/meta").json()["assistant"]["mode"]
    print(f"Server {BASE} · assistant mode: {mode} (these checks force the demo path)\n")

    aarav, ananya, meera, zoya = (login(c, n) for n in ("aarav", "ananya", "meera", "zoya"))
    project = next(p for p in c.get("/api/projects", headers=aarav).json() if p["name"] == "FinPulse")
    pid = project["id"]

    def ask(text="", **extra):
        r = c.post("/api/assistant/message", headers=aarav,
                   json={"project_id": pid, "text": text, "force_demo": True, **extra})
        r.raise_for_status()
        return r.json()

    # 1. Saturday -> Sunday switch
    sat = ask("I already handle Python and backend. Find a frontend developer and a pitch teammate "
              "for Saturday from 2 to 6 PM.")
    sun = ask(conversation_id=sat["conversation_id"], overrides={"day": 6})
    check("Saturday recommends Kabir (React) + Meera (pitch)",
          picks(sat["result"]) == {"Frontend developer": "Kabir Malhotra", "Pitch lead": "Meera Nair"},
          str(picks(sat["result"])))
    check("Sunday switches React to Ananya, pitch stays Meera",
          picks(sun["result"]) == {"Frontend developer": "Ananya Iyer", "Pitch lead": "Meera Nair"},
          str(picks(sun["result"])))
    check("Kabir is listed as dropped out after the change",
          [d["name"] for d in sun["result"]["dropouts"]] == ["Kabir Malhotra"],
          sun["result"]["dropouts"][0]["reason"] if sun["result"]["dropouts"] else "none")
    check("Full proposal includes a 2-hour kickoff inside the window",
          sun["result"]["view"] == "full_proposal" and sun["result"]["kickoff"][0]["start"] == 840
          and sun["result"]["kickoff"][-1]["end"] == 960,
          " | ".join(k["label"] for k in sun["result"]["kickoff"]))

    # 2. Rohan's partial overlap
    rohan = next((p for p in sun["result"]["partials"] if p["name"] == "Rohan Verma"), None)
    check("Rohan is a partial match: Sunday 3–5 PM, 2 hours, 50%",
          rohan and (rohan["overlap_label"], rohan["overlap_minutes"], rohan["overlap_pct"]) ==
          ("Sunday 3–5 PM", 120, 50) and rohan["fit"] == "partial",
          f"{rohan['overlap_label']}, {rohan['overlap_minutes']} min, {rohan['overlap_pct']}%" if rohan else "missing")

    # 3. Missing skill
    gap = ask("Find a React developer and a Solidity developer for Sunday 2-6 PM")
    unc = gap["result"]["uncovered"]
    check("Missing skill gives a near-miss view with the gap and an adjustment",
          gap["result"]["view"] == "near_miss" and unc and unc[0]["missing_skills"] == ["Solidity"],
          unc[0]["adjustment"]["text"] if unc else "no gap")

    # 4. Drafts send nothing
    role = next(r for r in sun["result"]["roles"] if r["role_name"] == "Frontend developer")
    drafted = c.post("/api/assistant/draft", headers=aarav, json={
        "project_id": pid, "conversation_id": sun["conversation_id"],
        "selections": [{"role_id": role["role_id"], "user_id": role["recommended"]["user_id"]}]}).json()
    inv = drafted["drafts"][0]
    inbox = c.get("/api/notifications", headers=ananya).json()
    received = c.get("/api/invitations", headers=ananya).json()
    check("Draft created; recipient inbox and invitation list still empty",
          inv["status"] == "draft" and inbox["items"] == [] and received == []
          and c.get(f"/api/invitations/{inv['id']}", headers=ananya).status_code == 404,
          f"draft #{inv['id']} to {inv['to_name']}; inbox={len(inbox['items'])}, invitations={len(received)}")

    # 5. Unauthorised sending
    url = f"/api/invitations/{inv['id']}/approve"
    codes = [c.post(url, json={"confirm": True}).status_code,
             c.post(url, headers=meera, json={"confirm": True}).status_code,
             c.post(url, headers=ananya, json={"confirm": True}).status_code,
             c.post(url, headers=aarav, json={"confirm": False}).status_code]
    check("Unauthorised sending is refused (no token 401, other student 403, recipient 403, no confirm 400)",
          codes == [401, 403, 403, 400] and c.get("/api/notifications", headers=ananya).json()["items"] == [],
          str(codes))

    # 6. Duplicate approval: three concurrent taps plus a retry
    outcomes: list[dict] = []

    def tap():
        with httpx.Client(base_url=BASE, timeout=20) as t:
            outcomes.append(t.post(url, headers={**aarav, "Idempotency-Key": "demo-tap"},
                                   json={"confirm": True}).json())
    taps = [threading.Thread(target=tap) for _ in range(3)]
    [t.start() for t in taps]
    [t.join() for t in taps]
    tap()
    inbox = c.get("/api/notifications", headers=ananya).json()["items"]
    check("Duplicate approval sends exactly once (4 requests, 1 notification)",
          sum(o["newly_sent"] for o in outcomes) == 1 and len(inbox) == 1,
          f"newly_sent={[o['newly_sent'] for o in outcomes]}, recipient notifications={len(inbox)}")
    dash = c.get(f"/api/projects/{pid}/dashboard", headers=aarav).json()
    check("Pending invitation leaves the role open",
          dash["counts"]["open_roles"] == 2 and dash["counts"]["pending_invitations"] == 1, str(dash["counts"]))

    # 7. Acceptance updates the roster
    acc = c.post(f"/api/invitations/{inv['id']}/accept", headers=ananya)
    dash = c.get(f"/api/projects/{pid}/dashboard", headers=aarav).json()
    roster = {m["name"]: m["role"] for m in dash["roster"]}
    check("Acceptance updates roster, open roles and dashboard",
          acc.status_code == 200 and roster.get("Ananya Iyer") == "Frontend developer"
          and dash["counts"] == {"team_size": 2, "filled_roles": 2, "open_roles": 1,
                                 "pending_invitations": 0, "drafts": 0, "join_requests": 0}
          and dash["project"]["window"]["label"] == "Sunday 2–6 PM",
          f"{roster}; counts={dash['counts']}")

    # 8. Two students race for the last role (one by invitation, one by join code)
    pitch = dash["open_roles"][0]
    d2 = c.post("/api/assistant/draft", headers=aarav, json={
        "project_id": pid, "conversation_id": sun["conversation_id"],
        "selections": [{"role_id": pitch["id"], "user_id": next(
            r for r in sun["result"]["roles"] if r["role_name"] == "Pitch lead")["recommended"]["user_id"]}]}).json()
    inv2 = d2["drafts"][0]
    c.post(f"/api/invitations/{inv2['id']}/approve", headers=aarav, json={"confirm": True}).raise_for_status()
    race: dict[str, int] = {}
    gate = threading.Barrier(2)

    def run(name, do):
        with httpx.Client(base_url=BASE, timeout=20) as t:
            gate.wait()
            race[name] = do(t).status_code
    racers = [
        threading.Thread(target=run, args=("meera accepts invitation", lambda t: t.post(
            f"/api/invitations/{inv2['id']}/accept", headers=meera))),
        threading.Thread(target=run, args=("zoya joins with code", lambda t: t.post(
            "/api/join/FINPULSE-2026", headers=zoya, json={"role_id": pitch["id"], "confirm": True}))),
    ]
    [t.start() for t in racers]
    [t.join() for t in racers]
    final = c.get(f"/api/projects/{pid}", headers=aarav).json()
    holders = [m["name"] for m in final["roster"] if m["role"] == "Pitch lead"]
    check("Race for the last role: exactly one winner, the other gets 409",
          sorted(race.values()) == [200, 409] and len(holders) == 1 and not final["open_roles"],
          f"{race}; Pitch lead = {holders}")

    c.post("/api/demo/reset").raise_for_status()
    failed = [n for n, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed. Demo data reset to its starting state.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
