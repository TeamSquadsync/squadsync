"""Leaving a team and removing a member: roster, permissions, notifications and what is kept."""
import threading

from conftest import finpulse, login


def notes(client, headers) -> list[dict]:
    return client.get("/api/notifications", headers=headers).json()["items"]


def join(client, headers, role_name: str, code: str = "FINPULSE-2026"):
    preview = client.get(f"/api/join/{code}", headers=headers).json()
    role = next(r for r in preview["open_roles"] if r["name"] == role_name)
    return client.post(f"/api/join/{code}", headers=headers, json={"role_id": role["id"], "confirm": True})


def team(client) -> dict:
    """FinPulse with Meera on it as Pitch lead. Aarav is the captain, Kabir an outsider."""
    aarav, meera, kabir = login(client, "aarav"), login(client, "meera"), login(client, "kabir")
    assert join(client, meera, "Pitch lead").status_code == 200
    project = finpulse(client, aarav)
    ids = {m["name"].split()[0].lower(): m["user_id"] for m in project["roster"]}
    return {"aarav": aarav, "meera": meera, "kabir": kabir, "pid": project["id"], "ids": ids}


def test_member_leaves_role_reopens_and_captain_is_told(client):
    t = team(client)
    pid = t["pid"]
    assert client.post(f"/api/projects/{pid}/leave", headers=t["meera"], json={}).status_code == 400   # no confirm

    out = client.post(f"/api/projects/{pid}/leave", headers=t["meera"], json={"confirm": True})
    assert out.status_code == 200, out.text
    mine = out.json()
    assert mine["is_member"] is False and mine["join_code"] is None            # the code is for members only
    assert "Pitch lead" in [r["name"] for r in mine["open_roles"]]
    assert "Meera Nair" not in [m["name"] for m in mine["roster"]]

    told = [n for n in notes(client, t["aarav"]) if n["kind"] == "member_left"]
    assert len(told) == 1 and told[0]["title"] == "Meera Nair left FinPulse"
    assert "Pitch lead role is open again" in told[0]["body"] and told[0]["route"] == f"#/project/{pid}"
    assert not [n for n in notes(client, t["meera"]) if n["kind"] in ("member_left", "member_removed")]

    # Leaving twice changes nothing more and tells nobody again.
    assert client.post(f"/api/projects/{pid}/leave", headers=t["meera"], json={"confirm": True}).status_code == 409
    assert len([n for n in notes(client, t["aarav"]) if n["kind"] == "member_left"]) == 1

    counts = client.get(f"/api/projects/{pid}/dashboard", headers=t["aarav"]).json()["counts"]
    assert counts["team_size"] == 1 and counts["open_roles"] == 2

    # They chose to go, so the join code is unchanged and they may come back.
    assert finpulse(client, t["aarav"])["join_code"] == "FINPULSE-2026"
    assert join(client, t["meera"], "Pitch lead").status_code == 200
    # ... and leaving a second time is a new event with its own notice.
    assert client.post(f"/api/projects/{pid}/leave", headers=t["meera"], json={"confirm": True}).status_code == 200
    assert len([n for n in notes(client, t["aarav"]) if n["kind"] == "member_left"]) == 2


def test_captain_removes_member_who_is_told_and_cannot_use_the_old_code(client):
    t = team(client)
    pid, meera_id = t["pid"], t["ids"]["meera"]
    url = f"/api/projects/{pid}/members/{meera_id}/remove"
    assert client.post(url, headers=t["aarav"], json={}).status_code == 400                         # no confirm
    assert client.post(url, headers=t["kabir"], json={"confirm": True}).status_code == 403          # outsider
    assert client.post(url, headers=t["meera"], json={"confirm": True}).status_code == 403          # not the captain

    out = client.post(url, headers=t["aarav"], json={"confirm": True})
    assert out.status_code == 200, out.text
    project = out.json()
    assert "Meera Nair" not in [m["name"] for m in project["roster"]]
    assert "Pitch lead" in [r["name"] for r in project["open_roles"]]
    assert project["join_code_changed"] is True and project["join_code"] != "FINPULSE-2026"

    told = [n for n in notes(client, t["meera"]) if n["kind"] == "member_removed"]
    assert len(told) == 1 and told[0]["title"] == "You were removed from FinPulse"
    assert "Aarav Mehta removed you from the Pitch lead role" in told[0]["body"]
    assert not [n for n in notes(client, t["aarav"]) if n["kind"] in ("member_left", "member_removed")]

    # A repeat (double tap) is refused, tells nobody again and leaves the new code alone.
    assert client.post(url, headers=t["aarav"], json={"confirm": True}).status_code == 409
    assert len([n for n in notes(client, t["meera"]) if n["kind"] == "member_removed"]) == 1
    assert finpulse(client, t["aarav"])["join_code"] == project["join_code"]

    # The removed person no longer sees team screens, and the code they knew is dead.
    assert client.get(f"/api/projects/{pid}/tasks", headers=t["meera"]).status_code == 403
    assert finpulse(client, t["meera"])["join_code"] is None
    assert client.get("/api/join/FINPULSE-2026", headers=t["meera"]).status_code == 404
    # The captain can still bring someone in with the new code.
    assert join(client, t["meera"], "Pitch lead", project["join_code"]).status_code == 200


