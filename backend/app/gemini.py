"""Smallest possible Gemini client: one tool-calling loop over the REST API.

To swap providers, replace run_tool_loop() with a function of the same shape:
(system text, user text, tool declarations, execute(name, args) -> dict) -> final text.
"""
import httpx

from .config import settings

API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class ProviderError(Exception):
    """Anything that went wrong talking to the live model. Shown to the user as-is."""


def run_tool_loop(system: str, user_text: str, tools: list[dict], execute, max_steps: int = 5) -> str:
    contents = [{"role": "user", "parts": [{"text": user_text}]}]
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "tools": [{"functionDeclarations": tools}],
        "contents": contents,
        "generationConfig": {"temperature": 0.2},
    }
    for _ in range(max_steps):
        try:
            resp = httpx.post(API_URL.format(model=settings.gemini_model), json=body, timeout=40,
                              headers={"x-goog-api-key": settings.gemini_api_key})
        except httpx.HTTPError as exc:
            raise ProviderError(f"Could not reach Gemini: {type(exc).__name__}") from exc
        if resp.status_code != 200:
            try:
                detail = resp.json()["error"]["message"]
            except Exception:
                detail = resp.text[:200]
            raise ProviderError(f"Gemini returned HTTP {resp.status_code}: {detail}")

        candidates = resp.json().get("candidates") or []
        if not candidates:
            raise ProviderError("Gemini returned no answer (the request may have been blocked).")
        content = candidates[0].get("content") or {}
        parts = content.get("parts") or []
        calls = [p["functionCall"] for p in parts if "functionCall" in p]
        if not calls:
            return "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()

        # Echo the model turn back unchanged (keeps any thought signatures), then answer each call.
        contents.append(content)
        answers = []
        for call in calls:
            answer = {"name": call["name"], "response": execute(call["name"], call.get("args") or {})}
            if "id" in call:
                answer["id"] = call["id"]
            answers.append({"functionResponse": answer})
        contents.append({"role": "user", "parts": answers})
    raise ProviderError("Gemini kept calling tools without finishing. Try rephrasing, or use demo mode.")
