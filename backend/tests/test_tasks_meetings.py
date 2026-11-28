"""Tasks with star-based reputation, and meeting requests with notifications and reminders."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from app import meetings as meetings_module
from app import push
from app.config import settings
from app.db import connect

from conftest import finpulse, login


def iso(minutes_from_now: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes_from_now)).strftime("%Y-%m-%dT%H:%M:%SZ")


def notes(client, headers) -> list[dict]:
    return client.get("/api/notifications", headers=headers).json()["items"]


@pytest.fixture()
def team(client):
    """FinPulse with Meera on it: Aarav (captain) + Meera (member). Kabir stays an outsider."""
    aarav, meera, kabir = login(client, "aarav"), login(client, "meera"), login(client, "kabir")
    project = finpulse(client, aarav)
    pitch = next(r for r in project["open_roles"] if r["name"] == "Pitch lead")
    client.post("/api/join/FINPULSE-2026", headers=meera, json={"role_id": pitch["id"], "confirm": True})
    project = finpulse(client, aarav)
    ids = {m["name"].split()[0].lower(): m["user_id"] for m in project["roster"]}
    return {"aarav": aarav, "meera": meera, "kabir": kabir, "project": project, "pid": project["id"], "ids": ids}


# ---------- stars ---------------------------------------------------------------------

def test_seeded_history_gives_demo_students_a_reputation(client):
    aarav = login(client, "aarav")
    project = finpulse(client, aarav)
    out = client.post("/api/assistant/message", headers=aarav, json={
        "project_id": project["id"], "text": "frontend developer and pitch lead for Sunday 2 to 6 PM"}).json()
    by_role = {r["role_name"]: r for r in out["result"]["roles"]}
    ananya, meera = by_role["Frontend developer"]["recommended"], by_role["Pitch lead"]["recommended"]
    # Shown as evidence, counted from stored approved tasks.
    assert ananya["reputation"] == {"stars": 10, "tasks": 2, "average": 5.0}
    assert meera["reputation"] == {"stars": 14, "tasks": 3, "average": 4.7}
    assert "Reputation: 14 stars from 3 approved tasks (average 4.7 of 5)" in meera["evidence"]
    rohan = out["result"]["partials"][0]
    assert rohan["reputation"] == {"stars": 3, "tasks": 1, "average": 3.0}
    # Reputation is information, not a ranking rule: the picks are the same people as before.
    assert (ananya["name"], meera["name"]) == ("Ananya Iyer", "Meera Nair")

    history = client.get(f"/api/users/{meera['user_id']}/reputation", headers=aarav).json()
    assert history["stars"] == 14 and [h["stars"] for h in history["history"]] == [5, 4, 5]
    assert history["history"][0]["project_name"] == "LabLink" and history["history"][0]["approved_by"] == "Neha Joshi"
    rohan_history = client.get(f"/api/users/{rohan['user_id']}/reputation", headers=aarav).json()
    assert rohan_history["in_progress"] == 1 and rohan_history["history"][0]["note"] == "Done, but two days late."


def test_task_flow_awards_stars_once_and_only_by_the_captain(client, team):
    aarav, meera, kabir, pid = team["aarav"], team["meera"], team["kabir"], team["pid"]
    meera_id = team["ids"]["meera"]
    before = client.get(f"/api/users/{meera_id}/reputation", headers=aarav).json()

    # Only the captain assigns, and only to people on the team.
    body = {"title": "Draft the pitch deck", "description": "Five slides", "assignee_id": meera_id}
    assert client.post(f"/api/projects/{pid}/tasks", headers=meera, json=body).status_code == 403
    assert client.post(f"/api/projects/{pid}/tasks", headers=kabir, json=body).status_code == 403
    outsider = client.get("/api/me", headers=kabir).json()["id"]
    assert client.post(f"/api/projects/{pid}/tasks", headers=aarav, json={**body, "assignee_id": outsider}).status_code == 422
    task = client.post(f"/api/projects/{pid}/tasks", headers=aarav, json=body).json()
    assert task["status"] == "open" and task["assignee_name"] == "Meera Nair"
    assert notes(client, meera)[0]["kind"] == "task_assigned"
    assert client.get(f"/api/projects/{pid}/tasks", headers=kabir).status_code == 403

    # Nothing can be approved, and no stars exist, until the assignee marks it done.
    assert client.post(f"/api/tasks/{task['id']}/approve", headers=aarav, json={"stars": 5}).status_code == 409
    assert client.post(f"/api/tasks/{task['id']}/submit", headers=aarav).status_code == 403
    done = client.post(f"/api/tasks/{task['id']}/submit", headers=meera).json()
    assert done["status"] == "submitted" and done["stars"] is None
    assert client.post(f"/api/tasks/{task['id']}/submit", headers=meera).status_code == 409
    assert notes(client, aarav)[0]["kind"] == "task_submitted"
    assert client.get(f"/api/users/{meera_id}/reputation", headers=aarav).json()["stars"] == before["stars"]

    # The assignee cannot award herself stars; stars must be 1-5.
    url = f"/api/tasks/{task['id']}/approve"
    assert client.post(url, headers=meera, json={"stars": 5}).status_code == 403
    assert client.post(url, headers=aarav, json={}).status_code == 422
    assert client.post(url, headers=aarav, json={"stars": 6}).status_code == 422
    approved = client.post(url, headers=aarav, json={"stars": 4, "note": "Clear story."}).json()
    assert (approved["status"], approved["stars"], approved["already_approved"]) == ("approved", 4, False)
    # A second tap, even with a different number, changes nothing.
    again = client.post(url, headers=aarav, json={"stars": 1}).json()
    assert (again["stars"], again["already_approved"]) == (4, True)

    after = client.get(f"/api/users/{meera_id}/reputation", headers=aarav).json()
    assert (after["stars"], after["tasks"]) == (before["stars"] + 4, before["tasks"] + 1)
    assert after["history"][0] == {**after["history"][0], "title": "Draft the pitch deck", "stars": 4,
                                   "project_name": "FinPulse", "approved_by": "Aarav Mehta", "note": "Clear story."}
    earned = [n for n in notes(client, meera) if n["kind"] == "task_approved"]
    assert len(earned) == 1 and earned[0]["title"] == "You earned 4 stars"
    assert earned[0]["route"] == f"#/project/{pid}/tasks"
    # History cannot be deleted; the roster and profile show the new total.
    assert client.delete(f"/api/tasks/{task['id']}", headers=aarav).status_code == 409
    roster = {m["name"]: m["reputation"]["stars"] for m in finpulse(client, aarav)["roster"]}
    assert roster["Meera Nair"] == before["stars"] + 4
    assert client.get("/api/me", headers=meera).json()["reputation"]["stars"] == before["stars"] + 4


def test_send_back_reopens_and_captains_own_task_earns_nothing(client, team):
    aarav, meera, pid = team["aarav"], team["meera"], team["pid"]
    task = client.post(f"/api/projects/{pid}/tasks", headers=aarav,
                       json={"title": "Market sizing", "assignee_id": team["ids"]["meera"]}).json()
    client.post(f"/api/tasks/{task['id']}/submit", headers=meera)
    back = client.post(f"/api/tasks/{task['id']}/return", headers=aarav, json={"note": "Add sources."}).json()
    assert back["status"] == "open" and back["review_note"] == "Add sources." and back["stars"] is None
    assert notes(client, meera)[0]["kind"] == "task_returned"
    assert client.post(f"/api/tasks/{task['id']}/return", headers=aarav, json={}).status_code == 409
    assert client.delete(f"/api/tasks/{task['id']}", headers=aarav).status_code == 200

    # The captain's own task can be finished, but nobody awards themselves stars.
    own = client.post(f"/api/projects/{pid}/tasks", headers=aarav,
                      json={"title": "Set up the API", "assignee_id": team["ids"]["aarav"]}).json()
    assert own["earns_stars"] is False
    client.post(f"/api/tasks/{own['id']}/submit", headers=aarav)
    closed = client.post(f"/api/tasks/{own['id']}/approve", headers=aarav, json={"stars": 5}).json()
    assert closed["status"] == "approved" and closed["stars"] is None
    assert client.get(f"/api/users/{team['ids']['aarav']}/reputation", headers=aarav).json()["stars"] == 0


# ---------- meetings -------------------------------------------------------------------

LINK = "https://meet.google.com/abc-defg-hij"


def test_member_request_needs_the_captain_then_everyone_is_told(client, team):
    aarav, meera, kabir, pid = team["aarav"], team["meera"], team["kabir"], team["pid"]
    body = {"topic": "Pitch run-through", "purpose": "discussion", "starts_at": iso(180), "duration_min": 30}

    assert client.post(f"/api/projects/{pid}/meetings", headers=kabir, json=body).status_code == 403
    assert client.post(f"/api/projects/{pid}/meetings", headers=meera, json={**body, "starts_at": iso(-60)}).status_code == 422
    assert client.post(f"/api/projects/{pid}/meetings", headers=meera, json={**body, "purpose": "party"}).status_code == 422
    assert client.post(f"/api/projects/{pid}/meetings", headers=meera,
                       json={**body, "meet_link": "https://evil.example/meet"}).status_code == 422

    asked = client.post(f"/api/projects/{pid}/meetings", headers=meera, json=body).json()
    assert asked["status"] == "requested" and asked["purpose_label"] == "Discussion" and asked["when_label"].endswith("IST")
    # Only the captain hears about a request; it is not on anyone's schedule yet.
    assert [n["kind"] for n in notes(client, aarav)][:1] == ["meeting_requested"]
    assert not [n for n in notes(client, meera) if n["kind"].startswith("meeting")]
    assert client.get("/api/meetings/upcoming", headers=meera).json() == []
    assert client.get(f"/api/projects/{pid}/meetings", headers=kabir).status_code == 403

    # Only the captain can accept. Accepting schedules it, stores the link and tells the team once.
    url = f"/api/meetings/{asked['id']}/accept"
    assert client.post(url, headers=meera, json={}).status_code == 403
    assert client.post(url, headers=aarav, json={"meet_link": "meet.google.com/x"}).status_code == 422
    done = client.post(url, headers=aarav, json={"meet_link": LINK}).json()
    assert (done["status"], done["meet_link"], done["already_decided"]) == ("scheduled", LINK, False)
    assert client.post(url, headers=aarav, json={}).json()["already_decided"] is True
    told = [n for n in notes(client, meera) if n["kind"] == "meeting_scheduled"]
    assert len(told) == 1 and "Pitch run-through" in told[0]["title"] and told[0]["route"] == f"#/project/{pid}/meetings"
    assert [m["topic"] for m in client.get("/api/meetings/upcoming", headers=meera).json()] == ["Pitch run-through"]
    assert client.get("/api/meetings/upcoming", headers=kabir).json() == []

    # Cancelling tells the others and takes it off the schedule.
    assert client.post(f"/api/meetings/{asked['id']}/cancel", headers=kabir).status_code == 403
    assert client.post(f"/api/meetings/{asked['id']}/cancel", headers=meera).json()["status"] == "cancelled"
    assert notes(client, aarav)[0]["kind"] == "meeting_cancelled"
    assert client.get("/api/meetings/upcoming", headers=aarav).json() == []


def test_captain_request_is_scheduled_at_once_and_declines_are_reported(client, team):
    aarav, meera, pid = team["aarav"], team["meera"], team["pid"]
    task = client.post(f"/api/projects/{pid}/tasks", headers=aarav,
                       json={"title": "Draft the deck", "assignee_id": team["ids"]["meera"]}).json()
    own = client.post(f"/api/projects/{pid}/meetings", headers=aarav, json={
        "topic": "Review the deck", "purpose": "task_review", "task_id": task["id"], "starts_at": iso(240)}).json()
    assert own["status"] == "scheduled" and own["task_title"] == "Draft the deck" and own["meet_link"] == ""
    assert [n["kind"] for n in notes(client, meera)][:1] == ["meeting_scheduled"]

    # The link can be added later by the captain or the requester; the team is told.
    assert client.put(f"/api/meetings/{own['id']}/link", headers=meera, json={"meet_link": LINK}).status_code == 403
    linked = client.put(f"/api/meetings/{own['id']}/link", headers=aarav, json={"meet_link": LINK}).json()
    assert linked["meet_link"] == LINK and notes(client, meera)[0]["kind"] == "meeting_link"

    asked = client.post(f"/api/projects/{pid}/meetings", headers=meera, json={
        "topic": "Weekly update", "purpose": "update", "starts_at": iso(300)}).json()
    declined = client.post(f"/api/meetings/{asked['id']}/decline", headers=aarav).json()
    assert declined["status"] == "declined" and notes(client, meera)[0]["kind"] == "meeting_declined"
    assert client.post(f"/api/meetings/{asked['id']}/cancel", headers=meera).status_code == 409


def test_reminder_goes_to_every_member_once_fifteen_minutes_before(client, team):
    aarav, meera, pid = team["aarav"], team["meera"], team["pid"]
    soon = client.post(f"/api/projects/{pid}/meetings", headers=aarav, json={
        "topic": "Standup", "purpose": "update", "starts_at": iso(10), "meet_link": LINK}).json()
    later = client.post(f"/api/projects/{pid}/meetings", headers=aarav, json={
        "topic": "Retro", "purpose": "discussion", "starts_at": iso(120)}).json()
    request_only = client.post(f"/api/projects/{pid}/meetings", headers=meera, json={
        "topic": "Not accepted yet", "purpose": "update", "starts_at": iso(8)}).json()

    def reminders(headers):
        return [n for n in notes(client, headers) if n["kind"] == "meeting_reminder"]

    # Loading the inbox runs the reminder check: only the scheduled meeting that starts soon reminds.
    for person in (aarav, meera):
        got = reminders(person)
        assert len(got) == 1 and got[0]["title"].startswith("Reminder: Standup starts in")
        assert got[0]["meeting_id"] == soon["id"] and "Tap to open the Meet link" in got[0]["body"]
    assert later["id"] != soon["id"] and request_only["status"] == "requested"

    # Running the check again (the background loop, or another inbox load) sends nothing more.
    conn = connect()
    try:
        assert meetings_module.send_due_reminders(conn) == 0
        # 110 minutes later the second meeting is due, and only that one.
        future = datetime.now(timezone.utc) + timedelta(minutes=110)
        assert meetings_module.send_due_reminders(conn, future) == 1
        assert meetings_module.send_due_reminders(conn, future) == 0
    finally:
        conn.close()
    assert sorted(n["meeting_id"] for n in reminders(meera)) == sorted([soon["id"], later["id"]])
    assert len(reminders(aarav)) == 2


def test_meeting_and_task_notifications_are_pushed_once(client, team, tmp_path, monkeypatch):
    cred = tmp_path / "sa.json"
    cred.write_text(json.dumps({"project_id": "demo", "client_email": "x@demo", "private_key": "unused",
                                "token_uri": "https://example.invalid/token"}))
    monkeypatch.setattr(settings, "firebase_credentials", str(cred))
    sent: list[dict] = []
    monkeypatch.setattr(push, "send_to_token", lambda account, token, data: sent.append(data) or "sent")
    aarav, meera, pid = team["aarav"], team["meera"], team["pid"]
    client.post("/api/devices", headers=meera, json={"token": "fcm-token-" + "m" * 40})
    client.post("/api/notifications/read", headers=meera)          # older items are not re-sent
    sent.clear()

    client.post(f"/api/projects/{pid}/meetings", headers=aarav, json={
        "topic": "Kickoff", "purpose": "update", "starts_at": iso(200), "meet_link": LINK})
    assert [(d["type"], d["route"]) for d in sent] == [("meeting_scheduled", f"#/project/{pid}/meetings")]
    task = client.post(f"/api/projects/{pid}/tasks", headers=aarav,
                       json={"title": "Slides", "assignee_id": team["ids"]["meera"]}).json()
    assert sent[-1]["type"] == "task_assigned" and sent[-1]["route"] == f"#/project/{pid}/tasks"
    count = len(sent)
    assert push.deliver_untried() == 0 and len(sent) == count      # nothing is pushed twice
    assert task["id"] and notes(client, meera)[0]["channel"] == "push"
