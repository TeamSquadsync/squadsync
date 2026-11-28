"""End-to-end API tests against a real (temporary) SQLite database."""
import threading

from fastapi.testclient import TestClient

from app.main import app

from conftest import finpulse, login

SAT_GOAL = "I already handle Python and backend. Find a frontend developer and a pitch teammate for Saturday 2 to 6 PM."


def ask(client, headers, project_id, text="", **extra):
    r = client.post("/api/assistant/message", headers=headers, json={"project_id": project_id, "text": text, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def picks(result):
    return {r["role_name"]: (r["recommended"] or {}).get("name") for r in result["roles"]}


def draft_for(client, headers, project, answer, role_name):
    role = next(r for r in answer["result"]["roles"] if r["role_name"] == role_name)
    r = client.post("/api/assistant/draft", headers=headers, json={
        "project_id": project["id"], "conversation_id": answer["conversation_id"],
        "selections": [{"role_id": role["role_id"], "user_id": role["recommended"]["user_id"]}]})
    assert r.status_code == 200, r.text
    return r.json()["drafts"][0]


def test_saturday_to_sunday_switch(client):
    aarav = login(client, "aarav")
    project = finpulse(client, aarav)

    sat = ask(client, aarav, project["id"], SAT_GOAL)
    assert sat["mode"] == "demo"
    assert sat["interpretation"]["window_label"] == "Saturday 2–6 PM"
    assert picks(sat["result"]) == {"Frontend developer": "Kabir Malhotra", "Pitch lead": "Meera Nair"}
    assert sat["result"]["view"] == "full_proposal" and len(sat["result"]["kickoff"]) == 4
    assert sat["result"]["kickoff"][0]["start"] == 14 * 60 and sat["result"]["kickoff"][-1]["end"] == 16 * 60
    assert "React" in sat["result"]["roles"][0]["recommended"]["why"]

    # Change only the day (the interpretation chip), same conversation.
    sun = ask(client, aarav, project["id"], conversation_id=sat["conversation_id"], overrides={"day": 6})
    assert sun["interpretation"]["window_label"] == "Sunday 2–6 PM"
    assert picks(sun["result"]) == {"Frontend developer": "Ananya Iyer", "Pitch lead": "Meera Nair"}
    rohan = sun["result"]["partials"][0]
    assert (rohan["name"], rohan["overlap_minutes"], rohan["overlap_pct"], rohan["overlap_label"]) == \
           ("Rohan Verma", 120, 50, "Sunday 3–5 PM")
    dropouts = sun["result"]["dropouts"]
    assert [d["name"] for d in dropouts] == ["Kabir Malhotra"] and "Saturday 2–6 PM" in dropouts[0]["reason"]

    # The same change typed as text also works.
    typed = ask(client, aarav, project["id"], "Change Saturday to Sunday", conversation_id=sat["conversation_id"])
    assert picks(typed["result"])["Frontend developer"] == "Ananya Iyer"


def test_missing_skill_gives_near_miss_view(client):
    aarav = login(client, "aarav")
    project = finpulse(client, aarav)
    out = ask(client, aarav, project["id"], "Find a React developer and a Solidity developer for Sunday 2-6 PM")
    assert out["result"]["view"] == "near_miss" and out["result"]["kickoff"] is None
    gap = out["result"]["uncovered"][0]
    assert gap["role_name"] == "Smart-contract developer" and gap["missing_skills"] == ["Solidity"]
    assert "No student lists Solidity" in gap["adjustment"]["text"]
    assert picks(out["result"])["Frontend developer"] == "Ananya Iyer"

    # The seeded ChainLedger project shows the same gap through plain matching.
    neha = login(client, "neha")
    chain = next(p for p in client.get("/api/projects", headers=neha).json() if p["name"] == "ChainLedger")
    plain = client.get(f"/api/projects/{chain['id']}/matches", headers=neha).json()
    assert plain["view"] == "near_miss"
    assert any(u["missing_skills"] == ["Solidity"] for u in plain["uncovered"])


def test_draft_sends_nothing_then_approve_is_idempotent_and_authorised(client):
    aarav, ananya, meera = login(client, "aarav"), login(client, "ananya"), login(client, "meera")
    project = finpulse(client, aarav)
    sun = ask(client, aarav, project["id"], "Find a frontend developer and a pitch lead for Sunday 2 to 6 PM")
    draft = draft_for(client, aarav, project, sun, "Frontend developer")
    assert draft["status"] == "draft" and draft["to_name"] == "Ananya Iyer"
    assert draft["changes_project_window"] is True

    # Drafting created nothing for the recipient.
    assert client.get("/api/invitations", headers=ananya).json() == []
    assert client.get("/api/notifications", headers=ananya).json() == {"items": [], "unread": 0}
    assert client.get(f"/api/invitations/{draft['id']}", headers=ananya).status_code == 404
    assert client.post(f"/api/invitations/{draft['id']}/accept", headers=ananya).status_code == 404

    # Drafting the same person again reuses the draft.
    again = draft_for(client, aarav, project, sun, "Frontend developer")
    assert again["id"] == draft["id"]

    # The captain can edit the draft.
    edited = client.put(f"/api/invitations/{draft['id']}", headers=aarav, json={"message": "Hi Ananya, join us?"})
    assert edited.json()["message"] == "Hi Ananya, join us?"

    # Unauthorised sending: no token, another student, the recipient, and no confirmation.
    url = f"/api/invitations/{draft['id']}/approve"
    assert client.post(url, json={"confirm": True}).status_code == 401
    assert client.post(url, headers=meera, json={"confirm": True}).status_code == 403
    assert client.post(url, headers=ananya, json={"confirm": True}).status_code == 403
    assert client.post(url, headers=aarav, json={"confirm": False}).status_code == 400
    assert client.get("/api/notifications", headers=ananya).json()["items"] == []

    # Approve once, then a double tap and a retry with the same key.
    key = {"Idempotency-Key": "tap-1"}
    first = client.post(url, headers={**aarav, **key}, json={"confirm": True}).json()
    second = client.post(url, headers={**aarav, **key}, json={"confirm": True}).json()
    third = client.post(url, headers=aarav, json={"confirm": True}).json()
    assert (first["newly_sent"], second["newly_sent"], third["newly_sent"]) == (True, False, False)
    assert second["already_sent"] and third["already_sent"]

    inbox = client.get("/api/notifications", headers=ananya).json()
    assert len(inbox["items"]) == 1 and inbox["items"][0]["invitation_id"] == draft["id"]
    received = client.get("/api/invitations", headers=ananya).json()
    assert len(received) == 1 and received[0]["status"] == "sent"

    # A pending invitation leaves the role open; approving applied the Sunday window.
    dash = client.get(f"/api/projects/{project['id']}/dashboard", headers=aarav).json()
    assert dash["counts"] == {"team_size": 1, "filled_roles": 1, "open_roles": 2,
                              "pending_invitations": 1, "drafts": 0, "join_requests": 0}
    assert dash["project"]["window"]["label"] == "Sunday 2–6 PM"
    assert client.put(f"/api/invitations/{draft['id']}", headers=aarav,
                      json={"message": "changed after send"}).status_code == 409


def test_accept_updates_roster_and_dashboard(client):
    aarav, ananya = login(client, "aarav"), login(client, "ananya")
    project = finpulse(client, aarav)
    sun = ask(client, aarav, project["id"], "frontend developer and pitch lead on Sunday 2 to 6 PM")
    draft = draft_for(client, aarav, project, sun, "Frontend developer")
    client.post(f"/api/invitations/{draft['id']}/approve", headers=aarav, json={"confirm": True})

    done = client.post(f"/api/invitations/{draft['id']}/accept", headers=ananya)
    assert done.status_code == 200 and done.json()["invitation"]["status"] == "accepted"
    assert client.post(f"/api/invitations/{draft['id']}/accept", headers=ananya).json()["already_accepted"]

    dash = client.get(f"/api/projects/{project['id']}/dashboard", headers=aarav).json()
    assert dash["counts"] == {"team_size": 2, "filled_roles": 2, "open_roles": 1,
                              "pending_invitations": 0, "drafts": 0, "join_requests": 0}
    assert {m["name"]: m["role"] for m in dash["roster"]} == \
           {"Aarav Mehta": "Backend developer", "Ananya Iyer": "Frontend developer"}
    assert [r["name"] for r in dash["open_roles"]] == ["Pitch lead"]
    assert client.get("/api/notifications", headers=aarav).json()["items"][0]["kind"] == "invitation_accepted"

    # The assistant now only looks for the remaining role and no longer proposes Ananya.
    after = ask(client, aarav, project["id"], "who can fill what is left?")
    assert picks(after["result"]) == {"Pitch lead": "Meera Nair"}


def test_two_students_race_for_the_last_role(client):
    aarav = login(client, "aarav")
    project = finpulse(client, aarav)
    pitch = next(r for r in project["open_roles"] if r["name"] == "Pitch lead")
    codes: dict[str, int] = {}
    barrier = threading.Barrier(2)

    def join(name):
        with TestClient(app) as c:           # shares the same database file
            headers = login(c, name)
            barrier.wait()
            r = c.post("/api/join/FINPULSE-2026", headers=headers, json={"role_id": pitch["id"], "confirm": True})
            codes[name] = r.status_code

    threads = [threading.Thread(target=join, args=(n,)) for n in ("meera", "zoya")]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes.values()) == [200, 409], codes

    after = client.get(f"/api/projects/{project['id']}", headers=aarav).json()
    holders = [m["name"] for m in after["roster"] if m["role"] == "Pitch lead"]
    assert len(holders) == 1 and holders[0] in ("Meera Nair", "Zoya Khan")


def test_join_code_rules(client):
    kabir, aarav = login(client, "kabir"), login(client, "aarav")
    project = finpulse(client, aarav)
    roles = {r["name"]: r["id"] for r in project["open_roles"]}
    assert client.get("/api/join/NOPE-0000", headers=kabir).status_code == 404
    preview = client.get("/api/join/finpulse-2026", headers=kabir).json()
    assert {r["name"]: r["eligible"] for r in preview["open_roles"]} == \
           {"Frontend developer": True, "Pitch lead": False}
    url = "/api/join/FINPULSE-2026"
    assert client.post(url, headers=kabir, json={"role_id": roles["Pitch lead"], "confirm": True}).status_code == 403
    assert client.post(url, headers=kabir, json={"role_id": roles["Frontend developer"]}).status_code == 400
    assert client.post(url, headers=kabir, json={"role_id": roles["Frontend developer"], "confirm": True}).status_code == 200
    assert client.post(url, headers=kabir, json={"role_id": roles["Frontend developer"], "confirm": True}).status_code == 409
    assert project["join_code"] == "FINPULSE-2026"
    assert finpulse(client, login(client, "sara"))["join_code"] is None      # outsiders do not see the code


def test_profile_feed_and_recommendations(client):
    r = client.post("/api/auth/register", json={"email": "new@example.com", "password": "secret1", "name": "Nia"})
    nia = {"Authorization": f"Bearer {r.json()['token']}"}
    profile = {"name": "Nia Roy", "skills": ["react", "CSS"], "preferred_roles": ["Frontend developer"],
               "experience": "Built a React quiz app.", "availability": [{"day": 5, "start": 840, "end": 1080}]}
    saved = client.put("/api/me", headers=nia, json=profile).json()
    assert saved["availability"][0]["label"] == "Saturday 2–6 PM"

    assert [p["name"] for p in client.get("/api/projects?skill=solidity", headers=nia).json()] == ["ChainLedger"]
    assert {p["name"] for p in client.get("/api/projects?day=5", headers=nia).json()} == {"FinPulse", "ChainLedger"}
    assert [p["name"] for p in client.get("/api/projects?q=hostel&role=designer", headers=nia).json()] == ["CampusCart"]

    recs = client.get("/api/recommendations", headers=nia).json()
    assert [(x["project"]["name"], x["role_name"], x["fit"]) for x in recs] == \
           [("FinPulse", "Frontend developer", "full")]

    # The new profile is visible to the captain's matching straight away (same shared database).
    aarav = login(client, "aarav")
    out = ask(client, aarav, finpulse(client, aarav)["id"], "frontend developer for Saturday 2 to 6 PM")
    frontend = out["result"]["roles"][0]
    assert "Nia Roy" in [frontend["recommended"]["name"]] + [c["name"] for c in frontend["alternates"]]


def test_demo_reset_keeps_real_rows(client):
    r = client.post("/api/auth/register", json={"email": "real@example.com", "password": "secret1", "name": "Real"})
    real = {"Authorization": f"Bearer {r.json()['token']}"}
    made = client.post("/api/projects", headers=real, json={
        "name": "Real Project", "window": {"day": 2, "start": 600, "end": 720},
        "captain_role": {"name": "Lead"}, "roles": [{"name": "Frontend developer", "required_skills": ["React"]}]})
    assert made.status_code == 200 and made.json()["join_code"].startswith("REALPROJECT-")

    aarav = login(client, "aarav")
    kabir = login(client, "kabir")
    project = finpulse(client, aarav)
    role = next(r for r in project["open_roles"] if r["name"] == "Frontend developer")
    client.post("/api/join/FINPULSE-2026", headers=kabir, json={"role_id": role["id"], "confirm": True})

    assert client.post("/api/demo/reset").json()["reset"] is True
    assert client.get("/api/me", headers=real).json()["name"] == "Real"
    names = [p["name"] for p in client.get("/api/projects", headers=real).json()]
    assert "Real Project" in names and names.count("FinPulse") == 1
    fresh = finpulse(client, login(client, "aarav"))
    assert fresh["team_size"] == 1 and len(fresh["open_roles"]) == 2
    assert fresh["window"]["label"] == "Saturday 2–6 PM"


def test_only_the_captain_can_use_captain_tools(client):
    kabir, aarav = login(client, "kabir"), login(client, "aarav")
    project = finpulse(client, aarav)
    assert client.post("/api/assistant/message", headers=kabir,
                       json={"project_id": project["id"], "text": "find people"}).status_code == 403
    assert client.get(f"/api/projects/{project['id']}/dashboard", headers=kabir).status_code == 403
    assert client.post("/api/assistant/draft", headers=kabir,
                       json={"project_id": project["id"], "selections": []}).status_code == 403
    assert client.get("/api/projects").status_code == 401


def test_decline_leaves_the_role_open_and_tells_the_captain(client):
    aarav, ananya = login(client, "aarav"), login(client, "ananya")
    project = finpulse(client, aarav)
    sun = ask(client, aarav, project["id"], "frontend developer and pitch lead on Sunday 2 to 6 PM")
    draft = draft_for(client, aarav, project, sun, "Frontend developer")
    client.post(f"/api/invitations/{draft['id']}/approve", headers=aarav, json={"confirm": True})

    assert client.post(f"/api/invitations/{draft['id']}/decline", headers=aarav).status_code == 404   # not the recipient
    done = client.post(f"/api/invitations/{draft['id']}/decline", headers=ananya)
    assert done.status_code == 200 and done.json()["invitation"]["status"] == "declined"
    assert client.post(f"/api/invitations/{draft['id']}/accept", headers=ananya).status_code == 409

    dash = client.get(f"/api/projects/{project['id']}/dashboard", headers=aarav).json()
    assert dash["counts"]["open_roles"] == 2 and dash["counts"]["pending_invitations"] == 0
    assert client.get("/api/notifications", headers=aarav).json()["items"][0]["kind"] == "invitation_declined"
    # The captain can invite the same person again after a decline.
    assert draft_for(client, aarav, project, sun, "Frontend developer")["id"] != draft["id"]


def test_captain_edits_project_and_open_roles_follow(client):
    aarav, kabir = login(client, "aarav"), login(client, "kabir")
    project = finpulse(client, aarav)
    roles = [{"id": r["id"], "name": r["name"], "required_skills": r["required_skills"]}
             for r in project["roles"] if r["filled_by"] != project["captain_id"]]
    pitch_id = next(r["id"] for r in roles if r["name"] == "Pitch lead")
    body = {"name": "FinPulse", "goal": "New goal", "category": "Fintech",
            "window": {"day": 6, "start": 600, "end": 780},
            "roles": [r for r in roles if r["id"] != pitch_id] + [{"name": "UI/UX designer", "required_skills": ["Figma"]}]}

    assert client.put(f"/api/projects/{project['id']}", headers=kabir, json=body).status_code == 403
    saved = client.put(f"/api/projects/{project['id']}", headers=aarav, json=body).json()
    assert saved["goal"] == "New goal" and saved["window"]["label"] == "Sunday 10 AM–1 PM"
    assert sorted(r["name"] for r in saved["open_roles"]) == ["Frontend developer", "UI/UX designer"]
    # The captain's own filled slot is never removed by an edit, and the roster is unchanged.
    assert [(m["name"], m["role"]) for m in saved["roster"]] == [("Aarav Mehta", "Backend developer")]
    # Matching immediately uses the new roles and hours: Sara and Zoya are free Sunday 10 AM-1 PM.
    plain = client.get(f"/api/projects/{project['id']}/matches", headers=aarav).json()
    designer = next(r for r in plain["roles"] if r["role_name"] == "UI/UX designer")
    assert designer["recommended"]["name"] in ("Sara Thomas", "Zoya Khan")
    bad = {**body, "window": {"day": 6, "start": 800, "end": 700}}
    assert client.put(f"/api/projects/{project['id']}", headers=aarav, json=bad).status_code == 422
