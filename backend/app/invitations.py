"""Invitation life cycle: draft -> (captain approves) sent -> accepted / declined.

Drafting never notifies anyone. Sending happens only in approve(). Filling a role is a
conditional UPDATE inside BEGIN IMMEDIATE, so a role can be taken exactly once.
"""
import json
import sqlite3

from fastapi import HTTPException

from . import repo
from .db import now, tx
from .inbox import notify as _notify
from .matching import Role, evaluate, fmt_window


def default_message(captain_name: str, project: dict, role_name: str, cand: dict, window_label: str,
                    note: str = "") -> str:
    first = cand["name"].split()[0]
    facts = "; ".join(e for e in cand["evidence"] if not e.startswith(("Available", "Reputation")))
    text = (f"Hi {first}, I'm {captain_name}, captain of {project['name']}"
            + (f" ({project['goal']})" if project["goal"] else "") + ". "
            f"We need a {role_name} for our working session on {window_label} IST. "
            f"You stood out because your profile shows: {facts}, and you are free for the whole session. ")
    if note:
        text += note.strip() + " "
    return text + "Would you like to join us?"


def draft_invitations(conn: sqlite3.Connection, captain: sqlite3.Row, project: dict,
                      selections: list[dict], day: int, start: int, end: int) -> dict:
    """Tool 2. Creates editable drafts for eligible candidates. Sends nothing."""
    if project["captain_id"] != captain["id"]:
        raise HTTPException(403, "Only the captain can draft invitations for this project")
    open_roles = {r["id"]: r for r in project["open_roles"]}
    members = repo.member_ids(project)
    window_label = fmt_window(day, start, end)
    drafts, skipped = [], []

    for sel in selections:
        role = open_roles.get(sel.get("role_id"))
        student = repo.student(conn, sel.get("user_id") or 0)
        if role is None:
            skipped.append({**sel, "reason": "That role is not an open role on this project. "
                                             "Add it to the project first."})
            continue
        if student is None or student.id in members:
            skipped.append({**sel, "reason": "That student does not exist or is already on the team."})
            continue
        cand = evaluate(Role(role["id"], role["name"], role["required_skills"]), student, day, start, end)
        if cand is None or cand["fit"] != "full":
            why = "lacks a required skill" if cand is None else f"is not available for all of {window_label}"
            skipped.append({**sel, "reason": f"{student.name} {why}, so no invitation was drafted."})
            continue

        message = default_message(captain["name"], project, role["name"], cand, window_label,
                                  str(sel.get("note") or "")[:300])
        evidence = json.dumps({"why": cand["why"], "evidence": cand["evidence"],
                               "overlap_label": cand["overlap_label"]})
        with tx(conn):
            live = conn.execute("SELECT * FROM invitations WHERE role_id = ? AND to_user = ? "
                                "AND status IN ('draft','sent')", (role["id"], student.id)).fetchone()
            if live is None:
                cur = conn.execute(
                    "INSERT INTO invitations(project_id, role_id, from_user, to_user, message, status, evidence, "
                    "work_day, work_start, work_end, created_at, updated_at) VALUES (?,?,?,?,?,'draft',?,?,?,?,?,?)",
                    (project["id"], role["id"], captain["id"], student.id, message, evidence,
                     day, start, end, now(), now()))
                inv_id = cur.lastrowid
            elif live["status"] == "draft":
                conn.execute("UPDATE invitations SET message = ?, evidence = ?, work_day = ?, work_start = ?, "
                             "work_end = ?, updated_at = ? WHERE id = ?",
                             (message, evidence, day, start, end, now(), live["id"]))
                inv_id = live["id"]
            else:
                skipped.append({**sel, "reason": f"{student.name} already has a sent invitation for this role."})
                continue
        drafts.append(repo.invitation_dict(
            conn, conn.execute("SELECT * FROM invitations WHERE id = ?", (inv_id,)).fetchone()))
    return {"drafts": drafts, "skipped": skipped, "sent": 0,
            "note": "Drafts only. Nothing has been sent; the captain must approve each one."}


def get_visible(conn: sqlite3.Connection, user: sqlite3.Row, inv_id: int) -> sqlite3.Row:
    """Sender sees everything; the recipient never sees a draft."""
    inv = conn.execute("SELECT * FROM invitations WHERE id = ?", (inv_id,)).fetchone()
    if inv is None or not (inv["from_user"] == user["id"]
                           or (inv["to_user"] == user["id"] and inv["status"] not in ("draft", "cancelled"))):
        raise HTTPException(404, "Invitation not found")
    return inv


