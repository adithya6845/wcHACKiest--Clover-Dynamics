"""A tiny OpenAI-compatible chat client built on ``urllib``.

Using the standard library keeps the hook fast to install (no dependencies) and
means the same code works with OpenAI, Azure-style gateways and any
OpenAI-compatible proxy.  Every failure raises :class:`LLMError` so callers can
silently fall back to the heuristic classifier.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request


class LLMError(RuntimeError):
    """Raised for any LLM transport, HTTP or parsing problem."""


def api_base() -> str:
    base = (
        os.environ.get("OPENAI_BASE_URL")
        or os.environ.get("OPENAI_API_BASE")
        or "https://api.openai.com/v1"
    )
    return base.rstrip("/")


def api_key() -> str:
    return os.environ.get("OPENAI_API_KEY", "").strip()


def available() -> bool:
    return bool(api_key())


def _post(payload: dict, timeout: float) -> dict:
    request = urllib.request.Request(
        f"{api_base()}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key()}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        raise LLMError(f"HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LLMError(f"network error: {exc}") from exc
    except json.JSONDecodeError as exc:  # pragma: no cover - malformed gateway
        raise LLMError("invalid JSON response") from exc


def chat_json(
    system: str,
    user: str,
    model: str,
    timeout: float = 90.0,
    max_tokens: int = 1500,
    temperature: float = 0.2,
) -> dict:
    """Ask the model for a JSON object and return it as a dict."""
    if not available():
        raise LLMError("OPENAI_API_KEY is not set")

    payload: dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
    }
    try:
        data = _post(payload, timeout)
    except LLMError as exc:
        # Some OpenAI-compatible gateways reject response_format; retry plain.
        if "HTTP 400" not in str(exc) and "HTTP 422" not in str(exc):
            raise
        payload.pop("response_format", None)
        data = _post(payload, timeout)

    try:
        choice = data["choices"][0]
        content = choice["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError(f"unexpected response shape: {str(data)[:300]}") from exc
    if not content:
        reason = choice.get("finish_reason", "unknown") if isinstance(choice, dict) else "unknown"
        raise LLMError(f"empty completion (finish_reason={reason}); try a larger max_tokens")
    return _parse_json(content)


def _parse_json(content: str) -> dict:
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise LLMError(f"model did not return JSON: {content[:200]}")
    try:
        parsed = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise LLMError(f"invalid JSON from model: {exc}") from exc
    if not isinstance(parsed, dict):
        raise LLMError("model returned JSON that is not an object")
    return parsed
