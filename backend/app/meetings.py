"""Meeting requests.

Any team member can ask for a Google Meet session. The captain accepts (which schedules it and
notifies the team) or declines. A reminder goes to everyone 15 minutes before it starts.

The Meet link is pasted in by a person: creating one automatically would need each user to grant
Google Calendar access, which this prototype does not ask for.
"""
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from . import repo
from .db import now, tx
from .inbox import notify

PURPOSES = {"update": "Project update", "discussion": "Discussion", "task_review": "Task review"}
REMIND_BEFORE = timedelta(minutes=15)
_LINK = re.compile(r"^https://meet\.google\.com/[A-Za-z0-9/_-]{3,60}(\?[\w=&.%-]*)?$")
_IST = timezone(timedelta(hours=5, minutes=30))


def _parse(value: str) -> datetime:
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        raise HTTPException(422, "The meeting time is not a valid date and time")
    if when.tzinfo is None:
        raise HTTPException(422, "The meeting time must include a time zone")
    return when.astimezone(timezone.utc)


def _iso(when: datetime) -> str:
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def when_label(starts_at: str) -> str:
    local = _parse(starts_at).astimezone(_IST)
    return f"{local.strftime('%a %d %b')}, {local.strftime('%I:%M %p').lstrip('0')} IST"


def clean_link(link: str) -> str:
    link = (link or "").strip()
    if link and not _LINK.match(link):
        raise HTTPException(422, "That is not a Google Meet link. It should look like https://meet.google.com/abc-defg-hij")
    return link


_SELECT = ("SELECT m.*, u.name AS requester_name, p.name AS project_name, p.captain_id, t.title AS task_title "
           "FROM meetings m JOIN users u ON u.id = m.requested_by JOIN projects p ON p.id = m.project_id "
           "LEFT JOIN tasks t ON t.id = m.task_id ")


def _dict(row: sqlite3.Row, viewer_id: int) -> dict:
    starts = _parse(row["starts_at"])
    ends = starts + timedelta(minutes=row["duration_min"])
    current = datetime.now(timezone.utc)
    is_captain = viewer_id == row["captain_id"]
    mine = viewer_id == row["requested_by"]
    live = row["status"] in ("requested", "scheduled") and ends > current
    return {
        "id": row["id"], "project_id": row["project_id"], "project_name": row["project_name"],
        "topic": row["topic"], "purpose": row["purpose"], "purpose_label": PURPOSES[row["purpose"]],
        "task_id": row["task_id"], "task_title": row["task_title"],
        "starts_at": row["starts_at"], "ends_at": _iso(ends), "when_label": when_label(row["starts_at"]),
        "duration_min": row["duration_min"], "meet_link": row["meet_link"], "status": row["status"],
        "requested_by": row["requested_by"], "requester_name": row["requester_name"],
        "is_over": ends <= current,
        "starts_in_min": round((starts - current).total_seconds() / 60),
        "can_decide": is_captain and row["status"] == "requested" and live,
        "can_cancel": (is_captain or mine) and live,
        "can_set_link": (is_captain or mine) and live,
    }


