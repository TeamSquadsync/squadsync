"""SquadSync API. Also serves the vanilla web UI from /web at the site root."""
import asyncio
import json
import re
import secrets
import sqlite3
from contextlib import asynccontextmanager

import segno
from fastapi import (BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request, WebSocket,
                     WebSocketDisconnect)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import (assistant, db_mysql, invitations, join_requests, meetings, membership, push, repo, seed,
               tasks)
from .config import WEB_DIR, settings
from .db import connect, database_name, get_db, init_db, integrity_errors, now, tx
from .events import live
from .matching import DAYS, RULE_TEXT, Role, evaluate, find_matches
from .security import (bearer_token, create_session, current_user, delete_session, hash_password,
                       user_for_token, verify_password)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    if database_name() == "mysql":
        # Opening a connection to a hosted database takes a few seconds. Open some now and keep them,
        # so the first people to use the app do not wait for it.
        db_mysql.keep_alive()
    if settings.demo_enabled:
        conn = connect()
        try:
            seed.seed_if_empty(conn)
        finally:
            conn.close()
    reminders = asyncio.create_task(_reminder_loop())
    yield
    reminders.cancel()


def _send_reminders() -> int:
    if database_name() == "mysql":
        db_mysql.keep_alive()           # idle connections get closed by a hosted database; refresh them
    conn = connect()
    try:
        return meetings.send_due_reminders(conn)
    finally:
        conn.close()


async def _reminder_loop() -> None:
    """Every 30 seconds: send the 15-minute reminder for any meeting that is due, push it, and nudge
    open clients. Reminders are also checked whenever someone loads their inbox, so a server that
    was asleep catches up as soon as anyone opens the app."""
    while True:
        try:
            if await asyncio.to_thread(_send_reminders):
                await asyncio.to_thread(push.deliver_untried)
                await live.broadcast("meeting reminder")
        except asyncio.CancelledError:
            raise
        except Exception:               # a failed pass must not stop future reminders
            pass
        await asyncio.sleep(30)


app = FastAPI(title="SquadSync", lifespan=lifespan)


@app.middleware("http")
async def no_stale_ui(request: Request, call_next):
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"   # browsers and the WebView always get fresh UI files
    return response


# Requests that change nothing other clients can see.
_QUIET = ("/api/auth/", "/api/notifications/read", "/api/devices", "/api/assistant/message")


@app.middleware("http")
async def tell_open_clients(request: Request, call_next):
    """Live sync: after any successful change, nudge every open client to re-fetch what it shows.
    Doing it here, for every write, means no endpoint can forget to announce a change."""
    response = await call_next(request)
    path = request.url.path
    if (request.method in ("POST", "PUT", "DELETE") and response.status_code < 400
            and path.startswith("/api/") and not path.startswith(_QUIET)):
        await live.broadcast(path)
    return response


@app.websocket("/ws")
async def live_socket(socket: WebSocket):
    """First message must be {"type": "auth", "token": "..."} (keeps the token out of URLs and logs)."""
    await socket.accept()
    try:
        hello = await socket.receive_json()
        conn = connect()
        try:
            user = user_for_token(conn, str(hello.get("token", ""))) if hello.get("type") == "auth" else None
        finally:
            conn.close()
        if user is None:
            await socket.close(code=4401)
            return
        live.add(socket, user["id"])
        await socket.send_json({"type": "ready"})
        while True:
            await socket.receive_text()           # clients only send keep-alive pings
    except (WebSocketDisconnect, ValueError, RuntimeError):
        pass
    finally:
        live.remove(socket)


# ---------- request bodies ---------------------------------------------------

class Slot(BaseModel):
    day: int = Field(ge=0, le=6)
    start: int = Field(ge=0, le=1439)
    end: int = Field(ge=1, le=1440)


class RegisterBody(BaseModel):
    email: str = Field(min_length=3, max_length=120, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=6, max_length=200)
    name: str = Field(min_length=1, max_length=80)


