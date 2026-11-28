"""Database access. SQLite by default (a single file, nothing to install); MySQL when DATABASE_URL
starts with mysql:// (see db_mysql.py). One connection per request; explicit transactions via tx().
The schema below is the SQLite one. The MySQL version of the same tables is in db_mysql.py."""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY,
    email           TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash   TEXT NOT NULL,
    name            TEXT NOT NULL,
    skills          TEXT NOT NULL DEFAULT '[]',      -- JSON list
    preferred_roles TEXT NOT NULL DEFAULT '[]',      -- JSON list
    experience      TEXT NOT NULL DEFAULT '',
    is_demo         INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

-- Weekly availability. day: 0=Monday .. 6=Sunday. Minutes since midnight, IST wall clock.
CREATE TABLE IF NOT EXISTS availability (
    id        INTEGER PRIMARY KEY,
    user_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day       INTEGER NOT NULL CHECK (day BETWEEN 0 AND 6),
    start_min INTEGER NOT NULL,
    end_min   INTEGER NOT NULL,
    CHECK (start_min >= 0 AND end_min <= 1440 AND start_min < end_min)
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    goal       TEXT NOT NULL DEFAULT '',
    category   TEXT NOT NULL DEFAULT '',
    captain_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    join_code  TEXT NOT NULL UNIQUE COLLATE NOCASE,
    work_day   INTEGER NOT NULL CHECK (work_day BETWEEN 0 AND 6),
    work_start INTEGER NOT NULL,
    work_end   INTEGER NOT NULL,
    is_demo    INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (work_start >= 0 AND work_end <= 1440 AND work_start < work_end)
);

-- One row per role slot. The roster is the set of rows with filled_by set
-- (the captain fills their own slot). Open roles are the rows with filled_by NULL.
CREATE TABLE IF NOT EXISTS project_roles (
    id              INTEGER PRIMARY KEY,
    project_id      INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name            TEXT NOT NULL,
    required_skills TEXT NOT NULL DEFAULT '[]',     -- JSON list
    filled_by       INTEGER REFERENCES users(id) ON DELETE SET NULL,
    filled_at       TEXT,
    filled_via      TEXT,                           -- captain | invitation | join_code | request
    position        INTEGER NOT NULL DEFAULT 0
);
-- A student holds at most one slot per project.
CREATE UNIQUE INDEX IF NOT EXISTS one_slot_per_member
    ON project_roles(project_id, filled_by) WHERE filled_by IS NOT NULL;

CREATE TABLE IF NOT EXISTS invitations (
    id              INTEGER PRIMARY KEY,
    project_id      INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    role_id         INTEGER NOT NULL REFERENCES project_roles(id) ON DELETE CASCADE,
    from_user       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    to_user         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    message         TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'draft'
                    CHECK (status IN ('draft','sent','accepted','declined','cancelled','expired')),
    evidence        TEXT NOT NULL DEFAULT '{}',     -- JSON: the match facts shown to the captain
    work_day        INTEGER NOT NULL,               -- session the invitation is for
    work_start      INTEGER NOT NULL,
    work_end        INTEGER NOT NULL,
    idempotency_key TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    sent_at         TEXT,
    responded_at    TEXT
);
-- At most one live (draft or sent) invitation per student per role.
CREATE UNIQUE INDEX IF NOT EXISTS one_live_invitation
    ON invitations(role_id, to_user) WHERE status IN ('draft','sent');

-- A student asking the captain for an open role. See join_requests.py for the life cycle.
CREATE TABLE IF NOT EXISTS join_requests (
    id            INTEGER PRIMARY KEY,
    project_id    INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    role_id       INTEGER NOT NULL REFERENCES project_roles(id) ON DELETE CASCADE,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    message       TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending','approved','rejected','withdrawn','expired')),
    decision_note TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    decided_at    TEXT
);
-- One waiting request per student per team.
CREATE UNIQUE INDEX IF NOT EXISTS one_pending_join_request
    ON join_requests(project_id, user_id) WHERE status = 'pending';

-- In-app inbox. channel says how it was delivered: 'inbox' (always) or 'push' (verified FCM send).
CREATE TABLE IF NOT EXISTS notifications (
    id            INTEGER PRIMARY KEY,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind          TEXT NOT NULL,
    title         TEXT NOT NULL,
    body          TEXT NOT NULL DEFAULT '',
    invitation_id INTEGER REFERENCES invitations(id) ON DELETE CASCADE,
    project_id    INTEGER REFERENCES projects(id) ON DELETE CASCADE,
    channel       TEXT NOT NULL DEFAULT 'inbox',
    is_read       INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    meeting_id    INTEGER REFERENCES meetings(id) ON DELETE CASCADE,
    route         TEXT,                             -- screen to open when the notification is tapped
    push_tried    INTEGER NOT NULL DEFAULT 0        -- 1 once a remote push has been attempted (at most once)
);
-- Belt and braces against duplicate sends: one notification of a kind per invitation per user.
CREATE UNIQUE INDEX IF NOT EXISTS one_notification_per_event
    ON notifications(user_id, kind, invitation_id) WHERE invitation_id IS NOT NULL;

