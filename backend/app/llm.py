"""One function: send the whole conversation to OpenRouter, return the model's reply.

The API key is passed in by the caller and only ever goes into the
Authorization header. It is never logged, put into an event, or included
in an error message.
"""

import asyncio

import httpx

from app.limits import LLM_RETRY_DELAY_SECONDS, LLM_TIMEOUT_SECONDS

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"

# Worth one retry: rate limits and temporary server problems.
RETRY_STATUSES = {429, 500, 502, 503, 504}


class LLMError(Exception):
    """The LLM call failed. The run can't continue without the LLM, so it ends."""


def describe_status(resp: httpx.Response) -> str:
    """Turn an HTTP error from OpenRouter into a message that says what to do."""
    code = resp.status_code
    if code == 401:
        return ("OpenRouter rejected the API key (HTTP 401). Check OPENROUTER_API_KEY "
                "in .env, then restart docker compose.")
    if code == 402:
        return "OpenRouter says the account has no credits left (HTTP 402)."
    if code == 429:
        return "OpenRouter is rate-limiting requests (HTTP 429). Wait a minute and try again."
    if code >= 500:
        return f"OpenRouter had a server problem (HTTP {code}). Try again in a moment."
    # 400/404 etc.: the body usually explains it (e.g. unknown model, no tool support).
    return f"OpenRouter answered HTTP {code}: {resp.text[:300]}. Check DEFAULT_MODEL in .env."


async def chat(
    http: httpx.AsyncClient,
    api_key: str,
    model: str,
    messages: list[dict],
    tools: list[dict],
) -> dict:
    """POST one chat completion with tool schemas. Returns the assistant message dict."""
    for attempt in (1, 2):
        try:
            resp = await http.post(
                OPENROUTER_URL,
                headers={"Authorization": f"Bearer {api_key}"},
                json={"model": model, "messages": messages, "tools": tools},
                timeout=LLM_TIMEOUT_SECONDS,
            )
        except httpx.HTTPError as e:
            if attempt == 1:
                await asyncio.sleep(LLM_RETRY_DELAY_SECONDS)
                continue
            raise LLMError(f"Could not reach OpenRouter ({type(e).__name__}). "
                           "Check your internet connection.") from e
        if resp.status_code in RETRY_STATUSES and attempt == 1:
            await asyncio.sleep(LLM_RETRY_DELAY_SECONDS)
            continue
        break

    if resp.status_code != 200:
        raise LLMError(describe_status(resp))

    try:
        data = resp.json()
    except ValueError as e:
        raise LLMError(f"OpenRouter sent a reply that isn't JSON: {resp.text[:300]}") from e
    if "error" in data:  # OpenRouter sometimes reports errors with HTTP 200
        error = data["error"]
        message = error.get("message", error) if isinstance(error, dict) else error
        raise LLMError(f"OpenRouter error: {message}")
    try:
        return data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as e:
        raise LLMError(f"Unexpected reply shape from OpenRouter: {resp.text[:300]}") from e
