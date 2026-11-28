"""Join requests: a student asks for an open role, the captain reviews the profile and decides."""
import threading

from conftest import finpulse, login


def notes(client, headers, kind: str) -> list[dict]:
    return [n for n in client.get("/api/notifications", headers=headers).json()["items"] if n["kind"] == kind]


def role_id(project: dict, name: str) -> int:
    return next(r["id"] for r in project["roles"] if r["name"] == name)


def ask(client, headers, pid: int, rid: int, message: str = ""):
    return client.post(f"/api/projects/{pid}/requests", headers=headers, json={"role_id": rid, "message": message})


def setup(client) -> dict:
    who = {name: login(client, name) for name in ("aarav", "kabir", "ananya", "meera", "zoya")}
    project = finpulse(client, who["aarav"])
    return {**who, "pid": project["id"], "frontend": role_id(project, "Frontend developer"),
            "pitch": role_id(project, "Pitch lead")}


def test_request_reaches_the_captain_with_profile_skills_and_availability(client):
    t = setup(client)
    pid = t["pid"]

    # Before asking: the visitor sees which open roles they may request, decided by the matching rule.
    options = client.get(f"/api/projects/{pid}/request-options", headers=t["kabir"]).json()
    by_name = {r["name"]: r for r in options["open_roles"]}
    assert by_name["Frontend developer"]["eligible"] and by_name["Frontend developer"]["fit"] == "full"
    assert not by_name["Pitch lead"]["eligible"] and options["latest"] is None

    sent = ask(client, t["kabir"], pid, t["frontend"], "I built two React apps and I am free on Saturday.")
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "pending" and sent.json()["role_name"] == "Frontend developer"

    # Asking fills nothing.
    project = finpulse(client, t["aarav"])
    assert len(project["roster"]) == 1 and project["pending_requests"] == 1
    assert finpulse(client, t["kabir"])["my_request"] == {"id": sent.json()["id"], "role_id": t["frontend"]}
    assert finpulse(client, t["kabir"])["pending_requests"] is None            # the count is the captain's
    assert finpulse(client, t["meera"])["my_request"] is None

    told = notes(client, t["aarav"], "join_request")
    assert len(told) == 1 and told[0]["title"] == "Kabir Malhotra asked to join FinPulse"
    assert told[0]["route"] == f"#/project/{pid}/requests"

    # What the captain reviews: profile, skills, availability, reputation and the match evidence.
    listing = client.get(f"/api/projects/{pid}/requests", headers=t["aarav"]).json()
    assert len(listing["pending"]) == 1 and listing["decided"] == []
    item = listing["pending"][0]
    assert item["message"].startswith("I built two React apps")
    assert "React" in item["candidate"]["skills"] and item["candidate"]["availability"]
    assert "reputation" in item["candidate"] and "email" not in item["candidate"]
    assert item["match"]["fit"] == "full" and "React" in item["match"]["matched_skills"]
    assert any(line.startswith("Available") for line in item["match"]["evidence"])

    dash = client.get(f"/api/projects/{pid}/dashboard", headers=t["aarav"]).json()
    assert dash["counts"]["join_requests"] == 1 == len(dash["join_requests"])

    # Only the captain sees the requests.
    assert client.get(f"/api/projects/{pid}/requests", headers=t["kabir"]).status_code == 403
    assert client.get(f"/api/projects/{pid}/requests", headers=t["meera"]).status_code == 403