-- Phones registered for push (FCM registration tokens). One row per app install.
CREATE TABLE IF NOT EXISTS devices (
    id         INTEGER PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token      TEXT NOT NULL UNIQUE,
    platform   TEXT NOT NULL DEFAULT 'android',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Work a captain assigns to a team member. Approved tasks with stars ARE the reputation:
-- totals and history are always counted from these rows, never stored separately.
CREATE TABLE IF NOT EXISTS tasks (
    id           INTEGER PRIMARY KEY,
    project_id   INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title        TEXT NOT NULL,
    description  TEXT NOT NULL DEFAULT '',
    assignee_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_by   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status       TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','submitted','approved')),
    stars        INTEGER CHECK (stars BETWEEN 1 AND 5),      -- set only on approval, never by the assignee
    review_note  TEXT NOT NULL DEFAULT '',
    approved_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at   TEXT NOT NULL,
    submitted_at TEXT,
    approved_at  TEXT,
    updated_at   TEXT NOT NULL
);

-- Meeting requests. starts_at is a UTC timestamp; the UI shows it in IST.
CREATE TABLE IF NOT EXISTS meetings (
    id           INTEGER PRIMARY KEY,
    project_id   INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    requested_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    topic        TEXT NOT NULL,
    purpose      TEXT NOT NULL CHECK (purpose IN ('update','discussion','task_review')),
    task_id      INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
    starts_at    TEXT NOT NULL,
    duration_min INTEGER NOT NULL CHECK (duration_min BETWEEN 10 AND 240),
    meet_link    TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL CHECK (status IN ('requested','scheduled','declined','cancelled')),
    decided_by   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reminded_at  TEXT,                                       -- set when the 15-minute reminder went out
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

-- Each assistant turn, so "what changed since last time" comes from stored records.
CREATE TABLE IF NOT EXISTS assistant_runs (
    id              INTEGER PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    project_id      INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    mode            TEXT NOT NULL,
    user_text       TEXT NOT NULL,
    interpretation  TEXT NOT NULL,
    result          TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
"""


def now() -> str:
    """UTC timestamp for record keeping (the UI shows these in IST)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def using_mysql() -> bool:
    return settings.database_url.startswith("mysql")


def database_name() -> str:
    return "mysql" if using_mysql() else "sqlite"


def integrity_errors() -> tuple:
    """The "that would break a unique rule" errors of whichever database is in use."""
    if using_mysql():
        from . import db_mysql
        return (sqlite3.IntegrityError, db_mysql.IntegrityError)
    return (sqlite3.IntegrityError,)


def connect():
    """A connection to the configured database. Both kinds offer the same few methods the app uses:
    execute(sql, params) -> fetchone / fetchall / iteration / rowcount / lastrowid, executemany, close."""
    if using_mysql():
        from . import db_mysql
        return db_mysql.connect()
    Path(settings.db_path).parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None: autocommit; we open transactions ourselves with tx().
    conn = sqlite3.connect(settings.db_path, timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def init_db() -> None:
    if using_mysql():
        from . import db_mysql
        db_mysql.init_db()
        return
    conn = connect()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        _migrate(conn)
    finally:
        conn.close()


def _migrate(conn: sqlite3.Connection) -> None:
    """Bring a SQLite database made by an older version up to date. Safe to run on every start."""
    have = {row["name"] for row in conn.execute("PRAGMA table_info(notifications)")}
    for name, definition in (("meeting_id", "INTEGER REFERENCES meetings(id) ON DELETE CASCADE"),
                             ("route", "TEXT"),
                             ("push_tried", "INTEGER NOT NULL DEFAULT 0")):
        if name not in have:
            conn.execute(f"ALTER TABLE notifications ADD COLUMN {name} {definition}")
    # One notification of each kind per meeting per person: a reminder can never arrive twice.
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_notification_per_meeting_event "
                 "ON notifications(user_id, kind, meeting_id) WHERE meeting_id IS NOT NULL")


@contextmanager
def tx(conn):
    """Write transaction: everything inside happens completely or not at all, and only one write
    transaction runs at a time. That is what makes "two students want the last role" safe: the
    second one waits, then sees the role already taken.
    SQLite: BEGIN IMMEDIATE takes the write lock up front. MySQL: see db_mysql.begin()."""
    if using_mysql():
        from . import db_mysql
        db_mysql.begin(conn)
        try:
            yield conn
        except BaseException:
            db_mysql.end(conn, commit=False)
            raise
        else:
            db_mysql.end(conn, commit=True)
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def get_db():
    """FastAPI dependency."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()
