"""Join requests: a student asks the captain for an open role; the captain approves or rejects.

  pending -> approved   (the role is filled, the student is told)
          -> rejected   (the student is told, with the captain's note if there is one)
          -> withdrawn  (the student changed their mind, or joined the team another way)
          -> expired    (someone else took the role first; the student is told)

Who may ask is decided by matching.py, like everywhere else: the student must list every skill
the role requires. Availability does not block a request. It is shown to the captain as evidence
(full / partial / not free then), and the captain decides.
"""
import sqlite3

from fastapi import HTTPException

from . import repo
from .db import integrity_errors, now, tx
from .inbox import notify
from .invitations import _fill_role
from .matching import Role, evaluate

_SELECT = ("SELECT q.*, u.name AS user_name, r.name AS role_name, r.filled_by AS role_filled_by "
           "FROM join_requests q JOIN users u ON u.id = q.user_id JOIN project_roles r ON r.id = q.role_id ")


def _dict(row: sqlite3.Row) -> dict:
    return {"id": row["id"], "project_id": row["project_id"], "role_id": row["role_id"],
            "role_name": row["role_name"], "role_open": row["role_filled_by"] is None,
            "user_id": row["user_id"], "user_name": row["user_name"], "message": row["message"],
            "status": row["status"], "decision_note": row["decision_note"],
            "created_at": row["created_at"], "decided_at": row["decided_at"]}


def _evaluate(project: dict, role: dict, student) -> dict | None:
    w = project["window"]
    return evaluate(Role(role["id"], role["name"], role["required_skills"]), student,
                    w["day"], w["start"], w["end"])


def options(conn: sqlite3.Connection, user: sqlite3.Row, project: dict) -> dict:
    """What a visitor needs to ask for a place: each open role with whether they may request it,
    and their latest request to this team (so a decision stays visible on the project page)."""
    student = repo.student(conn, user["id"])
    roles = []
    for role in project["open_roles"]:
        cand = _evaluate(project, role, student)
        roles.append({**role, "eligible": cand is not None, "fit": cand["fit"] if cand else None,
                      "why": cand["why"] if cand else
                      f"Your profile does not list {', '.join(role['required_skills'])}."})
    latest = conn.execute(_SELECT + "WHERE q.project_id = ? AND q.user_id = ? ORDER BY q.id DESC LIMIT 1",
                          (project["id"], user["id"])).fetchone()
    return {"open_roles": roles, "is_member": project["is_member"], "latest": _dict(latest) if latest else None}


def create(conn: sqlite3.Connection, user: sqlite3.Row, project: dict, role_id: int, message: str) -> dict:
    if user["id"] in repo.member_ids(project):
        raise HTTPException(409, "You are already on this team")
    role = next((r for r in project["open_roles"] if r["id"] == role_id), None)
    if role is None:
        raise HTTPException(409, "That role is not open on this team")
    if _evaluate(project, role, repo.student(conn, user["id"])) is None:
        raise HTTPException(403, f"Your profile does not list the skills this role needs "
                                 f"({', '.join(role['required_skills'])})")
    try:
        with tx(conn):
            if conn.execute("SELECT 1 FROM join_requests WHERE project_id = ? AND user_id = ? AND status = 'pending'",
                            (project["id"], user["id"])).fetchone():
                raise HTTPException(409, "You already have a request waiting with this team")
            if conn.execute("SELECT 1 FROM invitations WHERE role_id = ? AND to_user = ? AND status = 'sent'",
                            (role_id, user["id"])).fetchone():
                raise HTTPException(409, "You already have an invitation for this role. Accept it under Invitations.")
            cur = conn.execute(
                "INSERT INTO join_requests(project_id, role_id, user_id, message, status, created_at, updated_at) "
                "VALUES (?,?,?,?,'pending',?,?)", (project["id"], role_id, user["id"], message.strip(), now(), now()))
            notify(conn, project["captain_id"], "join_request", f"{user['name']} asked to join {project['name']}",
                   f"Role: {role['name']}. Review their profile, skills and availability, then approve or reject.",
                   project_id=project["id"], route=f"#/project/{project['id']}/requests")
    except integrity_errors():
        raise HTTPException(409, "You already have a request waiting with this team")
    return _dict(conn.execute(_SELECT + "WHERE q.id = ?", (cur.lastrowid,)).fetchone())