class LoginBody(BaseModel):
    email: str
    password: str


class ProfileBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    skills: list[str] = []
    preferred_roles: list[str] = []
    experience: str = Field(default="", max_length=600)
    availability: list[Slot] = []


class RoleBody(BaseModel):
    id: int | None = None
    name: str = Field(min_length=1, max_length=60)
    required_skills: list[str] = []


class ProjectBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    goal: str = Field(default="", max_length=300)
    category: str = Field(default="", max_length=40)
    window: Slot
    captain_role: RoleBody | None = None      # used on create: the slot the captain fills
    roles: list[RoleBody] = []


class AssistantBody(BaseModel):
    project_id: int
    text: str = Field(default="", max_length=600)
    conversation_id: str | None = None
    overrides: dict | None = None             # {day, start, end, roles:[{name, required_skills}]}
    force_demo: bool = False


class DraftBody(BaseModel):
    project_id: int
    selections: list[dict]                    # [{role_id, user_id}]
    conversation_id: str | None = None
    window: Slot | None = None


class MessageBody(BaseModel):
    message: str = Field(min_length=1, max_length=1500)


class ConfirmBody(BaseModel):
    confirm: bool = False


class TaskBody(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=600)
    assignee_id: int


class ReviewBody(BaseModel):
    stars: int | None = Field(default=None, ge=1, le=5)
    note: str = Field(default="", max_length=300)


class MeetingBody(BaseModel):
    topic: str = Field(min_length=1, max_length=120)
    purpose: str = "update"
    starts_at: str                              # ISO date-time with a time zone
    duration_min: int = Field(default=30, ge=10, le=240)
    meet_link: str = Field(default="", max_length=200)
    task_id: int | None = None


class MeetingLinkBody(BaseModel):
    meet_link: str = Field(default="", max_length=200)


class DeviceBody(BaseModel):
    token: str = Field(min_length=20, max_length=512)
    platform: str = Field(default="android", max_length=20)


class JoinRequestBody(BaseModel):
    role_id: int
    message: str = Field(default="", max_length=500)


class DecisionBody(BaseModel):
    note: str = Field(default="", max_length=300)


class JoinBody(BaseModel):
    role_id: int
    confirm: bool = False


def _clean(items: list[str], limit: int = 20) -> list[str]:
    seen, out = set(), []
    for item in items:
        item = " ".join(str(item).split())[:40]
        if item and item.lower() not in seen:
            seen.add(item.lower())
            out.append(item)
    return out[:limit]


def _check_slot(slot: Slot) -> None:
    if slot.start >= slot.end:
        raise HTTPException(422, "End time must be after start time")


# ---------- meta ---------------------------------------------------------------

@app.get("/api/health")
def health():
    info = {"ok": True, "database": database_name()}
    if settings.database_problem:
        info["database_note"] = settings.database_problem
    return info


@app.get("/api/meta")
def meta():
    return {
        "rule": RULE_TEXT, "days": DAYS, "timezone": "IST", "database": database_name(),
        "assistant": assistant.mode_info(),
        "role_catalog": [{"name": c["name"], "required_skills": c["skills"]} for c in assistant.ROLE_CATALOG],
        "demo": {"enabled": settings.demo_enabled,
                 "accounts": seed.demo_accounts() if settings.demo_enabled else []},
    }


@app.post("/api/demo/reset")
def demo_reset(conn: sqlite3.Connection = Depends(get_db)):
    """Demo only. Re-creates the fictional rows; rows that are not flagged is_demo are untouched."""
    if not settings.demo_enabled:
        raise HTTPException(403, "Demo reset is disabled on this server (SQUADSYNC_DEMO is not 1)")
    return seed.reset_demo(conn)


# ---------- account and profile ----------------------------------------------