def approve(conn: sqlite3.Connection, user: sqlite3.Row, inv_id: int, idempotency_key: str | None) -> dict:
    """The only code path that sends. Safe to call twice."""
    with tx(conn):
        inv = conn.execute("SELECT * FROM invitations WHERE id = ?", (inv_id,)).fetchone()
        if inv is None:
            raise HTTPException(404, "Invitation not found")
        project = repo.get_project(conn, inv["project_id"])
        if inv["from_user"] != user["id"] or project["captain_id"] != user["id"]:
            raise HTTPException(403, "Only the project captain can approve and send this invitation")
        if inv["status"] == "sent":
            return {"already_sent": True, "newly_sent": False,
                    "invitation": repo.invitation_dict(conn, inv)}
        if inv["status"] != "draft":
            raise HTTPException(409, f"This invitation is {inv['status']} and can no longer be sent")
        role = conn.execute("SELECT * FROM project_roles WHERE id = ?", (inv["role_id"],)).fetchone()
        if role["filled_by"] is not None:
            raise HTTPException(409, "That role has already been filled")

        changed = conn.execute(
            "UPDATE invitations SET status = 'sent', sent_at = ?, updated_at = ?, idempotency_key = ? "
            "WHERE id = ? AND status = 'draft'", (now(), now(), idempotency_key, inv_id)).rowcount
        if changed == 1:
            # The captain approved this session time on the review screen; make it the project's.
            conn.execute("UPDATE projects SET work_day = ?, work_start = ?, work_end = ?, updated_at = ? "
                         "WHERE id = ?", (inv["work_day"], inv["work_start"], inv["work_end"], now(), project["id"]))
            _notify(conn, inv["to_user"], "invitation",
                    f"{user['name']} invited you to {project['name']}",
                    f"Role: {role['name']} · {fmt_window(inv['work_day'], inv['work_start'], inv['work_end'])} IST",
                    invitation_id=inv_id, project_id=project["id"])
        inv = conn.execute("SELECT * FROM invitations WHERE id = ?", (inv_id,)).fetchone()
        return {"already_sent": changed == 0, "newly_sent": changed == 1,
                "invitation": repo.invitation_dict(conn, inv)}


def _fill_role(conn: sqlite3.Connection, project_id: int, role_id: int, user_id: int, via: str) -> None:
    """Caller must hold a tx(). Raises 409 if the student is already a member or the role is gone."""
    if conn.execute("SELECT 1 FROM project_roles WHERE project_id = ? AND filled_by = ?",
                    (project_id, user_id)).fetchone():
        raise HTTPException(409, "You are already on this team")
    taken = conn.execute(
        "UPDATE project_roles SET filled_by = ?, filled_at = ?, filled_via = ? "
        "WHERE id = ? AND project_id = ? AND filled_by IS NULL",
        (user_id, now(), via, role_id, project_id)).rowcount
    if taken != 1:
        raise HTTPException(409, "That role was just filled by someone else")
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now(), project_id))
    # Other live invitations for this role can no longer be accepted.
    conn.execute("UPDATE invitations SET status = 'expired', updated_at = ? "
                 "WHERE role_id = ? AND status IN ('draft','sent') AND to_user != ?", (now(), role_id, user_id))
    _close_join_requests(conn, project_id, role_id, user_id)


def _close_join_requests(conn: sqlite3.Connection, project_id: int, role_id: int, user_id: int) -> None:
    """Caller must hold a tx(). Join requests that this fill has settled: other students waiting for
    the same role are told it is gone; the new member's own waiting requests here no longer apply."""
    waiting = conn.execute(
        "SELECT q.id, q.user_id, r.name AS role_name, p.name AS project_name FROM join_requests q "
        "JOIN project_roles r ON r.id = q.role_id JOIN projects p ON p.id = q.project_id "
        "WHERE q.role_id = ? AND q.status = 'pending' AND q.user_id != ?", (role_id, user_id)).fetchall()
    for q in waiting:
        conn.execute("UPDATE join_requests SET status = 'expired', decided_at = ?, updated_at = ? "
                     "WHERE id = ? AND status = 'pending'", (now(), now(), q["id"]))
        _notify(conn, q["user_id"], "join_request_closed",
                f"The {q['role_name']} role on {q['project_name']} was filled",
                "Your join request is closed. Other open roles are listed on the project page.",
                project_id=project_id)
    conn.execute("UPDATE join_requests SET status = 'withdrawn', decided_at = ?, updated_at = ? "
                 "WHERE project_id = ? AND user_id = ? AND status = 'pending'", (now(), now(), project_id, user_id))