def list_for_project(conn: sqlite3.Connection, project: dict) -> dict:
    """For the captain: waiting requests with everything needed to decide, then recent decisions."""
    rows = conn.execute(_SELECT + "WHERE q.project_id = ? ORDER BY q.id DESC LIMIT 60", (project["id"],)).fetchall()
    students = {s.id: s for s in repo.all_students(conn)}
    roles = {r["id"]: r for r in project["roles"]}
    pending, decided = [], []
    for row in rows:
        item = _dict(row)
        if row["status"] != "pending":
            decided.append(item)
            continue
        profile = conn.execute("SELECT * FROM users WHERE id = ?", (row["user_id"],)).fetchone()
        match = _evaluate(project, roles[row["role_id"]], students[row["user_id"]])
        pending.append({**item, "candidate": repo.user_public(conn, profile),
                        # None = the student edited their skills since asking and no longer qualifies.
                        "match": match and {k: match[k] for k in ("fit", "why", "evidence", "overlap_label",
                                                                 "overlap_pct", "matched_skills")}})
    return {"pending": pending, "decided": decided[:20]}


def _load(conn: sqlite3.Connection, request_id: int) -> tuple[sqlite3.Row, sqlite3.Row]:
    row = conn.execute(_SELECT + "WHERE q.id = ?", (request_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Join request not found")
    return row, repo.get_project(conn, row["project_id"])


def approve(conn: sqlite3.Connection, captain: sqlite3.Row, request_id: int) -> dict:
    """The captain lets the student in. Safe to call twice: the role is filled once."""
    with tx(conn):
        row, project = _load(conn, request_id)
        if project["captain_id"] != captain["id"]:
            raise HTTPException(403, "Only the project captain can decide join requests")
        if row["status"] == "approved":
            return {**_dict(row), "already_approved": True}
        if row["status"] != "pending":
            raise HTTPException(409, f"This request is already {row['status']}")
        if evaluate(Role(row["role_id"], row["role_name"],
                         next(r["required_skills"] for r in repo.project_roles(conn, project["id"])
                              if r["id"] == row["role_id"])),
                    repo.student(conn, row["user_id"]), project["work_day"], project["work_start"],
                    project["work_end"]) is None:
            raise HTTPException(409, f"{row['user_name']} no longer lists the skills this role needs")
        conn.execute("UPDATE join_requests SET status = 'approved', decided_at = ?, updated_at = ? "
                     "WHERE id = ? AND status = 'pending'", (now(), now(), request_id))
        # Raises 409 (and undoes the line above) if the role was taken or they are already a member.
        _fill_role(conn, project["id"], row["role_id"], row["user_id"], "request")
        # An invitation they had for this team is settled by this too.
        conn.execute("UPDATE invitations SET status = 'cancelled', updated_at = ? "
                     "WHERE project_id = ? AND to_user = ? AND status IN ('draft','sent')",
                     (now(), project["id"], row["user_id"]))
        notify(conn, row["user_id"], "join_request_approved", f"You are on {project['name']}",
               f"{captain['name']} approved your request. You joined as {row['role_name']}.",
               project_id=project["id"])
    return {**_dict(_load(conn, request_id)[0]), "already_approved": False}


def reject(conn: sqlite3.Connection, captain: sqlite3.Row, request_id: int, note: str) -> dict:
    with tx(conn):
        row, project = _load(conn, request_id)
        if project["captain_id"] != captain["id"]:
            raise HTTPException(403, "Only the project captain can decide join requests")
        changed = conn.execute(
            "UPDATE join_requests SET status = 'rejected', decision_note = ?, decided_at = ?, updated_at = ? "
            "WHERE id = ? AND status = 'pending'", (note.strip(), now(), now(), request_id)).rowcount
        if not changed:
            raise HTTPException(409, f"This request is already {row['status']}")
        notify(conn, row["user_id"], "join_request_rejected",
               f"Your request to join {project['name']} was not accepted",
               f"Role: {row['role_name']}." + (f" Note from {captain['name']}: {note.strip()}" if note.strip() else ""),
               project_id=project["id"])
    return _dict(_load(conn, request_id)[0])


def withdraw(conn: sqlite3.Connection, user: sqlite3.Row, request_id: int) -> dict:
    """The student takes their request back. Nobody is notified."""
    with tx(conn):
        row, _ = _load(conn, request_id)
        if row["user_id"] != user["id"]:
            raise HTTPException(404, "Join request not found")
        changed = conn.execute("UPDATE join_requests SET status = 'withdrawn', decided_at = ?, updated_at = ? "
                               "WHERE id = ? AND status = 'pending'", (now(), now(), request_id)).rowcount
        if not changed:
            raise HTTPException(409, f"This request is already {row['status']}")
    return _dict(_load(conn, request_id)[0])
