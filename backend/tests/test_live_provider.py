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


def test_groq_drafts_straight_from_the_proposal_on_screen(client, monkeypatch):
    aarav, ananya = login(client, "aarav"), login(client, "ananya")
    project = finpulse(client, aarav)
    # A Sunday proposal is already on screen (made here in demo mode, so no model is involved yet).
    shown = client.post("/api/assistant/message", headers=aarav, json={
        "project_id": project["id"], "text": "frontend developer and pitch lead on Sunday 2 to 6 PM"}).json()
    ananya_id = shown["result"]["roles"][0]["recommended"]["user_id"]

    class DraftingGroq(FakeGroq):
        def post(self, url, json=None, headers=None, timeout=None):
            self.requests.append({"url": url, "body": json, "headers": headers})
            if len(self.requests) == 1:
                call = {"id": "call_9", "type": "function", "function": {
                    "name": "draft_invitations", "arguments": globals()["json"].dumps(self.tool_args)}}
                return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "tool_calls": [call]}}]})
            return httpx.Response(200, json={"choices": [{"message": {"content": "Draft ready for your review."}}]})

    fake = DraftingGroq({"candidates": [{"user_id": ananya_id, "role_name": "Frontend developer"}]})
    monkeypatch.setattr(groq.httpx, "post", fake.post)
    monkeypatch.setattr(settings, "groq_api_key", "test-key")
    out = client.post("/api/assistant/message", headers=aarav, json={
        "project_id": project["id"], "text": "Draft an invitation for Ananya",
        "conversation_id": shown["conversation_id"]}).json()

    # The model was told what is on screen, including the Sunday window and the candidates' ids.
    context = fake.requests[0]["body"]["messages"][1]["content"]
    sent_context = json.loads(context.split("\n")[1])["current_request"]
    assert sent_context["window"] == "Sunday 2\u20136 PM"
    assert {"user_id": ananya_id, "name": "Ananya Iyer"} in sent_context["roles"][0]["full_matches"]
    # One draft for Sunday, the proposal stays on screen, and it is not treated as a question.
    assert [t["tool"] for t in out["tool_calls"]] == ["draft_invitations"]
    assert len(out["drafts"]["drafts"]) == 1 and out["drafts"]["drafts"][0]["window"]["label"] == "Sunday 2–6 PM"
    assert out["question"] is None and out["result"]["window"]["label"] == "Sunday 2–6 PM"
    assert out["narrative"] == "Draft ready for your review."
    # Still nothing for the recipient.
    assert client.get("/api/notifications", headers=ananya).json()["items"] == []


def test_groq_rate_limit_is_retried_once_then_reported_plainly(client, monkeypatch):
    monkeypatch.setattr(settings, "groq_api_key", "test-key")
    monkeypatch.setattr(groq.time, "sleep", lambda seconds: None)
    aarav = login(client, "aarav")
    body = {"project_id": finpulse(client, aarav)["id"], "text": "who can pitch?"}
    limited = {"error": {"message": "Rate limit reached in organization `org_secret123` on tokens per minute. "
                                    "Please try again in 4.2s."}}

    # Short wait: retried for the user, who just gets the answer.
    answers = [httpx.Response(429, json=limited), httpx.Response(200, json={"choices": [{"message": {"content": "Which day?"}}]})]
    monkeypatch.setattr(groq.httpx, "post", lambda *a, **k: answers.pop(0))
    ok = client.post("/api/assistant/message", headers=aarav, json=body)
    assert ok.status_code == 200 and ok.json()["question"] == "Which day?" and answers == []

    # Still limited after the retry: a plain message, demo mode offered, no account details leaked.
    monkeypatch.setattr(groq.httpx, "post", lambda *a, **k: httpx.Response(429, json=limited))
    failed = client.post("/api/assistant/message", headers=aarav, json=body)
    assert failed.status_code == 502 and failed.json()["detail"]["offer_demo"] is True
    assert "rate limit" in failed.json()["detail"]["message"] and "org_secret123" not in failed.text
