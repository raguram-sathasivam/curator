"""The HTTP endpoints the side panel uses, called in-process (no server, no network)."""

import json

import httpx
import pytest

from app import main, storage
from app.llm import LLMError

from .helpers import ScriptedLLM, tool_call

pytestmark = pytest.mark.anyio


@pytest.fixture
async def api():
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def events_of(response) -> list[dict]:
    return [json.loads(line) for line in response.text.splitlines()]


async def test_health(api):
    assert (await api.get("/health")).json() == {"status": "ok"}


async def test_feedback_saves_and_validates(api):
    ok = await api.post("/feedback", json={"topic": "Rust", "liked": True})
    assert ok.json() == {"saved": "Rust", "liked": True}
    bad = await api.post("/feedback", json={"topic": " ", "liked": True})
    assert bad.status_code == 400 and "non-empty" in bad.json()["detail"]


async def test_latest_is_empty_at_first(api):
    assert (await api.get("/latest")).json() == {"run": None, "votes": {}}


async def test_run_without_a_key_explains_what_to_do(api, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    events = events_of(await api.post("/run"))
    assert events == [{"type": "error", "message": "OPENROUTER_API_KEY is not set. Add it to .env and restart docker compose."}]


def fake_chat(llm):
    async def chat(http, api_key, model, messages, tools):
        return await llm(messages, tools)

    return chat


async def test_successful_run_is_saved_and_shown_by_latest(api, monkeypatch, fake_source):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    llm = ScriptedLLM([
        {"tool_calls": [tool_call(1, "fetch_headlines", {"source": "fake"})]},
        {"tool_calls": [tool_call(2, "publish_feed", {"stories": [{"id": "fake:1", "reason": "r", "topic": "Rust"}]})]},
    ])
    monkeypatch.setattr(main, "chat", fake_chat(llm))

    events = events_of(await api.post("/run"))
    assert events[0]["type"] == "start" and events[-1]["type"] == "feed"
    assert "test-key" not in json.dumps(events)  # the key never reaches the panel

    latest = (await api.get("/latest")).json()
    assert latest["run"]["events"] == events


async def test_failed_run_keeps_the_previous_one(api, monkeypatch):
    storage.save_last_run([{"type": "feed", "stories": []}])
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")

    async def failing_chat(http, api_key, model, messages, tools):
        raise LLMError("boom")

    monkeypatch.setattr(main, "chat", failing_chat)
    events = events_of(await api.post("/run"))
    assert events[-1] == {"type": "error", "message": "boom"}
    assert storage.load_last_run()["events"] == [{"type": "feed", "stories": []}]


async def test_unexpected_crash_ends_with_an_error_event(api, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")

    async def crashing_chat(http, api_key, model, messages, tools):
        raise RuntimeError("bug")

    monkeypatch.setattr(main, "chat", crashing_chat)
    events = events_of(await api.post("/run"))
    assert events[-1]["type"] == "error" and "unexpected error" in events[-1]["message"]
