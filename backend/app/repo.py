"""Read helpers that turn database rows into the dicts the API returns."""
import json
import sqlite3

from .matching import Role, Student, fmt_window


def availability_of(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    rows = conn.execute("SELECT day, start_min, end_min FROM availability WHERE user_id = ? "
                        "ORDER BY day, start_min", (user_id,)).fetchall()
    return [{"day": r["day"], "start": r["start_min"], "end": r["end_min"],
             "label": fmt_window(r["day"], r["start_min"], r["end_min"])} for r in rows]


def user_public(conn: sqlite3.Connection, row: sqlite3.Row, with_email: bool = False) -> dict:
    data = {
        "id": row["id"],
        "name": row["name"],
        "skills": json.loads(row["skills"]),
        "preferred_roles": json.loads(row["preferred_roles"]),
        "experience": row["experience"],
        "availability": availability_of(conn, row["id"]),
        "reputation": _reputation_summary(conn, row["id"]),
    }
    if with_email:
        data["email"] = row["email"]
    return data


def _reputation_summary(conn: sqlite3.Connection, user_id: int) -> dict:
    r = conn.execute("SELECT COALESCE(SUM(stars), 0) AS stars, COUNT(*) AS tasks FROM tasks "
                     "WHERE assignee_id = ? AND status = 'approved' AND stars IS NOT NULL", (user_id,)).fetchone()
    return {"stars": r["stars"], "tasks": r["tasks"],
            "average": round(r["stars"] / r["tasks"], 1) if r["tasks"] else None}


def all_students(conn: sqlite3.Connection) -> list[Student]:
    slots: dict[int, list[tuple[int, int, int]]] = {}
    for r in conn.execute("SELECT user_id, day, start_min, end_min FROM availability"):
        slots.setdefault(r["user_id"], []).append((r["day"], r["start_min"], r["end_min"]))
    earned = {r["assignee_id"]: (r["stars"], r["tasks"]) for r in conn.execute(
        "SELECT assignee_id, SUM(stars) AS stars, COUNT(*) AS tasks FROM tasks "
        "WHERE status = 'approved' AND stars IS NOT NULL GROUP BY assignee_id")}
    return [Student(id=u["id"], name=u["name"], skills=json.loads(u["skills"]),
                    preferred_roles=json.loads(u["preferred_roles"]), experience=u["experience"],
                    availability=slots.get(u["id"], []),
                    stars=earned.get(u["id"], (0, 0))[0], tasks_done=earned.get(u["id"], (0, 0))[1])
            for u in conn.execute("SELECT * FROM users ORDER BY id")]


def student(conn: sqlite3.Connection, user_id: int) -> Student | None:
    return next((s for s in all_students(conn) if s.id == user_id), None)


def project_roles(conn: sqlite3.Connection, project_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT r.*, u.name AS member_name FROM project_roles r LEFT JOIN users u ON u.id = r.filled_by "
        "WHERE r.project_id = ? ORDER BY r.position, r.id", (project_id,)).fetchall()
    return [{"id": r["id"], "name": r["name"], "required_skills": json.loads(r["required_skills"]),
             "filled_by": r["filled_by"], "member_name": r["member_name"],
             "filled_at": r["filled_at"], "filled_via": r["filled_via"]} for r in rows]


_NO_STARS = {"stars": 0, "tasks": 0, "average": None}


def project_dicts(conn: sqlite3.Connection, rows: list, viewer_id: int | None = None) -> list[dict]:
    """Several projects at once, using three queries in total however many projects there are.
    (One query per project and per member is fine on a local file, but slow over a network.)"""
    if not rows:
        return []
    marks = ",".join("?" * len(rows))
    roles_by_project: dict[int, list[dict]] = {row["id"]: [] for row in rows}
    for r in conn.execute(
            "SELECT r.*, u.name AS member_name FROM project_roles r LEFT JOIN users u ON u.id = r.filled_by "
            f"WHERE r.project_id IN ({marks}) ORDER BY r.position, r.id", [row["id"] for row in rows]):
        roles_by_project[r["project_id"]].append(
            {"id": r["id"], "name": r["name"], "required_skills": json.loads(r["required_skills"]),
             "filled_by": r["filled_by"], "member_name": r["member_name"],
             "filled_at": r["filled_at"], "filled_via": r["filled_via"]})
    captains = sorted({row["captain_id"] for row in rows})
    names = {u["id"]: u["name"] for u in conn.execute(
        f"SELECT id, name FROM users WHERE id IN ({','.join('?' * len(captains))})", captains)}
    stars = {r["assignee_id"]: {"stars": r["stars"], "tasks": r["tasks"], "average": round(r["stars"] / r["tasks"], 1)}
             for r in conn.execute("SELECT assignee_id, SUM(stars) AS stars, COUNT(*) AS tasks FROM tasks "
                                   "WHERE status = 'approved' AND stars IS NOT NULL GROUP BY assignee_id")}
    waiting: dict[int, list] = {}
    for q in conn.execute(f"SELECT id, project_id, role_id, user_id FROM join_requests "
                          f"WHERE status = 'pending' AND project_id IN ({marks})", [row["id"] for row in rows]):
        waiting.setdefault(q["project_id"], []).append(q)
    return [_project(row, viewer_id, roles_by_project[row["id"]], names.get(row["captain_id"], ""), stars,
                     waiting.get(row["id"], [])) for row in rows]


def project_dict(conn: sqlite3.Connection, row: sqlite3.Row, viewer_id: int | None = None) -> dict:
    return project_dicts(conn, [row], viewer_id)[0]


def _project(row, viewer_id: int | None, roles: list[dict], captain_name: str, stars: dict,
             waiting: list) -> dict:
    captain = {"name": captain_name}
    roster = [{"user_id": r["filled_by"], "name": r["member_name"], "role": r["name"], "role_id": r["id"],
               "is_captain": r["filled_by"] == row["captain_id"], "joined_at": r["filled_at"],
               "via": r["filled_via"], "reputation": stars.get(r["filled_by"], _NO_STARS)}
              for r in roles if r["filled_by"]]
    open_roles = [{"id": r["id"], "name": r["name"], "required_skills": r["required_skills"]}
                  for r in roles if not r["filled_by"]]
    member_ids = {m["user_id"] for m in roster} | {row["captain_id"]}
    return {
        "id": row["id"],
        "name": row["name"],
        "goal": row["goal"],
        "category": row["category"],
        "captain_id": row["captain_id"],
        "captain_name": captain["name"] if captain else "",
        "window": {"day": row["work_day"], "start": row["work_start"], "end": row["work_end"],
                   "label": fmt_window(row["work_day"], row["work_start"], row["work_end"]), "timezone": "IST"},
        "roles": roles,
        "roster": roster,
        "open_roles": open_roles,
        "team_size": len(roster),
        "is_captain": viewer_id == row["captain_id"],
        "is_member": viewer_id in member_ids,
        # The join code is the team's "key": only people already on the team see it.
        "join_code": row["join_code"] if viewer_id in member_ids else None,
        # Join requests waiting for the captain: the captain sees how many, a visitor sees their own.
        "pending_requests": len(waiting) if viewer_id == row["captain_id"] else None,
        "my_request": next(({"id": q["id"], "role_id": q["role_id"]} for q in waiting
                            if q["user_id"] == viewer_id), None),
        "updated_at": row["updated_at"],
    }


def get_project(conn: sqlite3.Connection, project_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()


def open_role_objects(project: dict) -> list[Role]:
    return [Role(id=r["id"], name=r["name"], required_skills=r["required_skills"]) for r in project["open_roles"]]


def member_ids(project: dict) -> set[int]:
    return {m["user_id"] for m in project["roster"]} | {project["captain_id"]}


def invitation_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    extra = conn.execute(
        "SELECT p.name AS project_name, p.work_day, p.work_start, p.work_end, r.name AS role_name, "
        "r.filled_by, f.name AS from_name, t.name AS to_name "
        "FROM projects p, project_roles r, users f, users t "
        "WHERE p.id = ? AND r.id = ? AND f.id = ? AND t.id = ?",
        (row["project_id"], row["role_id"], row["from_user"], row["to_user"])).fetchone()
    window_changes = (row["work_day"], row["work_start"], row["work_end"]) != \
                     (extra["work_day"], extra["work_start"], extra["work_end"])
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "project_name": extra["project_name"],
        "role_id": row["role_id"],
        "role_name": extra["role_name"],
        "role_open": extra["filled_by"] is None,
        "from_user": row["from_user"],
        "from_name": extra["from_name"],
        "to_user": row["to_user"],
        "to_name": extra["to_name"],
        "message": row["message"],
        "status": row["status"],
        "evidence": json.loads(row["evidence"]),
        "window": {"day": row["work_day"], "start": row["work_start"], "end": row["work_end"],
                   "label": fmt_window(row["work_day"], row["work_start"], row["work_end"])},
        # True while a draft proposes a different session than the project has saved.
        "changes_project_window": row["status"] == "draft" and window_changes,
        "project_window_label": fmt_window(extra["work_day"], extra["work_start"], extra["work_end"]),
        "created_at": row["created_at"],
        "sent_at": row["sent_at"],
        "responded_at": row["responded_at"],
    }
