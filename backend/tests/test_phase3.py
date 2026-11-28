"""Phase 3: team QR, join recheck, live sync socket, push devices and delivery marking."""
import json

import pytest
from starlette.websockets import WebSocketDisconnect

from app import push
from app.config import settings

from conftest import finpulse, login


def token_of(headers: dict) -> str:
    return headers["Authorization"].split(" ", 1)[1]


def sent_invitation(client, captain, project, student_email="ananya@squadsync.demo"):
    """Draft for Sunday through the normal path and return the draft (not yet approved)."""
    out = client.post("/api/assistant/message", headers=captain, json={
        "project_id": project["id"], "text": "frontend developer and pitch lead on Sunday 2 to 6 PM"}).json()
    role = next(r for r in out["result"]["roles"] if r["role_name"] == "Frontend developer")
    return client.post("/api/assistant/draft", headers=captain, json={
        "project_id": project["id"], "conversation_id": out["conversation_id"],
        "selections": [{"role_id": role["role_id"], "user_id": role["recommended"]["user_id"]}]}).json()["drafts"][0]


def test_team_qr_is_for_members_only(client):
    aarav, kabir = login(client, "aarav"), login(client, "kabir")
    project = finpulse(client, aarav)
    qr = client.get(f"/api/projects/{project['id']}/qr", headers=aarav).json()
    assert qr["code"] == "FINPULSE-2026" and qr["payload"] == "squadsync://join/FINPULSE-2026"
    assert qr["svg"].startswith("<svg") and qr["open_roles"] == 2
    assert client.get(f"/api/projects/{project['id']}/qr", headers=kabir).status_code == 403


def test_role_filled_after_preview_opened_is_rejected(client):
    aarav, meera, zoya = login(client, "aarav"), login(client, "meera"), login(client, "zoya")
    # Zoya opens the preview and sees the pitch role as available to her...
    preview = client.get("/api/join/FINPULSE-2026", headers=zoya).json()
    pitch = next(r for r in preview["open_roles"] if r["name"] == "Pitch lead")
    assert pitch["eligible"]
    # ...Meera takes it first...
    assert client.post("/api/join/FINPULSE-2026", headers=meera,
                       json={"role_id": pitch["id"], "confirm": True}).status_code == 200
    # ...so Zoya's confirm is refused by the server's recheck, and the roster has one pitch lead.
    late = client.post("/api/join/FINPULSE-2026", headers=zoya, json={"role_id": pitch["id"], "confirm": True})
    assert late.status_code == 409 and "filled" in late.json()["detail"]
    roster = finpulse(client, aarav)["roster"]
    assert [m["name"] for m in roster if m["role"] == "Pitch lead"] == ["Meera Nair"]
    assert [r["name"] for r in client.get("/api/join/FINPULSE-2026", headers=zoya).json()["open_roles"]] == \
           ["Frontend developer"]


def test_live_socket_announces_changes(client):
    aarav, ananya = login(client, "aarav"), login(client, "ananya")
    project = finpulse(client, aarav)
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "auth", "token": token_of(ananya)})
        assert ws.receive_json() == {"type": "ready"}
        draft = sent_invitation(client, aarav, project)                 # the draft step itself is a write
        assert ws.receive_json()["type"] == "changed"
        client.post(f"/api/invitations/{draft['id']}/approve", headers=aarav, json={"confirm": True})
        event = ws.receive_json()
        assert event == {"type": "changed", "reason": f"/api/invitations/{draft['id']}/approve"}
    # The message carries no data: the recipient learns the content through the normal, authorised API.
    assert len(client.get("/api/invitations", headers=ananya).json()) == 1


def test_live_socket_rejects_a_bad_token(client):
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "auth", "token": "not-a-session"})
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 4401


def test_inbox_works_without_firebase(client):
    aarav, ananya = login(client, "aarav"), login(client, "ananya")
    settings.firebase_credentials = ""
    assert client.get("/api/push/status", headers=ananya).json() == {"server_configured": False, "my_devices": 0}
    draft = sent_invitation(client, aarav, finpulse(client, aarav))
    client.post(f"/api/invitations/{draft['id']}/approve", headers=aarav, json={"confirm": True})
    item = client.get("/api/notifications", headers=ananya).json()["items"][0]
    assert item["invitation_id"] == draft["id"] and item["channel"] == "inbox"


@pytest.fixture()
def fake_firebase(tmp_path, monkeypatch):
    """Pretend the server has Firebase credentials and record what would be sent to FCM."""
    cred = tmp_path / "service-account.json"
    cred.write_text(json.dumps({"project_id": "demo", "client_email": "x@demo", "private_key": "unused",
                                "token_uri": "https://example.invalid/token"}))
    monkeypatch.setattr(settings, "firebase_credentials", str(cred))
    calls: list[tuple[str, dict]] = []
    outcome = {"value": "sent"}

    def fake_send(account, device_token, data):
        calls.append((device_token, data))
        return outcome["value"]

    monkeypatch.setattr(push, "send_to_token", fake_send)
    return calls, outcome


def test_push_is_sent_once_and_marked_only_when_fcm_accepts(client, fake_firebase):
    calls, _ = fake_firebase
    aarav, ananya = login(client, "aarav"), login(client, "ananya")
    device = "fcm-token-" + "a" * 40
    assert client.post("/api/devices", headers=ananya, json={"token": device}).json()["push_configured"] is True
    assert client.get("/api/push/status", headers=ananya).json() == {"server_configured": True, "my_devices": 1}

    draft = sent_invitation(client, aarav, finpulse(client, aarav))
    assert calls == []                                                   # drafting pushes nothing
    for _ in range(3):                                                   # approve + two repeats
        client.post(f"/api/invitations/{draft['id']}/approve", headers=aarav, json={"confirm": True})
    assert len(calls) == 1
    assert calls[0][0] == device and calls[0][1]["invitation_id"] == str(draft["id"])
    assert calls[0][1]["type"] == "invitation" and "Aarav Mehta invited you" in calls[0][1]["title"]
    assert client.get("/api/notifications", headers=ananya).json()["items"][0]["channel"] == "push"


def test_failed_push_stays_an_inbox_update_and_dead_tokens_are_removed(client, fake_firebase):
    calls, outcome = fake_firebase
    outcome["value"] = "gone"
    aarav, ananya = login(client, "aarav"), login(client, "ananya")
    client.post("/api/devices", headers=ananya, json={"token": "fcm-token-" + "b" * 40})
    draft = sent_invitation(client, aarav, finpulse(client, aarav))
    client.post(f"/api/invitations/{draft['id']}/approve", headers=aarav, json={"confirm": True})
    assert len(calls) == 1
    item = client.get("/api/notifications", headers=ananya).json()["items"][0]
    assert item["channel"] == "inbox"                                    # never claims a push that failed
    assert client.get("/api/push/status", headers=ananya).json()["my_devices"] == 0


def test_device_moves_to_whoever_signed_in_last_and_can_unregister(client):
    kabir, meera = login(client, "kabir"), login(client, "meera")
    device = {"token": "fcm-token-" + "c" * 40}
    client.post("/api/devices", headers=kabir, json=device)
    client.post("/api/devices", headers=meera, json=device)
    assert client.get("/api/push/status", headers=kabir).json()["my_devices"] == 0
    assert client.get("/api/push/status", headers=meera).json()["my_devices"] == 1
    client.post("/api/devices/unregister", headers=meera, json=device)
    assert client.get("/api/push/status", headers=meera).json()["my_devices"] == 0
    assert client.post("/api/devices", json=device).status_code == 401