def test_captain_cannot_leave_or_be_removed(client):
    t = team(client)
    pid = t["pid"]
    assert client.post(f"/api/projects/{pid}/leave", headers=t["aarav"], json={"confirm": True}).status_code == 409
    assert client.post(f"/api/projects/{pid}/members/{t['ids']['aarav']}/remove", headers=t["aarav"],
                       json={"confirm": True}).status_code == 409
    # Someone who never joined cannot leave, and cannot be removed.
    assert client.post(f"/api/projects/{pid}/leave", headers=t["kabir"], json={"confirm": True}).status_code == 409
    kabir_id = client.get("/api/me", headers=t["kabir"]).json()["id"]
    assert client.post(f"/api/projects/{pid}/members/{kabir_id}/remove", headers=t["aarav"],
                       json={"confirm": True}).status_code == 409
    assert client.post("/api/projects/999999/leave", headers=t["kabir"], json={"confirm": True}).status_code == 404
    assert len(finpulse(client, t["aarav"])["roster"]) == 2


def test_stars_are_kept_and_unfinished_tasks_stay_for_the_captain(client):
    t = team(client)
    pid, meera_id = t["pid"], t["ids"]["meera"]

    def task(title):
        return client.post(f"/api/projects/{pid}/tasks", headers=t["aarav"],
                           json={"title": title, "description": "", "assignee_id": meera_id}).json()["id"]

    approved, submitted, todo = task("Write the pitch"), task("Record the demo"), task("Design slides")
    client.post(f"/api/tasks/{approved}/submit", headers=t["meera"])
    client.post(f"/api/tasks/{approved}/approve", headers=t["aarav"], json={"stars": 5, "note": ""})
    client.post(f"/api/tasks/{submitted}/submit", headers=t["meera"])
    before = client.get(f"/api/users/{meera_id}/reputation", headers=t["aarav"]).json()["stars"]

    out = client.post(f"/api/projects/{pid}/members/{meera_id}/remove", headers=t["aarav"], json={"confirm": True})
    assert out.json()["unfinished_tasks"] == 2

    board = {x["id"]: x for x in client.get(f"/api/projects/{pid}/tasks", headers=t["aarav"]).json()["tasks"]}
    assert set(board) == {approved, submitted, todo}                      # nothing was deleted
    assert all(board[i]["assignee_left"] for i in board)
    assert client.get(f"/api/users/{meera_id}/reputation", headers=t["aarav"]).json()["stars"] == before

    # No longer on the team: cannot mark the open task done.
    assert client.post(f"/api/tasks/{todo}/submit", headers=t["meera"]).status_code == 403
    # Work finished before leaving can still be approved and earns its stars.
    done = client.post(f"/api/tasks/{submitted}/approve", headers=t["aarav"], json={"stars": 4, "note": ""})
    assert done.status_code == 200
    assert client.get(f"/api/users/{meera_id}/reputation", headers=t["aarav"]).json()["stars"] == before + 4
    # The task nobody will finish can be removed by the captain.
    assert client.delete(f"/api/tasks/{todo}", headers=t["aarav"]).status_code == 200


def test_leave_and_remove_at_the_same_moment_change_the_roster_once(client):
    t = team(client)
    pid, meera_id = t["pid"], t["ids"]["meera"]
    results = {}

    def go(name, url, headers):
        results[name] = client.post(url, headers=headers, json={"confirm": True}).status_code

    threads = [threading.Thread(target=go, args=("leave", f"/api/projects/{pid}/leave", t["meera"])),
               threading.Thread(target=go, args=("remove", f"/api/projects/{pid}/members/{meera_id}/remove", t["aarav"]))]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert sorted(results.values()) == [200, 409], results
    # Exactly one notice in total: to the captain if the member got there first, otherwise to the member.
    left = [n for n in notes(client, t["aarav"]) if n["kind"] == "member_left"]
    removed = [n for n in notes(client, t["meera"]) if n["kind"] == "member_removed"]
    assert len(left) + len(removed) == 1
    assert (results["leave"] == 200) == (len(left) == 1)
