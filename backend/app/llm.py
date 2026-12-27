"""One function: send the whole conversation to OpenRouter, return the model's reply.

The API key is passed in by the caller and only ever goes into the
Authorization header. It is never logged or put into an event.
"""

import httpx

from app.limits import LLM_TIMEOUT_SECONDS

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"


class LLMError(Exception):
    """The LLM call failed. The run can't continue without the LLM, so it ends."""


async def chat(
    http: httpx.AsyncClient,
    api_key: str,
    model: str,
    messages: list[dict],
    tools: list[dict],
) -> dict:
    """POST one chat completion with tool schemas. Returns the assistant message dict."""
    try:
        resp = await http.post(
            OPENROUTER_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            json={"model": model, "messages": messages, "tools": tools},
            timeout=LLM_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as e:
        raise LLMError(f"Could not reach OpenRouter ({type(e).__name__}).") from e

    if resp.status_code != 200:
        raise LLMError(f"OpenRouter answered HTTP {resp.status_code}: {resp.text[:300]}")

    try:
        data = resp.json()
    except ValueError as e:
        raise LLMError(f"OpenRouter sent a reply that isn't JSON: {resp.text[:300]}") from e
    if "error" in data:  # OpenRouter sometimes reports errors with HTTP 200
        raise LLMError(f"OpenRouter error: {data['error'].get('message', data['error'])}")
    try:
        return data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as e:
        raise LLMError(f"Unexpected reply shape from OpenRouter: {resp.text[:300]}") from e