def test_who_may_ask(client):
    t = setup(client)
    pid = t["pid"]
    # Missing a required skill: refused by the matching rule, not by the captain.
    assert ask(client, t["meera"], pid, t["frontend"]).status_code == 403
    # Qualified but not free in the working window: may ask, and the captain is shown that plainly.
    assert ask(client, t["ananya"], pid, t["frontend"]).status_code == 200
    item = client.get(f"/api/projects/{pid}/requests", headers=t["aarav"]).json()["pending"][0]
    assert item["match"]["fit"] == "none" and any(e.startswith("Not available") for e in item["match"]["evidence"])
    # One waiting request per team at a time.
    assert ask(client, t["ananya"], pid, t["frontend"]).status_code == 409
    # The captain and members cannot ask; a filled role or another team's role cannot be asked for.
    assert ask(client, t["aarav"], pid, t["frontend"]).status_code == 409
    backend = role_id(finpulse(client, t["aarav"]), "Backend developer")
    assert ask(client, t["kabir"], pid, backend).status_code == 409
    assert ask(client, t["kabir"], pid, 999999).status_code == 409
    assert ask(client, t["kabir"], 999999, t["frontend"]).status_code == 404
    assert len(notes(client, t["aarav"], "join_request")) == 1


def test_approve_fills_the_role_once_and_tells_the_candidate(client):
    t = setup(client)
    pid = t["pid"]
    rid = ask(client, t["kabir"], pid, t["frontend"]).json()["id"]
    url = f"/api/requests/{rid}/approve"
    assert client.post(url, headers=t["aarav"], json={}).status_code == 400                        # no confirm
    assert client.post(url, headers=t["kabir"], json={"confirm": True}).status_code == 403         # the candidate
    assert client.post(url, headers=t["meera"], json={"confirm": True}).status_code == 403         # an outsider
    assert len(finpulse(client, t["aarav"])["roster"]) == 1

    out = client.post(url, headers=t["aarav"], json={"confirm": True})
    assert out.status_code == 200 and out.json()["status"] == "approved" and out.json()["already_approved"] is False
    project = finpulse(client, t["kabir"])
    assert project["is_member"] and project["join_code"] == "FINPULSE-2026" and project["my_request"] is None
    member = next(m for m in project["roster"] if m["name"] == "Kabir Malhotra")
    assert member["role"] == "Frontend developer" and member["via"] == "request"

    told = notes(client, t["kabir"], "join_request_approved")
    assert len(told) == 1 and told[0]["title"] == "You are on FinPulse"
    assert "Aarav Mehta approved your request" in told[0]["body"] and told[0]["route"] == f"#/project/{pid}"

    # A second approval (double tap) changes nothing and tells nobody again.
    again = client.post(url, headers=t["aarav"], json={"confirm": True})
    assert again.status_code == 200 and again.json()["already_approved"] is True
    assert len(notes(client, t["kabir"], "join_request_approved")) == 1
    assert len(finpulse(client, t["aarav"])["roster"]) == 2
    # Decided requests cannot be rejected or withdrawn afterwards.
    assert client.post(f"/api/requests/{rid}/reject", headers=t["aarav"], json={}).status_code == 409
    assert client.post(f"/api/requests/{rid}/withdraw", headers=t["kabir"]).status_code == 409
    listing = client.get(f"/api/projects/{pid}/requests", headers=t["aarav"]).json()
    assert listing["pending"] == [] and [d["status"] for d in listing["decided"]] == ["approved"]


def test_reject_tells_the_candidate_and_leaves_the_role_open(client):
    t = setup(client)
    pid = t["pid"]
    rid = ask(client, t["kabir"], pid, t["frontend"]).json()["id"]
    assert client.post(f"/api/requests/{rid}/reject", headers=t["kabir"], json={}).status_code == 403
    out = client.post(f"/api/requests/{rid}/reject", headers=t["aarav"], json={"note": "We need Sunday hours."})
    assert out.status_code == 200 and out.json()["status"] == "rejected"

    told = notes(client, t["kabir"], "join_request_rejected")
    assert len(told) == 1 and told[0]["title"] == "Your request to join FinPulse was not accepted"
    assert "We need Sunday hours." in told[0]["body"]
    project = finpulse(client, t["aarav"])
    assert len(project["roster"]) == 1 and "Frontend developer" in [r["name"] for r in project["open_roles"]]
    # The decision stays visible to the candidate on the project page.
    latest = client.get(f"/api/projects/{pid}/request-options", headers=t["kabir"]).json()["latest"]
    assert latest["status"] == "rejected" and latest["decision_note"] == "We need Sunday hours."

    assert client.post(f"/api/requests/{rid}/reject", headers=t["aarav"], json={}).status_code == 409
    assert client.post(f"/api/requests/{rid}/approve", headers=t["aarav"], json={"confirm": True}).status_code == 409
    assert len(notes(client, t["kabir"], "join_request_rejected")) == 1
    # They may ask again later.
    assert ask(client, t["kabir"], pid, t["frontend"]).status_code == 200


