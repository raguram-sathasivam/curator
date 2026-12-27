"""The OpenRouter call: retries, readable errors, and the key never leaking."""

import httpx
import pytest

from app.llm import LLMError, chat

pytestmark = pytest.mark.anyio

KEY = "sk-test-secret"
REPLY = {"choices": [{"message": {"role": "assistant", "content": "hi"}}]}


def client(*responses):
    """Each request gets the next response; an Exception is raised instead of answered."""
    queue = list(responses)
    seen = []

    def handler(request):
        seen.append(request)
        r = queue.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), seen


async def test_sends_key_model_messages_and_tools():
    http, seen = client(httpx.Response(200, json=REPLY))
    async with http:
        message = await chat(http, KEY, "some/model", [{"role": "user", "content": "q"}], [{"type": "function"}])
    assert message["content"] == "hi"
    assert seen[0].headers["authorization"] == f"Bearer {KEY}"
    body = seen[0].read().decode()
    assert '"model":"some/model"' in body and '"tools"' in body


async def test_retries_once_on_rate_limit():
    http, seen = client(httpx.Response(429), httpx.Response(200, json=REPLY))
    async with http:
        assert (await chat(http, KEY, "m", [], []))["content"] == "hi"
    assert len(seen) == 2


async def test_gives_up_after_the_retry():
    http, seen = client(httpx.Response(503), httpx.Response(503))
    async with http:
        with pytest.raises(LLMError, match="server problem"):
            await chat(http, KEY, "m", [], [])
    assert len(seen) == 2


async def test_network_error_is_retried_then_reported():
    http, _ = client(httpx.ConnectError("down"), httpx.ConnectError("down"))
    async with http:
        with pytest.raises(LLMError, match="Could not reach OpenRouter"):
            await chat(http, KEY, "m", [], [])


@pytest.mark.parametrize(
    ("status", "expected"),
    [(401, "rejected the API key"), (402, "no credits"), (400, "Check DEFAULT_MODEL")],
)
async def test_errors_say_what_to_do_and_never_include_the_key(status, expected):
    http, _ = client(httpx.Response(status, text="details from openrouter"))
    async with http:
        with pytest.raises(LLMError) as err:
            await chat(http, KEY, "m", [], [])
    assert expected in str(err.value)
    assert KEY not in str(err.value)


async def test_error_inside_a_200_reply():
    http, _ = client(httpx.Response(200, json={"error": {"message": "model does not support tools"}}))
    async with http:
        with pytest.raises(LLMError, match="does not support tools"):
            await chat(http, KEY, "m", [], [])
