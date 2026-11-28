"""Groq client: the same tool-calling loop as gemini.py, over Groq's OpenAI-style chat API.

Same shape as gemini.run_tool_loop, so assistant.py can use either:
(system text, user text, tool declarations, execute(name, args) -> dict) -> final text.
"""
import json
import re
import time

import httpx

from .config import settings
from .gemini import ProviderError

API_URL = "https://api.groq.com/openai/v1/chat/completions"


def run_tool_loop(system: str, user_text: str, tools: list[dict], execute, max_steps: int = 5) -> str:
    messages: list[dict] = [{"role": "system", "content": system}, {"role": "user", "content": user_text}]
    body = {
        "model": settings.groq_model,
        "messages": messages,
        # Our tool declarations are plain JSON Schema, which is what this API expects.
        "tools": [{"type": "function", "function": tool} for tool in tools],
        "tool_choice": "auto",
        "temperature": 0.2,
    }
    if settings.groq_model.startswith("openai/gpt-oss"):
        # These models "think" before answering and the thinking counts against the free tier's
        # tokens-per-minute limit. Our task is simple, so ask for the least.
        body["reasoning_effort"] = "low"
    for _ in range(max_steps):
        resp = _post(body)
        if resp.status_code == 429:
            # Free-tier rate limit. Groq says how long to wait; a short wait is retried once for the user.
            wait = _retry_seconds(resp)
            if wait is not None and wait <= 15:
                time.sleep(wait + 0.5)
                resp = _post(body)
            if resp.status_code == 429:
                again = _retry_seconds(resp)
                raise ProviderError("Groq's free-tier rate limit was reached. "
                                    + (f"Try again in about {int(again) + 1} seconds" if again else "Try again in a minute")
                                    + ", or use demo mode.")
        if resp.status_code != 200:
            try:
                detail = resp.json()["error"]["message"]
            except Exception:
                detail = resp.text[:200]
            raise ProviderError(f"Groq returned HTTP {resp.status_code}: {detail}")

        choices = resp.json().get("choices") or []
        if not choices:
            raise ProviderError("Groq returned no answer.")
        message = choices[0].get("message") or {}
        calls = message.get("tool_calls") or []
        if not calls:
            return (message.get("content") or "").strip()

        # Keep the model's turn, then answer each tool call by its id.
        messages.append({"role": "assistant", "content": message.get("content") or "", "tool_calls": calls})
        for call in calls:
            function = call.get("function") or {}
            try:
                args = json.loads(function.get("arguments") or "{}")
            except ValueError:
                args = {}
            result = execute(function.get("name", ""), args if isinstance(args, dict) else {})
            messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": json.dumps(result)})
    raise ProviderError("Groq kept calling tools without finishing. Try rephrasing, or use demo mode.")


def _post(body: dict) -> httpx.Response:
    try:
        return httpx.post(API_URL, json=body, timeout=40,
                          headers={"Authorization": f"Bearer {settings.groq_api_key}"})
    except httpx.HTTPError as exc:
        raise ProviderError(f"Could not reach Groq: {type(exc).__name__}") from exc


def _retry_seconds(resp: httpx.Response) -> float | None:
    """How long Groq asks us to wait, from the retry-after header or the error text."""
    header = resp.headers.get("retry-after")
    if header:
        try:
            return float(header)
        except ValueError:
            pass
    found = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", resp.text)
    return (int(found[1] or 0) * 60 + float(found[2])) if found else None