@app.post("/api/auth/register")
def register(body: RegisterBody, conn: sqlite3.Connection = Depends(get_db)):
    try:
        cur = conn.execute("INSERT INTO users(email, password_hash, name, created_at, updated_at) VALUES (?,?,?,?,?)",
                           (body.email.strip(), hash_password(body.password), body.name.strip(), now(), now()))
    except integrity_errors():
        raise HTTPException(409, "An account with that email already exists")
    user = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {"token": create_session(conn, user["id"]), "user": repo.user_public(conn, user, True)}


@app.post("/api/auth/login")
def login(body: LoginBody, conn: sqlite3.Connection = Depends(get_db)):
    user = conn.execute("SELECT * FROM users WHERE email = ?", (body.email.strip(),)).fetchone()
    if user is None or not verify_password(body.password, user["password_hash"]):
        raise HTTPException(401, "Wrong email or password")
    return {"token": create_session(conn, user["id"]), "user": repo.user_public(conn, user, True)}


@app.post("/api/auth/logout")
def logout(token: str = Depends(bearer_token), conn: sqlite3.Connection = Depends(get_db)):
    delete_session(conn, token)
    return {"ok": True}


@app.get("/api/me")
def me(user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    return repo.user_public(conn, user, True)


@app.put("/api/me")
def update_me(body: ProfileBody, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    for slot in body.availability:
        _check_slot(slot)
    with tx(conn):
        conn.execute("UPDATE users SET name = ?, skills = ?, preferred_roles = ?, experience = ?, updated_at = ? "
                     "WHERE id = ?", (body.name.strip(), json.dumps(_clean(body.skills)),
                                      json.dumps(_clean(body.preferred_roles)), body.experience.strip(),
                                      now(), user["id"]))
        conn.execute("DELETE FROM availability WHERE user_id = ?", (user["id"],))
        conn.executemany("INSERT INTO availability(user_id, day, start_min, end_min) VALUES (?,?,?,?)",
                         [(user["id"], s.day, s.start, s.end) for s in body.availability])
    return repo.user_public(conn, conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone(), True)


@app.get("/api/users/{user_id}")
def get_user(user_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Student not found")
    return repo.user_public(conn, row)


@app.get("/api/users/{user_id}/reputation")
def get_reputation(user_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    """Stars and the contribution history behind them. Visible to any signed-in student."""
    if conn.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone() is None:
        raise HTTPException(404, "Student not found")
    return tasks.reputation(conn, user_id)


# ---------- projects -----------------------------------------------------------

def _project_or_404(conn, project_id: int, user) -> dict:
    row = repo.get_project(conn, project_id)
    if row is None:
        raise HTTPException(404, "Project not found")
    return repo.project_dict(conn, row, user["id"])


def _captain_project(conn, project_id: int, user) -> dict:
    project = _project_or_404(conn, project_id, user)
    if not project["is_captain"]:
        raise HTTPException(403, "Only the project captain can do that")
    return project


@app.get("/api/projects")
def list_projects(q: str = "", skill: str = "", role: str = "", day: int | None = None, mine: bool = False,
                  user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    projects = repo.project_dicts(
        conn, conn.execute("SELECT * FROM projects ORDER BY updated_at DESC, id").fetchall(), user["id"])
    q, skill, role = q.strip().lower(), skill.strip().lower(), role.strip().lower()

    def keep(p: dict) -> bool:
        if mine and not p["is_member"]:
            return False
        if q and q not in f"{p['name']} {p['goal']} {p['category']} {p['captain_name']}".lower():
            return False
        if day is not None and p["window"]["day"] != day:
            return False
        if skill and not any(skill in s.lower() for r in p["open_roles"] for s in r["required_skills"]):
            return False
        if role and not any(role in r["name"].lower() for r in p["open_roles"]):
            return False
        return True

    return [p for p in projects if keep(p)]


_new_join_code = membership.new_join_code


@app.post("/api/projects")
def create_project(body: ProjectBody, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    _check_slot(body.window)
    mine = body.captain_role or RoleBody(name="Captain")
    with tx(conn):
        cur = conn.execute(
            "INSERT INTO projects(name, goal, category, captain_id, join_code, work_day, work_start, work_end, "
            "is_demo, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (body.name.strip(), body.goal.strip(), body.category.strip(), user["id"],
             _new_join_code(conn, body.name), body.window.day, body.window.start, body.window.end,
             user["is_demo"], now(), now()))
        project_id = cur.lastrowid
        conn.execute("INSERT INTO project_roles(project_id, name, required_skills, filled_by, filled_at, filled_via, "
                     "position) VALUES (?,?,?,?,?,'captain',0)",
                     (project_id, mine.name.strip(), json.dumps(_clean(mine.required_skills)), user["id"], now()))
        for position, role in enumerate(body.roles, start=1):
            conn.execute("INSERT INTO project_roles(project_id, name, required_skills, position) VALUES (?,?,?,?)",
                         (project_id, role.name.strip(), json.dumps(_clean(role.required_skills)), position))
    return _project_or_404(conn, project_id, user)


@app.get("/api/projects/{project_id}")
def get_project(project_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    return _project_or_404(conn, project_id, user)


@app.put("/api/projects/{project_id}")
def update_project(project_id: int, body: ProjectBody, user=Depends(current_user),
                   conn: sqlite3.Connection = Depends(get_db)):
    project = _captain_project(conn, project_id, user)
    _check_slot(body.window)
    existing = {r["id"]: r for r in project["roles"]}
    kept = {r.id for r in body.roles if r.id in existing}
    with tx(conn):
        conn.execute("UPDATE projects SET name = ?, goal = ?, category = ?, work_day = ?, work_start = ?, "
                     "work_end = ?, updated_at = ? WHERE id = ?",
                     (body.name.strip(), body.goal.strip(), body.category.strip(), body.window.day,
                      body.window.start, body.window.end, now(), project_id))
        for role_id, role in existing.items():
            if role_id not in kept and not role["filled_by"]:      # filled slots are never removed here
                conn.execute("DELETE FROM project_roles WHERE id = ?", (role_id,))
        for position, role in enumerate(body.roles, start=1):
            if role.id in existing:
                conn.execute("UPDATE project_roles SET name = ?, required_skills = ? WHERE id = ?",
                             (role.name.strip(), json.dumps(_clean(role.required_skills)), role.id))
            else:
                conn.execute("INSERT INTO project_roles(project_id, name, required_skills, position) "
                             "VALUES (?,?,?,?)", (project_id, role.name.strip(),
                                                  json.dumps(_clean(role.required_skills)), 100 + position))
    return _project_or_404(conn, project_id, user)


@app.get("/api/projects/{project_id}/qr")
def project_qr(project_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    """Team QR for members to show. The payload is the same on web and phone: squadsync://join/<code>."""
    project = _project_or_404(conn, project_id, user)
    if not project["join_code"]:
        raise HTTPException(403, "Only team members can show the team QR")
    payload = f"squadsync://join/{project['join_code']}"
    svg = segno.make(payload, error="m").svg_inline(scale=6, border=3, dark="#000", light="#fff")
    return {"code": project["join_code"], "payload": payload, "svg": svg,
            "open_roles": len(project["open_roles"])}


@app.get("/api/projects/{project_id}/dashboard")
def dashboard(project_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    project = _captain_project(conn, project_id, user)
    rows = conn.execute("SELECT * FROM invitations WHERE project_id = ? AND status IN ('draft','sent') "
                        "ORDER BY id", (project_id,)).fetchall()
    invs = [repo.invitation_dict(conn, r) for r in rows]
    pending = [i for i in invs if i["status"] == "sent"]
    drafts = [i for i in invs if i["status"] == "draft"]
    filled = [r for r in project["roles"] if r["filled_by"]]
    asking = join_requests.list_for_project(conn, project)["pending"]
    # Every count is the length of the list returned beside it.
    return {"project": project,
            "counts": {"team_size": len(project["roster"]), "filled_roles": len(filled),
                       "open_roles": len(project["open_roles"]), "pending_invitations": len(pending),
                       "drafts": len(drafts), "join_requests": len(asking)},
            "roster": project["roster"], "filled_roles": filled, "open_roles": project["open_roles"],
            "pending_invitations": pending, "drafts": drafts, "join_requests": asking}


@app.get("/api/projects/{project_id}/matches")
def project_matches(project_id: int, day: int | None = None, start: int | None = None, end: int | None = None,
                    user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    """Plain matching for the project's open roles, no assistant involved."""
    project = _captain_project(conn, project_id, user)
    w = project["window"]
    day, start, end = (w["day"] if day is None else day, w["start"] if start is None else start,
                       w["end"] if end is None else end)
    if not (0 <= day <= 6 and 0 <= start < end <= 1440):
        raise HTTPException(422, "Invalid working window")
    result = find_matches(repo.open_role_objects(project), repo.all_students(conn), day, start, end,
                          exclude_ids=repo.member_ids(project))
    return assistant.decorate(project, result, None)


@app.get("/api/recommendations")
def recommendations(user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    """Solo-student discovery: the same evaluate() used for teammate matching, pointed the other way."""
    me_student = repo.student(conn, user["id"])
    out = []
    for project in repo.project_dicts(conn, conn.execute("SELECT * FROM projects ORDER BY id").fetchall(), user["id"]):
        if project["is_member"]:
            continue
        w = project["window"]
        for role in project["open_roles"]:
            cand = evaluate(Role(role["id"], role["name"], role["required_skills"]), me_student,
                            w["day"], w["start"], w["end"])
            if cand and cand["fit"] != "none":
                out.append({"project": project, "role_id": role["id"], "role_name": role["name"],
                            "fit": cand["fit"], "overlap_label": cand["overlap_label"],
                            "overlap_pct": cand["overlap_pct"], "why": cand["why"], "score": cand["score"]})
    out.sort(key=lambda r: (r["fit"] != "full", -r["score"], r["project"]["id"]))
    return out


# ---------- tasks and stars ----------------------------------------------------------

def _member_project(conn, project_id: int, user) -> dict:
    project = _project_or_404(conn, project_id, user)
    if not project["is_member"]:
        raise HTTPException(403, "Only people on this team can see this")
    return project


@app.get("/api/projects/{project_id}/tasks")
def list_tasks(project_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    project = _member_project(conn, project_id, user)
    return {"project": project, "tasks": tasks.list_tasks(conn, project, user["id"])}


@app.post("/api/projects/{project_id}/tasks")
def create_task(project_id: int, body: TaskBody, background: BackgroundTasks, user=Depends(current_user),
                conn: sqlite3.Connection = Depends(get_db)):
    project = _member_project(conn, project_id, user)
    background.add_task(push.deliver_untried)
    return tasks.create(conn, user, project, body.title, body.description, body.assignee_id)


@app.post("/api/tasks/{task_id}/submit")
def submit_task(task_id: int, background: BackgroundTasks, user=Depends(current_user),
                conn: sqlite3.Connection = Depends(get_db)):
    background.add_task(push.deliver_untried)
    return tasks.submit(conn, user, task_id)


@app.post("/api/tasks/{task_id}/approve")
def approve_task(task_id: int, body: ReviewBody, background: BackgroundTasks, user=Depends(current_user),
                 conn: sqlite3.Connection = Depends(get_db)):
    """Captain only. This is where stars are awarded."""
    background.add_task(push.deliver_untried)
    return tasks.approve(conn, user, task_id, body.stars, body.note)


@app.post("/api/tasks/{task_id}/return")
def return_task(task_id: int, body: ReviewBody, background: BackgroundTasks, user=Depends(current_user),
                conn: sqlite3.Connection = Depends(get_db)):
    background.add_task(push.deliver_untried)
    return tasks.send_back(conn, user, task_id, body.note)


@app.delete("/api/tasks/{task_id}")
def delete_task(task_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    tasks.delete(conn, user, task_id)
    return {"ok": True}


# ---------- meeting requests ------------------------------------------------------------

@app.get("/api/projects/{project_id}/meetings")
def list_meetings(project_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    project = _member_project(conn, project_id, user)
    return {"project": project, "meetings": meetings.list_for_project(conn, project, user["id"]),
            "purposes": meetings.PURPOSES,
            "tasks": [{"id": t["id"], "title": t["title"]} for t in tasks.list_tasks(conn, project, user["id"])]}


@app.post("/api/projects/{project_id}/meetings")
def request_meeting(project_id: int, body: MeetingBody, background: BackgroundTasks, user=Depends(current_user),
                    conn: sqlite3.Connection = Depends(get_db)):
    project = _member_project(conn, project_id, user)
    background.add_task(push.deliver_untried)
    return meetings.request(conn, user, project, body.topic, body.purpose, body.starts_at, body.duration_min,
                            body.meet_link, body.task_id)


@app.get("/api/meetings/upcoming")
def upcoming_meetings(user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    return meetings.upcoming_for_user(conn, user["id"])


@app.post("/api/meetings/{meeting_id}/accept")
def accept_meeting(meeting_id: int, body: MeetingLinkBody, background: BackgroundTasks, user=Depends(current_user),
                   conn: sqlite3.Connection = Depends(get_db)):
    background.add_task(push.deliver_untried)
    return meetings.decide(conn, user, meeting_id, True, body.meet_link)


@app.post("/api/meetings/{meeting_id}/decline")
def decline_meeting(meeting_id: int, background: BackgroundTasks, user=Depends(current_user),
                    conn: sqlite3.Connection = Depends(get_db)):
    background.add_task(push.deliver_untried)
    return meetings.decide(conn, user, meeting_id, False)


@app.put("/api/meetings/{meeting_id}/link")
def set_meeting_link(meeting_id: int, body: MeetingLinkBody, background: BackgroundTasks, user=Depends(current_user),
                     conn: sqlite3.Connection = Depends(get_db)):
    background.add_task(push.deliver_untried)
    return meetings.set_link(conn, user, meeting_id, body.meet_link)


@app.post("/api/meetings/{meeting_id}/cancel")
def cancel_meeting(meeting_id: int, background: BackgroundTasks, user=Depends(current_user),
                   conn: sqlite3.Connection = Depends(get_db)):
    background.add_task(push.deliver_untried)
    return meetings.cancel(conn, user, meeting_id)


# ---------- joining with a team code (QR in Phase 3) ---------------------------

@app.get("/api/join/{code}")
def join_preview(code: str, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute("SELECT * FROM projects WHERE join_code = ?", (code.strip(),)).fetchone()
    if row is None:
        raise HTTPException(404, "That join code is not valid")
    project = repo.project_dict(conn, row, user["id"])
    me_student = repo.student(conn, user["id"])
    w = project["window"]
    roles = []
    for role in project["open_roles"]:
        cand = evaluate(Role(role["id"], role["name"], role["required_skills"]), me_student,
                        w["day"], w["start"], w["end"])
        roles.append({**role, "eligible": cand is not None, "fit": cand["fit"] if cand else None,
                      "why": cand["why"] if cand else
                      f"Your profile does not list {', '.join(role['required_skills'])}."})
    return {"project": {k: project[k] for k in ("id", "name", "goal", "captain_name", "window", "roster",
                                                "team_size", "is_member")},
            "open_roles": roles}


@app.post("/api/join/{code}")
def join(code: str, body: JoinBody, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    if not body.confirm:
        raise HTTPException(400, "Joining needs an explicit confirmation")
    return invitations.join_by_code(conn, user, code, body.role_id)


# ---------- join requests: a student asks, the captain decides -----------------------------

@app.get("/api/projects/{project_id}/request-options")
def join_request_options(project_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    return join_requests.options(conn, user, _project_or_404(conn, project_id, user))


@app.post("/api/projects/{project_id}/requests")
def send_join_request(project_id: int, body: JoinRequestBody, background: BackgroundTasks,
                      user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    background.add_task(push.deliver_untried)
    return join_requests.create(conn, user, _project_or_404(conn, project_id, user), body.role_id, body.message)


@app.get("/api/projects/{project_id}/requests")
def list_join_requests(project_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    project = _captain_project(conn, project_id, user)
    return {"project": project, **join_requests.list_for_project(conn, project)}


@app.post("/api/requests/{request_id}/approve")
def approve_join_request(request_id: int, body: ConfirmBody, background: BackgroundTasks,
                         user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    if not body.confirm:
        raise HTTPException(400, "Approving a join request needs an explicit confirmation")
    background.add_task(push.deliver_untried)
    return join_requests.approve(conn, user, request_id)


@app.post("/api/requests/{request_id}/reject")
def reject_join_request(request_id: int, body: DecisionBody, background: BackgroundTasks,
                        user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    background.add_task(push.deliver_untried)
    return join_requests.reject(conn, user, request_id, body.note)


@app.post("/api/requests/{request_id}/withdraw")
def withdraw_join_request(request_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    return join_requests.withdraw(conn, user, request_id)


# ---------- leaving a team, removing a member ----------------------------------------

@app.post("/api/projects/{project_id}/leave")
def leave_team(project_id: int, body: ConfirmBody, background: BackgroundTasks, user=Depends(current_user),
               conn: sqlite3.Connection = Depends(get_db)):
    if not body.confirm:
        raise HTTPException(400, "Leaving a team needs an explicit confirmation")
    background.add_task(push.deliver_untried)
    return membership.leave(conn, user, project_id)


@app.post("/api/projects/{project_id}/members/{member_id}/remove")
def remove_member(project_id: int, member_id: int, body: ConfirmBody, background: BackgroundTasks,
                  user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    if not body.confirm:
        raise HTTPException(400, "Removing a member needs an explicit confirmation")
    background.add_task(push.deliver_untried)
    return membership.remove(conn, user, project_id, member_id)


# ---------- assistant ------------------------------------------------------------

@app.post("/api/assistant/message")
def assistant_message(body: AssistantBody, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    project = _project_or_404(conn, body.project_id, user)
    return assistant.handle_message(conn, user, project, body.text, body.conversation_id,
                                    body.overrides, body.force_demo)


@app.post("/api/assistant/draft")
def assistant_draft(body: DraftBody, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    """Runs the draft_invitations tool for the candidates the captain ticked. Sends nothing."""
    project = _captain_project(conn, body.project_id, user)
    run = assistant.last_run(conn, user["id"], project["id"], body.conversation_id)
    if body.window:
        _check_slot(body.window)
        day, start, end = body.window.day, body.window.start, body.window.end
    elif run:
        interp = json.loads(run["interpretation"])
        day, start, end = interp["day"], interp["start"], interp["end"]
    else:
        w = project["window"]
        day, start, end = w["day"], w["start"], w["end"]
    return invitations.draft_invitations(conn, user, project, body.selections, day, start, end)


# ---------- invitations ----------------------------------------------------------

@app.get("/api/invitations")
def list_invitations(box: str = "received", user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    if box == "sent":
        rows = conn.execute("SELECT * FROM invitations WHERE from_user = ? ORDER BY id DESC", (user["id"],))
    else:   # a recipient never sees drafts: until the captain approves, nothing exists for them
        rows = conn.execute("SELECT * FROM invitations WHERE to_user = ? AND status NOT IN ('draft','cancelled') "
                            "ORDER BY id DESC", (user["id"],))
    return [repo.invitation_dict(conn, r) for r in rows.fetchall()]


@app.get("/api/invitations/{inv_id}")
def get_invitation(inv_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    return repo.invitation_dict(conn, invitations.get_visible(conn, user, inv_id))


@app.put("/api/invitations/{inv_id}")
def edit_draft(inv_id: int, body: MessageBody, user=Depends(current_user),
               conn: sqlite3.Connection = Depends(get_db)):
    inv = invitations.get_visible(conn, user, inv_id)
    if inv["from_user"] != user["id"]:
        raise HTTPException(403, "Only the sender can edit this invitation")
    changed = conn.execute("UPDATE invitations SET message = ?, updated_at = ? WHERE id = ? AND status = 'draft'",
                           (body.message.strip(), now(), inv_id)).rowcount
    if not changed:
        raise HTTPException(409, "Only drafts can be edited")
    return repo.invitation_dict(conn, invitations.get_visible(conn, user, inv_id))


@app.delete("/api/invitations/{inv_id}")
def cancel_invitation(inv_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    inv = invitations.get_visible(conn, user, inv_id)
    if inv["from_user"] != user["id"]:
        raise HTTPException(403, "Only the sender can cancel this invitation")
    conn.execute("UPDATE invitations SET status = 'cancelled', updated_at = ? WHERE id = ? "
                 "AND status IN ('draft','sent')", (now(), inv_id))
    return {"ok": True}


@app.post("/api/invitations/{inv_id}/approve")
def approve_invitation(inv_id: int, body: ConfirmBody, background: BackgroundTasks, user=Depends(current_user),
                       idempotency_key: str | None = Header(default=None),
                       conn: sqlite3.Connection = Depends(get_db)):
    """The approval gate. Authenticated captain + explicit confirm. Not reachable by the assistant."""
    if not body.confirm:
        raise HTTPException(400, "Sending needs an explicit confirmation")
    result = invitations.approve(conn, user, inv_id, idempotency_key)
    if result["newly_sent"]:
        # The inbox row already exists. Remote push is an extra, sent after the response;
        # a repeat approval never reaches this line, so a push cannot be sent twice either.
        background.add_task(push.deliver_invitation, inv_id)
    return result


@app.post("/api/invitations/{inv_id}/accept")
def accept_invitation(inv_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    return invitations.accept(conn, user, inv_id)


@app.post("/api/invitations/{inv_id}/decline")
def decline_invitation(inv_id: int, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    return invitations.decline(conn, user, inv_id)


# ---------- inbox ------------------------------------------------------------------

@app.get("/api/notifications")
def list_notifications(user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    meetings.send_due_reminders(conn)        # catch up on reminders if the background loop was asleep
    rows = conn.execute("SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT 100",
                        (user["id"],)).fetchall()
    items = [dict(r) for r in rows]
    return {"items": items, "unread": sum(1 for i in items if not i["is_read"])}


@app.post("/api/notifications/read")
def mark_read(user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    conn.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ?", (user["id"],))
    return {"ok": True}


# ---------- push devices -----------------------------------------------------------

@app.post("/api/devices")
def register_device(body: DeviceBody, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    push.register_device(conn, user["id"], body.token, body.platform)
    return {"ok": True, "push_configured": push.configured()}


@app.post("/api/devices/unregister")
def unregister_device(body: DeviceBody, user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    conn.execute("DELETE FROM devices WHERE token = ? AND user_id = ?", (body.token, user["id"]))
    return {"ok": True}


@app.get("/api/push/status")
def push_status(user=Depends(current_user), conn: sqlite3.Connection = Depends(get_db)):
    devices = conn.execute("SELECT COUNT(*) AS n FROM devices WHERE user_id = ?", (user["id"],)).fetchone()["n"]
    return {"server_configured": push.configured(), "my_devices": devices}


# Web UI last, so /api/* routes win.
app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
