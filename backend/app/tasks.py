"""Tasks and star-based reputation.

A captain assigns a task to a team member. The member marks it done; the captain approves it and
awards 1-5 stars. Reputation is not stored anywhere: it is always counted from approved tasks, so
it cannot drift from the history shown beside it.
"""
import sqlite3

from fastapi import HTTPException

from . import repo
from .db import now, tx
from .inbox import notify


def _task_dict(row: sqlite3.Row, viewer_id: int, captain_id: int, assignee_left: bool = False) -> dict:
    is_captain = viewer_id == captain_id
    is_assignee = viewer_id == row["assignee_id"]
    return {
        "id": row["id"], "project_id": row["project_id"], "title": row["title"], "description": row["description"],
        "assignee_id": row["assignee_id"], "assignee_name": row["assignee_name"],
        "status": row["status"], "stars": row["stars"], "review_note": row["review_note"],
        "created_at": row["created_at"], "submitted_at": row["submitted_at"], "approved_at": row["approved_at"],
        # What this viewer may do. The server checks again on every action.
        "can_submit": is_assignee and row["status"] == "open",
        "can_review": is_captain and row["status"] == "submitted",
        # Nobody awards stars to themselves: a captain's own task is approved without stars.
        "earns_stars": row["assignee_id"] != captain_id,
        "can_delete": is_captain and row["status"] != "approved",
        # The assignee has left or was removed. The captain can still approve finished work.
        "assignee_left": assignee_left,
    }


_SELECT = ("SELECT t.*, u.name AS assignee_name FROM tasks t JOIN users u ON u.id = t.assignee_id ")


def list_tasks(conn: sqlite3.Connection, project: dict, viewer_id: int) -> list[dict]:
    rows = conn.execute(_SELECT + "WHERE t.project_id = ? ORDER BY "
                        "CASE t.status WHEN 'submitted' THEN 0 WHEN 'open' THEN 1 ELSE 2 END, t.id DESC",
                        (project["id"],)).fetchall()
    on_team = repo.member_ids(project)
    return [_task_dict(r, viewer_id, project["captain_id"], r["assignee_id"] not in on_team) for r in rows]


def _load(conn: sqlite3.Connection, task_id: int) -> tuple[sqlite3.Row, sqlite3.Row]:
    task = conn.execute(_SELECT + "WHERE t.id = ?", (task_id,)).fetchone()
    if task is None:
        raise HTTPException(404, "Task not found")
    return task, repo.get_project(conn, task["project_id"])


def create(conn: sqlite3.Connection, user: sqlite3.Row, project: dict, title: str, description: str,
           assignee_id: int) -> dict:
    if project["captain_id"] != user["id"]:
        raise HTTPException(403, "Only the captain can assign tasks")
    if assignee_id not in repo.member_ids(project):
        raise HTTPException(422, "Tasks can only be assigned to people on this team")
    with tx(conn):
        cur = conn.execute(
            "INSERT INTO tasks(project_id, title, description, assignee_id, created_by, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?)", (project["id"], title.strip(), description.strip(), assignee_id,
                                       user["id"], now(), now()))
        if assignee_id != user["id"]:
            notify(conn, assignee_id, "task_assigned", f"New task on {project['name']}", title.strip(),
                   project_id=project["id"], route=f"#/project/{project['id']}/tasks")
    task, _ = _load(conn, cur.lastrowid)
    return _task_dict(task, user["id"], project["captain_id"])


def submit(conn: sqlite3.Connection, user: sqlite3.Row, task_id: int) -> dict:
    """The assignee says the work is done. No stars yet: the captain has to approve."""
    with tx(conn):
        task, project = _load(conn, task_id)
        if task["assignee_id"] != user["id"]:
            raise HTTPException(403, "Only the person the task is assigned to can mark it done")
        if user["id"] != project["captain_id"] and not conn.execute(
                "SELECT 1 FROM project_roles WHERE project_id = ? AND filled_by = ?",
                (project["id"], user["id"])).fetchone():
            raise HTTPException(403, "You are no longer on this team")
        done = conn.execute("UPDATE tasks SET status = 'submitted', submitted_at = ?, updated_at = ? "
                            "WHERE id = ? AND status = 'open'", (now(), now(), task_id)).rowcount
        if not done:
            raise HTTPException(409, f"This task is already {task['status']}")
        if project["captain_id"] != user["id"]:
            notify(conn, project["captain_id"], "task_submitted", f"{user['name']} finished a task",
                   f"{task['title']} is waiting for your review on {project['name']}.",
                   project_id=project["id"], route=f"#/project/{project['id']}/tasks")
    task, project = _load(conn, task_id)
    return _task_dict(task, user["id"], project["captain_id"])


