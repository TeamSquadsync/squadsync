"""MySQL backend. Used when DATABASE_URL starts with mysql://

The rest of the app is written once, in the style of Python's sqlite3 module:
    conn.execute("... WHERE id = ?", (id,)).fetchone()["name"]
MySQLConnection below offers that same small surface on top of PyMySQL and adapts the few places
where the two databases write SQL differently, so no query in the app needs two versions.
"""
import queue
import ssl
import threading
from decimal import Decimal
from functools import lru_cache
from urllib.parse import parse_qs, unquote, urlsplit

import pymysql
from pymysql.constants import CLIENT

from .config import settings

IntegrityError = pymysql.err.IntegrityError

# Tables in an order where every table comes after the ones it refers to.
# Differences from the SQLite schema, and why:
#   - Text that is indexed or has a default is VARCHAR (MySQL cannot index or default plain TEXT).
#   - Emails and join codes are declared with a case-insensitive collation, the same "ignore
#     upper/lower case" behaviour SQLite got from COLLATE NOCASE. It is stated explicitly because
#     MySQL-compatible servers differ in their default (TiDB compares case-sensitively).
#   - SQLite's partial unique indexes ("unique only where ...") do not exist in MySQL. A unique key
#     that includes a nullable column does the same job, because MySQL lets NULLs repeat:
#       * a student holds one slot per project: UNIQUE(project_id, filled_by), filled_by NULL = open slot
#       * one live invitation per student per role: the generated column `live` is 1 for draft/sent
#         and NULL otherwise, so only live invitations can collide
#       * one notification per event: invitation_id / meeting_id are NULL for other kinds
SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users (
        id              BIGINT PRIMARY KEY AUTO_INCREMENT,
        email           VARCHAR(190) COLLATE utf8mb4_general_ci NOT NULL UNIQUE,
        password_hash   VARCHAR(255) NOT NULL,
        name            VARCHAR(120) NOT NULL,
        skills          VARCHAR(2000) NOT NULL DEFAULT '[]',
        preferred_roles VARCHAR(2000) NOT NULL DEFAULT '[]',
        experience      VARCHAR(1000) NOT NULL DEFAULT '',
        is_demo         TINYINT NOT NULL DEFAULT 0,
        created_at      VARCHAR(24) NOT NULL,
        updated_at      VARCHAR(24) NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS availability (
        id        BIGINT PRIMARY KEY AUTO_INCREMENT,
        user_id   BIGINT NOT NULL,
        day       TINYINT NOT NULL,
        start_min INT NOT NULL,
        end_min   INT NOT NULL,
        CONSTRAINT availability_day CHECK (day BETWEEN 0 AND 6),
        CONSTRAINT availability_range CHECK (start_min >= 0 AND end_min <= 1440 AND start_min < end_min),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS sessions (
        token_hash CHAR(64) PRIMARY KEY,
        user_id    BIGINT NOT NULL,
        created_at VARCHAR(24) NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS projects (
        id         BIGINT PRIMARY KEY AUTO_INCREMENT,
        name       VARCHAR(120) NOT NULL,
        goal       VARCHAR(600) NOT NULL DEFAULT '',
        category   VARCHAR(80) NOT NULL DEFAULT '',
        captain_id BIGINT NOT NULL,
        join_code  VARCHAR(64) COLLATE utf8mb4_general_ci NOT NULL UNIQUE,
        work_day   TINYINT NOT NULL,
        work_start INT NOT NULL,
        work_end   INT NOT NULL,
        is_demo    TINYINT NOT NULL DEFAULT 0,
        created_at VARCHAR(24) NOT NULL,
        updated_at VARCHAR(24) NOT NULL,
        CONSTRAINT projects_day CHECK (work_day BETWEEN 0 AND 6),
        CONSTRAINT projects_range CHECK (work_start >= 0 AND work_end <= 1440 AND work_start < work_end),
        FOREIGN KEY (captain_id) REFERENCES users(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS project_roles (
        id              BIGINT PRIMARY KEY AUTO_INCREMENT,
        project_id      BIGINT NOT NULL,
        name            VARCHAR(120) NOT NULL,
        required_skills VARCHAR(2000) NOT NULL DEFAULT '[]',
        filled_by       BIGINT NULL,
        filled_at       VARCHAR(24) NULL,
        filled_via      VARCHAR(20) NULL,
        position        INT NOT NULL DEFAULT 0,
        UNIQUE KEY one_slot_per_member (project_id, filled_by),
        FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
        FOREIGN KEY (filled_by) REFERENCES users(id) ON DELETE SET NULL
    )""",
    """CREATE TABLE IF NOT EXISTS invitations (
        id              BIGINT PRIMARY KEY AUTO_INCREMENT,
        project_id      BIGINT NOT NULL,
        role_id         BIGINT NOT NULL,
        from_user       BIGINT NOT NULL,
        to_user         BIGINT NOT NULL,
        message         TEXT NOT NULL,
        status          VARCHAR(12) NOT NULL DEFAULT 'draft',
        evidence        TEXT NOT NULL,
        work_day        TINYINT NOT NULL,
        work_start      INT NOT NULL,
        work_end        INT NOT NULL,
        idempotency_key VARCHAR(200) NULL,
        created_at      VARCHAR(24) NOT NULL,
        updated_at      VARCHAR(24) NOT NULL,
        sent_at         VARCHAR(24) NULL,
        responded_at    VARCHAR(24) NULL,
        live            TINYINT GENERATED ALWAYS AS (CASE WHEN status IN ('draft','sent') THEN 1 ELSE NULL END) VIRTUAL,
        CONSTRAINT invitations_status CHECK (status IN ('draft','sent','accepted','declined','cancelled','expired')),
        UNIQUE KEY one_live_invitation (role_id, to_user, live),
        FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
        FOREIGN KEY (role_id) REFERENCES project_roles(id) ON DELETE CASCADE,
        FOREIGN KEY (from_user) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (to_user) REFERENCES users(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS join_requests (
        id            BIGINT PRIMARY KEY AUTO_INCREMENT,
        project_id    BIGINT NOT NULL,
        role_id       BIGINT NOT NULL,
        user_id       BIGINT NOT NULL,
        message       VARCHAR(600) NOT NULL DEFAULT '',
        status        VARCHAR(12) NOT NULL DEFAULT 'pending',
        decision_note VARCHAR(400) NOT NULL DEFAULT '',
        created_at    VARCHAR(24) NOT NULL,
        updated_at    VARCHAR(24) NOT NULL,
        decided_at    VARCHAR(24) NULL,
        live          TINYINT GENERATED ALWAYS AS (CASE WHEN status = 'pending' THEN 1 ELSE NULL END) VIRTUAL,
        CONSTRAINT join_requests_status CHECK (status IN ('pending','approved','rejected','withdrawn','expired')),
        UNIQUE KEY one_pending_join_request (project_id, user_id, live),
        FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
        FOREIGN KEY (role_id) REFERENCES project_roles(id) ON DELETE CASCADE,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS tasks (
        id           BIGINT PRIMARY KEY AUTO_INCREMENT,
        project_id   BIGINT NOT NULL,
        title        VARCHAR(200) NOT NULL,
        description  VARCHAR(1000) NOT NULL DEFAULT '',
        assignee_id  BIGINT NOT NULL,
        created_by   BIGINT NOT NULL,
        status       VARCHAR(12) NOT NULL DEFAULT 'open',
        stars        TINYINT NULL,
        review_note  VARCHAR(600) NOT NULL DEFAULT '',
        approved_by  BIGINT NULL,
        created_at   VARCHAR(24) NOT NULL,
        submitted_at VARCHAR(24) NULL,
        approved_at  VARCHAR(24) NULL,
        updated_at   VARCHAR(24) NOT NULL,
        CONSTRAINT tasks_status CHECK (status IN ('open','submitted','approved')),
        CONSTRAINT tasks_stars CHECK (stars BETWEEN 1 AND 5),
        FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
        FOREIGN KEY (assignee_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (approved_by) REFERENCES users(id) ON DELETE SET NULL
    )""",
    """CREATE TABLE IF NOT EXISTS meetings (
        id           BIGINT PRIMARY KEY AUTO_INCREMENT,
        project_id   BIGINT NOT NULL,
        requested_by BIGINT NOT NULL,
        topic        VARCHAR(200) NOT NULL,
        purpose      VARCHAR(20) NOT NULL,
        task_id      BIGINT NULL,
        starts_at    VARCHAR(24) NOT NULL,
        duration_min INT NOT NULL,
        meet_link    VARCHAR(300) NOT NULL DEFAULT '',
        status       VARCHAR(12) NOT NULL,
        decided_by   BIGINT NULL,
        reminded_at  VARCHAR(24) NULL,
        created_at   VARCHAR(24) NOT NULL,
        updated_at   VARCHAR(24) NOT NULL,
        CONSTRAINT meetings_purpose CHECK (purpose IN ('update','discussion','task_review')),
        CONSTRAINT meetings_length CHECK (duration_min BETWEEN 10 AND 240),
        CONSTRAINT meetings_status CHECK (status IN ('requested','scheduled','declined','cancelled')),
        KEY meetings_due (status, starts_at),
        FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
        FOREIGN KEY (requested_by) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE SET NULL,
        FOREIGN KEY (decided_by) REFERENCES users(id) ON DELETE SET NULL
    )""",
    """CREATE TABLE IF NOT EXISTS notifications (
        id            BIGINT PRIMARY KEY AUTO_INCREMENT,
        user_id       BIGINT NOT NULL,
        kind          VARCHAR(40) NOT NULL,
        title         VARCHAR(300) NOT NULL,
        body          VARCHAR(1000) NOT NULL DEFAULT '',
        invitation_id BIGINT NULL,
        project_id    BIGINT NULL,
        channel       VARCHAR(10) NOT NULL DEFAULT 'inbox',
        is_read       TINYINT NOT NULL DEFAULT 0,
        created_at    VARCHAR(24) NOT NULL,
        meeting_id    BIGINT NULL,
        route         VARCHAR(120) NULL,
        push_tried    TINYINT NOT NULL DEFAULT 0,
        UNIQUE KEY one_notification_per_event (user_id, kind, invitation_id),
        UNIQUE KEY one_notification_per_meeting_event (user_id, kind, meeting_id),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (invitation_id) REFERENCES invitations(id) ON DELETE CASCADE,
        FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
        FOREIGN KEY (meeting_id) REFERENCES meetings(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS devices (
        id         BIGINT PRIMARY KEY AUTO_INCREMENT,
        user_id    BIGINT NOT NULL,
        token      VARCHAR(512) CHARACTER SET ascii NOT NULL UNIQUE,
        platform   VARCHAR(20) NOT NULL DEFAULT 'android',
        created_at VARCHAR(24) NOT NULL,
        updated_at VARCHAR(24) NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS assistant_runs (
        id              BIGINT PRIMARY KEY AUTO_INCREMENT,
        conversation_id VARCHAR(64) NOT NULL,
        user_id         BIGINT NOT NULL,
        project_id      BIGINT NOT NULL,
        mode            VARCHAR(10) NOT NULL,
        user_text       VARCHAR(1000) NOT NULL,
        interpretation  MEDIUMTEXT NOT NULL,
        result          MEDIUMTEXT NOT NULL,
        created_at      VARCHAR(24) NOT NULL,
        KEY runs_by_conversation (conversation_id, id),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
    )""",
]
TABLES = ["users", "availability", "sessions", "projects", "project_roles", "invitations", "join_requests",
          "tasks", "meetings",
          "notifications", "devices", "assistant_runs"]


@lru_cache(maxsize=512)
def to_mysql(sql: str) -> str:
    """Adapt one statement written for SQLite. Three differences are enough for this app."""
    sql = sql.replace("%", "%%")                      # PyMySQL treats % as its own marker
    sql = sql.replace("?", "%s")                      # value placeholders
    return sql.replace("INSERT OR IGNORE", "INSERT IGNORE")


def _plain(row: dict | None) -> dict | None:
    """SUM() comes back as Decimal in MySQL; the app expects ordinary numbers, as SQLite gives."""
    if row:
        for key, value in row.items():
            if isinstance(value, Decimal):
                row[key] = int(value) if value == value.to_integral_value() else float(value)
    return row


class _Result:
    """What conn.execute() returns: the part of sqlite3's cursor that the app uses."""

    def __init__(self, cursor):
        self._cursor = cursor
        self.rowcount = cursor.rowcount
        self.lastrowid = cursor.lastrowid

    def fetchone(self):
        return _plain(self._cursor.fetchone())

    def fetchall(self):
        return [_plain(row) for row in self._cursor.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())


class MySQLConnection:
    def __init__(self, raw):
        self.raw = raw
        self.in_transaction = False

    def execute(self, sql: str, params=()):
        cursor = self.raw.cursor()
        cursor.execute(to_mysql(sql), tuple(params))
        return _Result(cursor)

    def executemany(self, sql: str, rows) -> None:
        rows = [tuple(r) for r in rows]
        if rows:
            self.raw.cursor().executemany(to_mysql(sql), rows)

    def close(self) -> None:
        """Hand the connection back for the next request instead of closing it (connecting is slow)."""
        try:
            if self.in_transaction:
                self.raw.rollback()
                self.in_transaction = False
            _pool.put_nowait(self.raw)
        except queue.Full:
            self.raw.close()
        except Exception:
            pass


_pool: "queue.LifoQueue" = queue.LifoQueue(maxsize=8)
_pool_lock = threading.Lock()


def _settings_from_url(url: str) -> dict:
    """mysql://user:password@host:3306/database?ssl=true   (ssl_ca=/path/to/ca.pem for a private CA)"""
    parts = urlsplit(url)
    options = {key: values[-1] for key, values in parse_qs(parts.query).items()}
    config = {
        "host": parts.hostname or "localhost", "port": parts.port or 3306,
        "user": unquote(parts.username or "root"), "password": unquote(parts.password or ""),
        "database": parts.path.lstrip("/") or "squadsync",
    }
    if options.get("ssl_ca"):
        # The host's own certificate authority file (Aiven and similar services give you one to download).
        config["ssl"] = ssl.create_default_context(cafile=options["ssl_ca"])
        if options.get("ssl_hostname", "").lower() in ("0", "false", "no"):
            # Still encrypted and still checked against that CA; only the name on the certificate is not
            # compared. For servers whose certificate does not carry their address (a local test server).
            config["ssl"].check_hostname = False
        if options.get("ssl_strict", "").lower() in ("0", "false", "no"):
            # Newer Python versions reject older-style certificates ("Missing Authority Key Identifier").
            # This keeps encryption and the CA check, and drops only that extra strictness.
            config["ssl"].verify_flags &= ~ssl.VERIFY_X509_STRICT
    elif options.get("ssl", "").lower() in ("1", "true", "required"):
        config["ssl"] = ssl.create_default_context()        # verifies the server against public CAs
    return config


def connect() -> MySQLConnection:
    while True:
        try:
            raw = _pool.get_nowait()
        except queue.Empty:
            break
        try:
            raw.ping(reconnect=False)                         # a pooled connection may have timed out
            return MySQLConnection(raw)
        except Exception:
            try:
                raw.close()
            except Exception:
                pass
    raw = pymysql.connect(
        **_settings_from_url(settings.database_url), charset="utf8mb4", autocommit=True,
        cursorclass=pymysql.cursors.DictCursor, connect_timeout=15, read_timeout=30, write_timeout=30,
        # Make UPDATE report rows matched (like SQLite), not only rows whose values changed.
        client_flag=CLIENT.FOUND_ROWS)
    return MySQLConnection(raw)


def keep_alive(minimum: int = 4) -> None:
    """Check every idle connection, drop the ones the server has closed and open new ones up to
    `minimum`. Run regularly in the background (main.py), so a person's request finds a working
    connection waiting instead of paying the few seconds it takes to open one to a hosted database."""
    idle = []
    while True:
        try:
            idle.append(_pool.get_nowait())
        except queue.Empty:
            break
    alive = []
    for raw in idle:
        try:
            raw.ping(reconnect=False)
            alive.append(MySQLConnection(raw))
        except Exception:
            try:
                raw.close()
            except Exception:
                pass
    while len(alive) < minimum:
        alive.append(connect())
    for conn in alive:
        conn.close()                                          # back into the pool


def init_db() -> None:
    conn = connect()
    try:
        for statement in SCHEMA:
            conn.execute(statement)
    finally:
        conn.close()


def begin(conn: MySQLConnection) -> None:
    """Start a write transaction. SQLite lets one writer in at a time; a named lock gives MySQL the
    same behaviour, so the "is the role still free?" checks stay as simple and as safe as before.
    At hackathon scale one writer at a time costs nothing. For heavy traffic, replace this with
    row locks (SELECT ... FOR UPDATE) on the project being changed."""
    # Lock names are shared by the whole server, so the database name is part of it: two copies of
    # the app on one server (say, the live one and a test one) must not wait for each other.
    got = conn.execute("SELECT GET_LOCK(CONCAT('squadsync_write:', DATABASE()), 20) AS got").fetchone()["got"]
    if got != 1:
        raise RuntimeError("The database is busy. Try again.")
    conn.in_transaction = True
    conn.raw.begin()


def end(conn: MySQLConnection, commit: bool) -> None:
    try:
        conn.raw.commit() if commit else conn.raw.rollback()
    finally:
        conn.in_transaction = False
        conn.execute("SELECT RELEASE_LOCK(CONCAT('squadsync_write:', DATABASE()))")


def drop_everything() -> None:
    """Tests only: empty the database so each test starts clean."""
    conn = connect()
    try:
        conn.execute("SET FOREIGN_KEY_CHECKS = 0")
        for table in TABLES:
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.execute("SET FOREIGN_KEY_CHECKS = 1")
    finally:
        conn.close()