def test_withdraw_is_silent_and_only_for_the_candidate(client):
    t = setup(client)
    pid = t["pid"]
    rid = ask(client, t["kabir"], pid, t["frontend"]).json()["id"]
    assert client.post(f"/api/requests/{rid}/withdraw", headers=t["meera"]).status_code == 404
    assert client.post(f"/api/requests/{rid}/withdraw", headers=t["kabir"]).json()["status"] == "withdrawn"
    assert finpulse(client, t["aarav"])["pending_requests"] == 0
    assert client.post(f"/api/requests/{rid}/approve", headers=t["aarav"], json={"confirm": True}).status_code == 409
    assert not notes(client, t["kabir"], "join_request_approved") and not notes(client, t["kabir"], "join_request_rejected")


def test_role_filled_another_way_closes_waiting_requests_and_tells_them(client):
    t = setup(client)
    pid = t["pid"]
    kabir_req = ask(client, t["kabir"], pid, t["frontend"]).json()["id"]
    ananya_req = ask(client, t["ananya"], pid, t["frontend"]).json()["id"]
    meera_req = ask(client, t["meera"], pid, t["pitch"]).json()["id"]

    # Approving Kabir fills the role: Ananya's request for it is closed and she is told.
    client.post(f"/api/requests/{kabir_req}/approve", headers=t["aarav"], json={"confirm": True})
    closed = notes(client, t["ananya"], "join_request_closed")
    assert len(closed) == 1 and closed[0]["title"] == "The Frontend developer role on FinPulse was filled"
    assert client.post(f"/api/requests/{ananya_req}/approve", headers=t["aarav"],
                       json={"confirm": True}).status_code == 409
    assert [m["name"] for m in finpulse(client, t["aarav"])["roster"]].count("Ananya Iyer") == 0

    # Meera joins with the team code instead of waiting: her own request no longer applies.
    assert client.post("/api/join/FINPULSE-2026", headers=t["meera"],
                       json={"role_id": t["pitch"], "confirm": True}).status_code == 200
    assert client.post(f"/api/requests/{meera_req}/approve", headers=t["aarav"],
                       json={"confirm": True}).status_code == 409
    listing = client.get(f"/api/projects/{pid}/requests", headers=t["aarav"]).json()
    assert listing["pending"] == []
    assert {d["user_name"]: d["status"] for d in listing["decided"]} == {
        "Kabir Malhotra": "approved", "Ananya Iyer": "expired", "Meera Nair": "withdrawn"}
    assert not notes(client, t["meera"], "join_request_closed")


def test_two_approvals_for_the_last_place_have_one_winner(client):
    t = setup(client)
    pid = t["pid"]
    first = ask(client, t["kabir"], pid, t["frontend"]).json()["id"]
    second = ask(client, t["ananya"], pid, t["frontend"]).json()["id"]
    results = {}

    def go(rid):
        results[rid] = client.post(f"/api/requests/{rid}/approve", headers=t["aarav"], json={"confirm": True}).status_code

    threads = [threading.Thread(target=go, args=(rid,)) for rid in (first, second)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert sorted(results.values()) == [200, 409], results
    project = finpulse(client, t["aarav"])
    assert len([m for m in project["roster"] if m["role"] == "Frontend developer"]) == 1
    approved = len(notes(client, t["kabir"], "join_request_approved")) + len(notes(client, t["ananya"], "join_request_approved"))
    closed = len(notes(client, t["kabir"], "join_request_closed")) + len(notes(client, t["ananya"], "join_request_closed"))
    assert (approved, closed) == (1, 1)