def approve(conn: sqlite3.Connection, user: sqlite3.Row, task_id: int, stars: int | None, note: str) -> dict:
    """The captain approves finished work and awards stars. Safe to call twice: stars are given once."""
    with tx(conn):
        task, project = _load(conn, task_id)
        if project["captain_id"] != user["id"]:
            raise HTTPException(403, "Only the captain can approve tasks and award stars")
        if task["status"] == "approved":
            return {**_task_dict(task, user["id"], project["captain_id"]), "already_approved": True}
        if task["status"] != "submitted":
            raise HTTPException(409, "The task has not been marked done yet")
        own_task = task["assignee_id"] == user["id"]
        if own_task:
            stars = None                      # no self-awarded reputation
        elif stars is None or not 1 <= stars <= 5:
            raise HTTPException(422, "Choose between 1 and 5 stars")
        conn.execute("UPDATE tasks SET status = 'approved', stars = ?, review_note = ?, approved_by = ?, "
                     "approved_at = ?, updated_at = ? WHERE id = ? AND status = 'submitted'",
                     (stars, note.strip(), user["id"], now(), now(), task_id))
        if not own_task:
            notify(conn, task["assignee_id"], "task_approved",
                   f"You earned {stars} star{'s' if stars != 1 else ''}",
                   f"{user['name']} approved \"{task['title']}\" on {project['name']}."
                   + (f" Note: {note.strip()}" if note.strip() else ""),
                   project_id=project["id"], route=f"#/project/{project['id']}/tasks")
    task, project = _load(conn, task_id)
    return {**_task_dict(task, user["id"], project["captain_id"]), "already_approved": False}


def send_back(conn: sqlite3.Connection, user: sqlite3.Row, task_id: int, note: str) -> dict:
    """The captain asks for more work. The task reopens and earns nothing."""
    with tx(conn):
        task, project = _load(conn, task_id)
        if project["captain_id"] != user["id"]:
            raise HTTPException(403, "Only the captain can review tasks")
        changed = conn.execute("UPDATE tasks SET status = 'open', review_note = ?, submitted_at = NULL, updated_at = ? "
                               "WHERE id = ? AND status = 'submitted'", (note.strip(), now(), task_id)).rowcount
        if not changed:
            raise HTTPException(409, "Only a task waiting for review can be sent back")
        notify(conn, task["assignee_id"], "task_returned", "A task needs more work",
               f"{user['name']} sent back \"{task['title']}\"." + (f" Note: {note.strip()}" if note.strip() else ""),
               project_id=project["id"], route=f"#/project/{project['id']}/tasks")
    task, project = _load(conn, task_id)
    return _task_dict(task, user["id"], project["captain_id"])


def delete(conn: sqlite3.Connection, user: sqlite3.Row, task_id: int) -> None:
    task, project = _load(conn, task_id)
    if project["captain_id"] != user["id"]:
        raise HTTPException(403, "Only the captain can remove tasks")
    removed = conn.execute("DELETE FROM tasks WHERE id = ? AND status != 'approved'", (task_id,)).rowcount
    if not removed:
        raise HTTPException(409, "Approved tasks are part of someone's history and cannot be removed")


# ---------- reputation ---------------------------------------------------------

def summaries(conn: sqlite3.Connection) -> dict[int, dict]:
    """{user id: {stars, tasks, average}} for everyone who has earned stars."""
    rows = conn.execute("SELECT assignee_id, COUNT(*) AS tasks, SUM(stars) AS stars FROM tasks "
                        "WHERE status = 'approved' AND stars IS NOT NULL GROUP BY assignee_id")
    return {r["assignee_id"]: {"stars": r["stars"], "tasks": r["tasks"],
                               "average": round(r["stars"] / r["tasks"], 1)} for r in rows}


EMPTY = {"stars": 0, "tasks": 0, "average": None}


def reputation(conn: sqlite3.Connection, user_id: int) -> dict:
    """Totals plus the contribution history behind them."""
    rows = conn.execute(
        "SELECT t.title, t.stars, t.review_note, t.approved_at, p.name AS project_name, a.name AS approved_by "
        "FROM tasks t JOIN projects p ON p.id = t.project_id LEFT JOIN users a ON a.id = t.approved_by "
        "WHERE t.assignee_id = ? AND t.status = 'approved' AND t.stars IS NOT NULL "
        "ORDER BY t.approved_at DESC, t.id DESC", (user_id,)).fetchall()
    open_count = conn.execute("SELECT COUNT(*) AS n FROM tasks WHERE assignee_id = ? AND status != 'approved'",
                              (user_id,)).fetchone()["n"]
    history = [{"title": r["title"], "stars": r["stars"], "note": r["review_note"], "approved_at": r["approved_at"],
                "project_name": r["project_name"], "approved_by": r["approved_by"] or "a former captain"} for r in rows]
    total = sum(h["stars"] for h in history)
    return {"stars": total, "tasks": len(history),
            "average": round(total / len(history), 1) if history else None,
            "in_progress": open_count, "history": history}
