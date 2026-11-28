"""One place that writes inbox notifications.

Every notification carries a `route`: the screen the app opens when the notification is tapped.
"""
import sqlite3

from .db import now


def notify(conn: sqlite3.Connection, user_id: int, kind: str, title: str, body: str, *,
           invitation_id: int | None = None, project_id: int | None = None,
           meeting_id: int | None = None, route: str | None = None) -> None:
    if route is None:
        route = (f"#/invitation/{invitation_id}" if invitation_id
                 else f"#/project/{project_id}" if project_id else "#/inbox")
    # INSERT OR IGNORE + the unique indexes: the same event can never land in an inbox twice
    # (one notification per invitation event, one per meeting event, per user).
    conn.execute(
        "INSERT OR IGNORE INTO notifications(user_id, kind, title, body, invitation_id, project_id, meeting_id, "
        "route, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (user_id, kind, title, body, invitation_id, project_id, meeting_id, route, now()))