def accept(conn: sqlite3.Connection, user: sqlite3.Row, inv_id: int) -> dict:
    expired = False
    with tx(conn):
        inv = conn.execute("SELECT * FROM invitations WHERE id = ?", (inv_id,)).fetchone()
        if inv is None or inv["to_user"] != user["id"] or inv["status"] in ("draft", "cancelled"):
            raise HTTPException(404, "Invitation not found")
        if inv["status"] == "accepted":
            return {"already_accepted": True, "invitation": repo.invitation_dict(conn, inv)}
        if inv["status"] != "sent":
            raise HTTPException(409, f"This invitation is {inv['status']}")
        try:
            _fill_role(conn, inv["project_id"], inv["role_id"], user["id"], "invitation")
        except HTTPException as exc:
            # Role already gone: record that, then report the conflict (after commit).
            conn.execute("UPDATE invitations SET status = 'expired', updated_at = ? WHERE id = ?", (now(), inv_id))
            expired = exc.detail
        else:
            conn.execute("UPDATE invitations SET status = 'accepted', responded_at = ?, updated_at = ? "
                         "WHERE id = ?", (now(), now(), inv_id))
            # Their invitations to other roles on the same team no longer apply.
            conn.execute("UPDATE invitations SET status = 'cancelled', updated_at = ? "
                         "WHERE project_id = ? AND to_user = ? AND status IN ('draft','sent')",
                         (now(), inv["project_id"], user["id"]))
            project = repo.get_project(conn, inv["project_id"])
            role = conn.execute("SELECT name FROM project_roles WHERE id = ?", (inv["role_id"],)).fetchone()
            _notify(conn, inv["from_user"], "invitation_accepted",
                    f"{user['name']} accepted your invitation",
                    f"{user['name']} joined {project['name']} as {role['name']}.",
                    invitation_id=inv_id, project_id=project["id"])
    if expired:
        raise HTTPException(409, expired)
    inv = conn.execute("SELECT * FROM invitations WHERE id = ?", (inv_id,)).fetchone()
    return {"already_accepted": False, "invitation": repo.invitation_dict(conn, inv)}


def decline(conn: sqlite3.Connection, user: sqlite3.Row, inv_id: int) -> dict:
    with tx(conn):
        inv = conn.execute("SELECT * FROM invitations WHERE id = ?", (inv_id,)).fetchone()
        if inv is None or inv["to_user"] != user["id"] or inv["status"] in ("draft", "cancelled"):
            raise HTTPException(404, "Invitation not found")
        if inv["status"] != "sent":
            raise HTTPException(409, f"This invitation is {inv['status']}")
        conn.execute("UPDATE invitations SET status = 'declined', responded_at = ?, updated_at = ? WHERE id = ?",
                     (now(), now(), inv_id))
        project = repo.get_project(conn, inv["project_id"])
        _notify(conn, inv["from_user"], "invitation_declined", f"{user['name']} declined your invitation",
                f"The role on {project['name']} is still open.", invitation_id=inv_id, project_id=project["id"])
    inv = conn.execute("SELECT * FROM invitations WHERE id = ?", (inv_id,)).fetchone()
    return {"invitation": repo.invitation_dict(conn, inv)}


def join_by_code(conn: sqlite3.Connection, user: sqlite3.Row, code: str, role_id: int) -> dict:
    """Join code / QR path. Capacity and eligibility are rechecked here, on the server."""
    row = conn.execute("SELECT * FROM projects WHERE join_code = ?", (code.strip(),)).fetchone()
    if row is None:
        raise HTTPException(404, "That join code is not valid")
    project = repo.project_dict(conn, row, user["id"])
    role = next((r for r in project["roles"] if r["id"] == role_id), None)
    if role is None:
        raise HTTPException(404, "That role does not belong to this team")
    student = repo.student(conn, user["id"])
    w = project["window"]
    if evaluate(Role(role["id"], role["name"], role["required_skills"]), student,
                w["day"], w["start"], w["end"]) is None:
        raise HTTPException(403, f"Your profile does not list the skills this role needs "
                                 f"({', '.join(role['required_skills'])})")
    with tx(conn):
        _fill_role(conn, project["id"], role_id, user["id"], "join_code")
        conn.execute("UPDATE invitations SET status = 'accepted', responded_at = ?, updated_at = ? "
                     "WHERE role_id = ? AND to_user = ? AND status = 'sent'", (now(), now(), role_id, user["id"]))
        conn.execute("UPDATE invitations SET status = 'cancelled', updated_at = ? "
                     "WHERE project_id = ? AND to_user = ? AND status IN ('draft','sent')",
                     (now(), project["id"], user["id"]))
        _notify(conn, project["captain_id"], "member_joined", f"{user['name']} joined {project['name']}",
                f"{user['name']} took the {role['name']} role with the team join code.",
                project_id=project["id"])
    return repo.project_dict(conn, repo.get_project(conn, project["id"]), user["id"])
