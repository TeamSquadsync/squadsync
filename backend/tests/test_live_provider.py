"""The live assistant path with Groq, using a scripted stand-in for Groq's HTTP API.

This proves our side: the request format, the tool loop, and that matching still comes from app
code. It does not prove the real service accepts our requests; that needs a real GROQ_API_KEY.
"""
import json

import httpx

from app import groq
from app.config import settings

from conftest import finpulse, login


class FakeGroq:
    """Answers like the chat-completions API: first asks for a tool call, then writes a summary."""

    def __init__(self, tool_args: dict):
        self.tool_args = tool_args
        self.requests: list[dict] = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.requests.append({"url": url, "body": json, "headers": headers})
        if len(self.requests) == 1:
            message = {"role": "assistant", "content": None, "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": "find_team_matches", "arguments": globals()["json"].dumps(self.tool_args)}}]}
        else:
            message = {"role": "assistant", "content": "Ananya for frontend and Meera for pitch on Sunday."}
        return httpx.Response(200, json={"choices": [{"message": message}]})


def test_groq_drives_the_same_tools(client, monkeypatch):
    fake = FakeGroq({"roles": [{"name": "Frontend developer", "required_skills": ["React"]},
                               {"name": "Pitch lead"}],
                     "day": "Sunday", "start_time": "14:00", "end_time": "18:00"})
    monkeypatch.setattr(groq.httpx, "post", fake.post)
    monkeypatch.setattr(settings, "groq_api_key", "test-key")

    meta = client.get("/api/meta").json()["assistant"]
    assert meta["mode"] == "live" and meta["provider"] == "groq" and "Groq" in meta["label"]

    aarav = login(client, "aarav")
    project = finpulse(client, aarav)
    out = client.post("/api/assistant/message", headers=aarav, json={
        "project_id": project["id"], "text": "Find a React developer and someone to pitch on Sunday 2 to 6 PM"}).json()

    # The people and numbers come from our matching code, not from the model's text.
    assert out["mode"] == "live" and out["interpretation"]["window_label"] == "Sunday 2–6 PM"
    picks = {r["role_name"]: r["recommended"]["name"] for r in out["result"]["roles"]}
    assert picks == {"Frontend developer": "Ananya Iyer", "Pitch lead": "Meera Nair"}
    assert out["result"]["partials"][0]["name"] == "Rohan Verma" and out["result"]["partials"][0]["overlap_pct"] == 50
    assert out["narrative"] == "Ananya for frontend and Meera for pitch on Sunday."
    assert [t["tool"] for t in out["tool_calls"]] == ["find_team_matches"]

    # Request format: key in the header only, both tools offered, and no "send" tool exists.
    first, second = fake.requests
    assert first["url"] == groq.API_URL and first["headers"] == {"Authorization": "Bearer test-key"}
    assert "test-key" not in json.dumps(first["body"])
    assert [t["function"]["name"] for t in first["body"]["tools"]] == ["find_team_matches", "draft_invitations"]
    assert all(t["type"] == "function" for t in first["body"]["tools"])
    # The second request carries the tool result back, tied to the call id.
    tool_message = second["body"]["messages"][-1]
    assert tool_message["role"] == "tool" and tool_message["tool_call_id"] == "call_1"
    assert json.loads(tool_message["content"])["roles"][0]["recommended_full_match"]["name"] == "Ananya Iyer"

    # Nothing was drafted or sent by the model.
    assert client.get("/api/invitations?box=sent", headers=aarav).json() == []


def test_groq_failure_is_shown_and_demo_mode_is_offered(client, monkeypatch):
    monkeypatch.setattr(groq.httpx, "post", lambda *a, **k: httpx.Response(
        401, json={"error": {"message": "Invalid API Key"}}))
    monkeypatch.setattr(settings, "groq_api_key", "wrong-key")
    aarav = login(client, "aarav")
    project = finpulse(client, aarav)
    body = {"project_id": project["id"], "text": "frontend developer and pitch lead for Saturday 2 to 6 PM"}

    failed = client.post("/api/assistant/message", headers=aarav, json=body)
    assert failed.status_code == 502
    detail = failed.json()["detail"]
    assert detail["offer_demo"] is True and "Groq returned HTTP 401: Invalid API Key" in detail["message"]
    assert "wrong-key" not in failed.text

    # The same request in demo mode works, explicitly chosen.
    demo = client.post("/api/assistant/message", headers=aarav, json={**body, "force_demo": True}).json()
    assert demo["mode"] == "demo" and demo["result"]["roles"][0]["recommended"]["name"] == "Kabir Malhotra"