def _load(conn: sqlite3.Connection, meeting_id: int) -> sqlite3.Row:
    row = conn.execute(_SELECT + "WHERE m.id = ?", (meeting_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Meeting not found")
    return row


def _team(conn: sqlite3.Connection, project_id: int) -> set[int]:
    project = repo.project_dict(conn, repo.get_project(conn, project_id))
    return repo.member_ids(project)


def list_for_project(conn: sqlite3.Connection, project: dict, viewer_id: int) -> list[dict]:
    rows = conn.execute(_SELECT + "WHERE m.project_id = ? ORDER BY m.starts_at DESC", (project["id"],)).fetchall()
    return [_dict(r, viewer_id) for r in rows]


def upcoming_for_user(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """Scheduled meetings that have not ended yet, on every team this user is on. Soonest first."""
    rows = conn.execute(
        _SELECT + "WHERE m.status = 'scheduled' AND m.project_id IN "
        "(SELECT project_id FROM project_roles WHERE filled_by = ? UNION SELECT id FROM projects WHERE captain_id = ?) "
        "ORDER BY m.starts_at", (user_id, user_id)).fetchall()
    return [d for d in (_dict(r, user_id) for r in rows) if not d["is_over"]]


def _announce(conn: sqlite3.Connection, row: sqlite3.Row, by_name: str, skip: int) -> None:
    link = " Link is in the app." if row["meet_link"] else " The Meet link will be added in the app."
    for member in _team(conn, row["project_id"]) - {skip}:
        notify(conn, member, "meeting_scheduled", f"Meeting scheduled: {row['topic']}",
               f"{row['project_name']} · {when_label(row['starts_at'])} · {row['duration_min']} min · "
               f"set up by {by_name}.{link}",
               project_id=row["project_id"], meeting_id=row["id"], route=f"#/project/{row['project_id']}/meetings")


def request(conn: sqlite3.Connection, user: sqlite3.Row, project: dict, topic: str, purpose: str,
            starts_at: str, duration_min: int, meet_link: str, task_id: int | None) -> dict:
    if user["id"] not in repo.member_ids(project):
        raise HTTPException(403, "Only people on this team can request a meeting")
    if purpose not in PURPOSES:
        raise HTTPException(422, "Choose what the meeting is for")
    starts = _parse(starts_at)
    current = datetime.now(timezone.utc)
    if starts < current - timedelta(minutes=1):
        raise HTTPException(422, "Pick a time in the future")
    if starts > current + timedelta(days=90):
        raise HTTPException(422, "Pick a time within the next 90 days")
    link = clean_link(meet_link)
    if task_id is not None and not conn.execute("SELECT 1 FROM tasks WHERE id = ? AND project_id = ?",
                                                (task_id, project["id"])).fetchone():
        raise HTTPException(422, "That task is not on this project")
    is_captain = project["captain_id"] == user["id"]
    with tx(conn):
        cur = conn.execute(
            "INSERT INTO meetings(project_id, requested_by, topic, purpose, task_id, starts_at, duration_min, "
            "meet_link, status, decided_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (project["id"], user["id"], topic.strip(), purpose, task_id, _iso(starts), duration_min, link,
             "scheduled" if is_captain else "requested", user["id"] if is_captain else None, now(), now()))
        row = _load(conn, cur.lastrowid)
        if is_captain:
            _announce(conn, row, user["name"], skip=user["id"])     # the captain's own request needs no approval
        else:
            notify(conn, project["captain_id"], "meeting_requested", f"{user['name']} asked for a meeting",
                   f"{PURPOSES[purpose]}: {topic.strip()} · {when_label(row['starts_at'])} on {project['name']}.",
                   project_id=project["id"], meeting_id=row["id"], route=f"#/project/{project['id']}/meetings")
    return _dict(_load(conn, cur.lastrowid), user["id"])


def decide(conn: sqlite3.Connection, user: sqlite3.Row, meeting_id: int, accept: bool, meet_link: str = "") -> dict:
    """The captain accepts (schedules) or declines a request. Deciding twice changes nothing."""
    link = clean_link(meet_link)
    with tx(conn):
        row = _load(conn, meeting_id)
        if row["captain_id"] != user["id"]:
            raise HTTPException(403, "Only the captain can accept or decline a meeting request")
        if row["status"] != "requested":
            return {**_dict(row, user["id"]), "already_decided": True}
        conn.execute("UPDATE meetings SET status = ?, decided_by = ?, meet_link = CASE WHEN ? != '' THEN ? ELSE meet_link END, "
                     "updated_at = ? WHERE id = ? AND status = 'requested'",
                     ("scheduled" if accept else "declined", user["id"], link, link, now(), meeting_id))
        row = _load(conn, meeting_id)
        if accept:
            _announce(conn, row, user["name"], skip=user["id"])
        else:
            notify(conn, row["requested_by"], "meeting_declined", f"Meeting request declined: {row['topic']}",
                   f"{user['name']} declined the request for {when_label(row['starts_at'])}. You can propose another time.",
                   project_id=row["project_id"], meeting_id=meeting_id, route=f"#/project/{row['project_id']}/meetings")
    return {**_dict(_load(conn, meeting_id), user["id"]), "already_decided": False}


def set_link(conn: sqlite3.Connection, user: sqlite3.Row, meeting_id: int, meet_link: str) -> dict:
    link = clean_link(meet_link)
    if not link:
        raise HTTPException(422, "Paste the Google Meet link")
    with tx(conn):
        row = _load(conn, meeting_id)
        if user["id"] not in (row["captain_id"], row["requested_by"]):
            raise HTTPException(403, "Only the captain or the person who asked can set the link")
        if row["status"] not in ("requested", "scheduled"):
            raise HTTPException(409, f"This meeting is {row['status']}")
        conn.execute("UPDATE meetings SET meet_link = ?, updated_at = ? WHERE id = ?", (link, now(), meeting_id))
        if row["status"] == "scheduled":
            for member in _team(conn, row["project_id"]) - {user["id"]}:
                notify(conn, member, "meeting_link", f"Meet link added: {row['topic']}",
                       f"{row['project_name']} · {when_label(row['starts_at'])}. Open the app to join.",
                       project_id=row["project_id"], meeting_id=meeting_id,
                       route=f"#/project/{row['project_id']}/meetings")
    return _dict(_load(conn, meeting_id), user["id"])


def cancel(conn: sqlite3.Connection, user: sqlite3.Row, meeting_id: int) -> dict:
    with tx(conn):
        row = _load(conn, meeting_id)
        if user["id"] not in (row["captain_id"], row["requested_by"]):
            raise HTTPException(403, "Only the captain or the person who asked can cancel")
        if row["status"] not in ("requested", "scheduled"):
            raise HTTPException(409, f"This meeting is already {row['status']}")
        conn.execute("UPDATE meetings SET status = 'cancelled', updated_at = ? WHERE id = ?", (now(), meeting_id))
        if row["status"] == "scheduled":
            for member in _team(conn, row["project_id"]) - {user["id"]}:
                notify(conn, member, "meeting_cancelled", f"Meeting cancelled: {row['topic']}",
                       f"{user['name']} cancelled the {when_label(row['starts_at'])} meeting on {row['project_name']}.",
                       project_id=row["project_id"], meeting_id=meeting_id,
                       route=f"#/project/{row['project_id']}/meetings")
    return _dict(_load(conn, meeting_id), user["id"])


def send_due_reminders(conn: sqlite3.Connection, at: datetime | None = None) -> int:
    """Remind every team member of scheduled meetings that start within 15 minutes. Each meeting is
    claimed with a conditional UPDATE first, so two callers can never both send its reminder."""
    at = at or datetime.now(timezone.utc)
    due = conn.execute(
        "SELECT id FROM meetings WHERE status = 'scheduled' AND reminded_at IS NULL AND starts_at <= ? AND starts_at > ?",
        (_iso(at + REMIND_BEFORE), _iso(at - timedelta(minutes=5)))).fetchall()
    sent = 0
    for item in due:
        with tx(conn):
            claimed = conn.execute("UPDATE meetings SET reminded_at = ? WHERE id = ? AND reminded_at IS NULL "
                                   "AND status = 'scheduled'", (_iso(at), item["id"])).rowcount
            if not claimed:
                continue
            row = _load(conn, item["id"])
            minutes = max(0, round((_parse(row["starts_at"]) - at).total_seconds() / 60))
            soon = "starting now" if minutes <= 1 else f"starts in {minutes} minutes"
            for member in _team(conn, row["project_id"]):
                notify(conn, member, "meeting_reminder", f"Reminder: {row['topic']} {soon}",
                       f"{row['project_name']} · {when_label(row['starts_at'])}."
                       + (" Tap to open the Meet link." if row["meet_link"] else " No Meet link has been added yet."),
                       project_id=row["project_id"], meeting_id=row["id"],
                       route=f"#/project/{row['project_id']}/meetings")
            sent += 1
    return sent
