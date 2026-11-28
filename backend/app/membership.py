"""Ending a team membership: a member leaves, or the captain removes a member.

Either way the role opens again and the other side is told in the same transaction, exactly as
joining tells the captain. Emptying the slot is a conditional UPDATE, so two requests for the same
exit (a double tap, or "leave" racing "remove") change the roster once.

What is kept: stars already earned (approved tasks are never deleted) and unfinished tasks, which
stay on the board marked "left the team" for the captain to approve or remove.
"""
import re
import secrets
import sqlite3

from fastapi import HTTPException

from . import repo
from .db import now, tx
from .inbox import notify


def new_join_code(conn: sqlite3.Connection, name: str) -> str:
    stem = re.sub(r"[^A-Z0-9]", "", name.upper())[:12] or "TEAM"
    while True:
        code = f"{stem}-{secrets.token_hex(2).upper()}"
        if not conn.execute("SELECT 1 FROM projects WHERE join_code = ?", (code,)).fetchone():
            return code


def _vacate(conn: sqlite3.Connection, project: sqlite3.Row, member_id: int) -> tuple[sqlite3.Row, int]:
    """Caller must hold a tx(). Empties the member's slot; returns (their role, unfinished task count)."""
    if member_id == project["captain_id"]:
        raise HTTPException(409, "The captain cannot leave or be removed: the team belongs to them")
    role = conn.execute("SELECT * FROM project_roles WHERE project_id = ? AND filled_by = ?",
                        (project["id"], member_id)).fetchone()
    freed = role is not None and conn.execute(
        "UPDATE project_roles SET filled_by = NULL, filled_at = NULL, filled_via = NULL "
        "WHERE id = ? AND filled_by = ?", (role["id"], member_id)).rowcount
    if not freed:
        raise HTTPException(409, "That person is not on this team (any more)")
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now(), project["id"]))
    unfinished = conn.execute("SELECT COUNT(*) AS n FROM tasks WHERE project_id = ? AND assignee_id = ? "
                              "AND status != 'approved'", (project["id"], member_id)).fetchone()["n"]
    return role, unfinished


def _tasks_note(unfinished: int) -> str:
    if not unfinished:
        return ""
    return (f" {unfinished} unfinished task{'s' if unfinished != 1 else ''} of theirs "
            f"{'are' if unfinished != 1 else 'is'} still on the board.")


def leave(conn: sqlite3.Connection, user: sqlite3.Row, project_id: int) -> dict:
    """A member leaves their team. The captain is told."""
    with tx(conn):
        project = repo.get_project(conn, project_id)
        if project is None:
            raise HTTPException(404, "Project not found")
        role, unfinished = _vacate(conn, project, user["id"])
        notify(conn, project["captain_id"], "member_left", f"{user['name']} left {project['name']}",
               f"The {role['name']} role is open again." + _tasks_note(unfinished),
               project_id=project["id"])
    return repo.project_dict(conn, repo.get_project(conn, project_id), user["id"])


def remove(conn: sqlite3.Connection, captain: sqlite3.Row, project_id: int, member_id: int) -> dict:
    """The captain revokes a membership. The member is told, and the join code changes: it is the
    team's key, and the removed person knows the old one."""
    with tx(conn):
        project = repo.get_project(conn, project_id)
        if project is None:
            raise HTTPException(404, "Project not found")
        if project["captain_id"] != captain["id"]:
            raise HTTPException(403, "Only the captain can remove someone from the team")
        role, unfinished = _vacate(conn, project, member_id)
        conn.execute("UPDATE projects SET join_code = ? WHERE id = ?",
                     (new_join_code(conn, project["name"]), project["id"]))
        notify(conn, member_id, "member_removed", f"You were removed from {project['name']}",
               f"{captain['name']} removed you from the {role['name']} role. Stars you earned are kept.",
               project_id=project["id"])
    result = repo.project_dict(conn, repo.get_project(conn, project_id), captain["id"])
    return {**result, "join_code_changed": True, "unfinished_tasks": unfinished}
