"""Remote push through Firebase Cloud Messaging (HTTP v1 API).

Optional. With FIREBASE_CREDENTIALS unset nothing here runs and the in-app inbox is the only
channel. A notification row is marked channel='push' only after FCM accepted the message for
at least one of the recipient's devices, so the UI never claims a push that was not sent.
"""
import base64
import json
import logging
import os
import sqlite3
import time

import httpx

from .config import settings
from .db import connect, now

log = logging.getLogger("squadsync.push")
_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
_cached = {"token": "", "expires": 0.0}


def configured() -> bool:
    # The path must point at a real file, so a leftover setting never makes the UI claim push is on.
    return bool(settings.firebase_credentials) and os.path.isfile(settings.firebase_credentials)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _access_token(account: dict) -> str:
    """Service-account JWT -> short-lived OAuth token (cached until shortly before it expires)."""
    if _cached["token"] and _cached["expires"] > time.time() + 60:
        return _cached["token"]
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    issued = int(time.time())
    header = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claims = _b64(json.dumps({"iss": account["client_email"], "scope": _SCOPE, "aud": account["token_uri"],
                              "iat": issued, "exp": issued + 3600}).encode())
    key = serialization.load_pem_private_key(account["private_key"].encode(), password=None)
    signature = key.sign(f"{header}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256())
    resp = httpx.post(account["token_uri"], timeout=15, data={
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "assertion": f"{header}.{claims}.{_b64(signature)}"})
    resp.raise_for_status()
    body = resp.json()
    _cached.update(token=body["access_token"], expires=time.time() + body.get("expires_in", 3600))
    return _cached["token"]


def send_to_token(account: dict, device_token: str, data: dict[str, str]) -> str:
    """Returns 'sent', 'gone' (token no longer valid) or 'failed'."""
    resp = httpx.post(
        f"https://fcm.googleapis.com/v1/projects/{account['project_id']}/messages:send", timeout=15,
        headers={"Authorization": f"Bearer {_access_token(account)}"},
        # Data-only message: the app builds the notification itself, so a tap opens the right invitation.
        json={"message": {"token": device_token, "data": data, "android": {"priority": "HIGH"}}})
    if resp.status_code == 200:
        return "sent"
    if resp.status_code in (400, 404) and ("UNREGISTERED" in resp.text or "INVALID_ARGUMENT" in resp.text):
        return "gone"
    log.warning("FCM send failed: %s %s", resp.status_code, resp.text[:200])
    return "failed"


def _push_one(conn: sqlite3.Connection, note: sqlite3.Row, account: dict) -> dict:
    """Send one inbox notification to its owner's phones. Claimed first, so it is tried at most once."""
    result = {"devices": 0, "sent": 0}
    claimed = conn.execute("UPDATE notifications SET push_tried = 1 WHERE id = ? AND push_tried = 0",
                           (note["id"],)).rowcount
    if not claimed:
        return result
    tokens = [r["token"] for r in conn.execute("SELECT token FROM devices WHERE user_id = ?", (note["user_id"],))]
    result["devices"] = len(tokens)
    data = {"type": note["kind"], "title": note["title"], "body": note["body"], "route": note["route"] or "#/inbox",
            "note_id": str(note["id"])}       # lets the phone merge this push with its own inbox-update notice
    if note["invitation_id"]:
        data["invitation_id"] = str(note["invitation_id"])        # older app versions open invitations by id
    for token in tokens:
        try:
            outcome = send_to_token(account, token, data)
        except Exception as exc:              # network trouble must never break the action that caused it
            log.warning("FCM send error: %s", type(exc).__name__)
            outcome = "failed"
        if outcome == "sent":
            result["sent"] += 1
        elif outcome == "gone":
            conn.execute("DELETE FROM devices WHERE token = ?", (token,))
    if result["sent"]:
        mark_pushed(conn, note["id"])
    return result


def _account() -> dict | None:
    try:
        with open(settings.firebase_credentials, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError) as exc:
        log.warning("FIREBASE_CREDENTIALS could not be read: %s", exc)
        return None


def deliver_invitation(invitation_id: int) -> dict:
    """Run after an invitation was approved. Safe to call when push is not configured."""
    result = {"configured": configured(), "devices": 0, "sent": 0}
    if not configured():
        return result
    conn = connect()
    try:
        note = conn.execute("SELECT * FROM notifications WHERE invitation_id = ? AND kind = 'invitation'",
                            (invitation_id,)).fetchone()
        account = _account() if note else None
        if note is None or account is None:
            return result
        return {**result, **_push_one(conn, note, account)}
    finally:
        conn.close()


def deliver_untried() -> int:
    """Push every recent inbox notification that has not been pushed yet (tasks, meetings, reminders).
    Run in the background after a change. Does nothing when push is not configured."""
    if not configured():
        return 0
    conn = connect()
    try:
        account = _account()
        if account is None:
            return 0
        notes = conn.execute("SELECT * FROM notifications WHERE push_tried = 0 AND is_read = 0 "
                             "ORDER BY id DESC LIMIT 100").fetchall()
        return sum(_push_one(conn, note, account)["sent"] for note in notes)
    finally:
        conn.close()


def mark_pushed(conn: sqlite3.Connection, notification_id: int) -> None:
    conn.execute("UPDATE notifications SET channel = 'push' WHERE id = ?", (notification_id,))


def register_device(conn: sqlite3.Connection, user_id: int, token: str, platform: str) -> None:
    # A phone belongs to whoever signed in on it last.
    moved = conn.execute("UPDATE devices SET user_id = ?, updated_at = ? WHERE token = ?",
                         (user_id, now(), token)).rowcount
    if not moved:
        conn.execute("INSERT OR IGNORE INTO devices(user_id, token, platform, created_at, updated_at) "
                     "VALUES (?,?,?,?,?)", (user_id, token, platform, now(), now()))
