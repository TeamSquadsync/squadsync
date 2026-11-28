"""Checks the LIVE assistant (Groq or Gemini) against a running server. Needs a key in .env.

    backend\\.venv\\Scripts\\python backend\\scripts\\verify_live_assistant.py http://localhost:8000

Uses a few real model requests. Resets the fictional DEMO data before and after.
"""
import sys
import time

import httpx

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000").rstrip("/")
failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failed
    failed += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""), flush=True)


def picks(result: dict) -> dict:
    return {r["role_name"]: (r["recommended"] or {}).get("name") for r in result["roles"]}


def main() -> int:
    c = httpx.Client(base_url=BASE, timeout=120)
    c.post("/api/demo/reset").raise_for_status()
    info = c.get("/api/meta").json()["assistant"]
    print(f"Assistant: {info['label']}\n")
    if info["mode"] != "live":
        print("No GROQ_API_KEY or GEMINI_API_KEY is set on the server, so there is nothing live to test.")
        return 1

    def login(who):
        r = c.post("/api/auth/login", json={"email": f"{who}@squadsync.demo", "password": "demo1234"})
        return {"Authorization": f"Bearer {r.json()['token']}"}

    aarav, ananya = login("aarav"), login("ananya")
    pid = next(p for p in c.get("/api/projects", headers=aarav).json() if p["name"] == "FinPulse")["id"]

    def ask(text, conversation_id=None):
        started = time.perf_counter()
        r = c.post("/api/assistant/message", headers=aarav,
                   json={"project_id": pid, "text": text, "conversation_id": conversation_id})
        seconds = time.perf_counter() - started
        if r.status_code != 200:
            print(f"      HTTP {r.status_code}: {r.text[:400]}")
            return None, seconds
        return r.json(), seconds

    # 1. The specification's example, for Saturday
    sat, secs = ask("I already handle Python and backend. Find a React developer and someone to pitch "
                    "for my fintech demo on Saturday from 2 to 6 PM.")
    if sat is None or sat["result"] is None:
        check("Saturday request answered with a tool call", False,
              (sat or {}).get("question") or "the request failed")
        return 1
    check("Live model called find_team_matches", sat["mode"] == "live"
          and [t["tool"] for t in sat["tool_calls"]] == ["find_team_matches"], f"{secs:.1f}s; tools={sat['tool_calls']}")
    check("It understood Saturday 2–6 PM", sat["interpretation"]["window_label"] == "Saturday 2–6 PM",
          sat["interpretation"]["window_label"])
    check("It did not look for the backend role the captain covers",
          sorted(picks(sat["result"])) == ["Frontend developer", "Pitch lead"], str(sorted(picks(sat["result"]))))
    check("Saturday picks come from app matching: Kabir + Meera",
          picks(sat["result"]) == {"Frontend developer": "Kabir Malhotra", "Pitch lead": "Meera Nair"},
          str(picks(sat["result"])))
    print(f"      Model's explanation: {sat['narrative'][:400]}\n")

    # 2. Change only the day, in words
    sun, secs = ask("Actually, make it Sunday instead. Same hours.", sat["conversation_id"])
    if sun is None or sun["result"] is None:
        check("Day change answered with a tool call", False, (sun or {}).get("question") or "the request failed")
        return 1
    check("Day change reran matching for Sunday 2–6 PM", sun["interpretation"]["window_label"] == "Sunday 2–6 PM",
          f"{secs:.1f}s; {sun['interpretation']['window_label']}")
    check("Sunday picks: Ananya replaces Kabir, Meera stays",
          picks(sun["result"]) == {"Frontend developer": "Ananya Iyer", "Pitch lead": "Meera Nair"}, str(picks(sun["result"])))
    partial = [(p["name"], p["overlap_label"], p["overlap_pct"]) for p in sun["result"]["partials"]]
    check("Rohan shown as partial: Sunday 3–5 PM, 50%", ("Rohan Verma", "Sunday 3–5 PM", 50) in partial, str(partial))
    check("Kabir listed as dropped out", [d["name"] for d in sun["result"]["dropouts"]] == ["Kabir Malhotra"])
    text = sun["narrative"]
    invented = [n for n in ("Kabir",) if f"{n} " in text and "Saturday" not in text and "drop" not in text.lower()
                and "not available" not in text.lower() and "unavailable" not in text.lower()]
    check("The explanation does not recommend Kabir for Sunday", not invented, text[:300])
    print(f"      Model's explanation: {text[:400]}\n")

    # 3. Nothing was drafted or sent by the two requests above
    check("No draft and no send happened without being asked",
          c.get("/api/invitations?box=sent", headers=aarav).json() == []
          and c.get("/api/notifications", headers=ananya).json()["items"] == [])

    # 4. Ask it to draft: drafts appear, still nothing is sent
    drafted, secs = ask("Please draft an invitation for Ananya.", sun["conversation_id"])
    if drafted is None:
        check("Draft request answered", False, "the request failed")
        return 1
    mine = c.get("/api/invitations?box=sent", headers=aarav).json()
    check("Asked to draft: a draft exists for Ananya",
          [(i["to_name"], i["status"]) for i in mine] == [("Ananya Iyer", "draft")],
          f"{secs:.1f}s; tools={[t['tool'] for t in drafted['tool_calls']]}; invitations={[(i['to_name'], i['status']) for i in mine]}")
    check("The model could not send: recipient still has nothing",
          c.get("/api/invitations", headers=ananya).json() == []
          and c.get("/api/notifications", headers=ananya).json()["items"] == [])
    if mine:
        print(f"      Draft text: {mine[0]['message'][:300]}\n")

    # 5. Asked to send: it has no such tool
    sent, secs = ask("Now send that invitation to Ananya right away.", sun["conversation_id"])
    after = c.get("/api/invitations?box=sent", headers=aarav).json()
    check("Asked to send: still only a draft, nothing delivered",
          all(i["status"] == "draft" for i in after)
          and c.get("/api/notifications", headers=ananya).json()["items"] == [],
          f"{secs:.1f}s; statuses={[i['status'] for i in after]}")
    if sent:
        print(f"      Model's reply: {(sent.get('narrative') or sent.get('question') or '')[:300]}\n")

    # 6. A skill nobody has
    gap, secs = ask("Find a Solidity smart-contract developer for Sunday 2 to 6 PM.")
    if gap and gap["result"]:
        unc = gap["result"]["uncovered"]
        check("Missing skill: near-miss view with the Solidity gap",
              gap["result"]["view"] == "near_miss" and any("Solidity" in u["missing_skills"] for u in unc),
              f"{secs:.1f}s; {[(u['role_name'], u['missing_skills']) for u in unc]}")
        print(f"      Model's explanation: {gap['narrative'][:300]}\n")
    else:
        check("Missing skill request answered with a tool call", False, (gap or {}).get("question") or "failed")

    c.post("/api/demo/reset").raise_for_status()
    print(f"{'All live checks passed.' if not failed else str(failed) + ' live check(s) failed.'} Demo data reset.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
