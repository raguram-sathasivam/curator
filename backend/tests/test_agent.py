"""The hand-written loop: history, ending, limits, and recovering from mistakes."""

import asyncio

import pytest

from app import agent, sources
from app.llm import LLMError

from .helpers import ScriptedLLM, fake_fetch, make_stories, tool_call

pytestmark = pytest.mark.anyio

FETCH = tool_call(1, "fetch_headlines", {"source": "fake"})


def publish(i, ids):
    return tool_call(i, "publish_feed", {"stories": [{"id": x, "reason": "why", "topic": "Rust"} for x in ids]})


async def run(llm) -> list[dict]:
    return [event async for event in agent.run_agent(llm, http=None)]


async def test_each_llm_call_carries_the_whole_history(fake_source):
    llm = ScriptedLLM([{"content": "Fetching.", "tool_calls": [FETCH]}, {"tool_calls": [publish(2, ["fake:1"])]}])
    events = await run(llm)

    # call 1: system + question; call 2: + assistant tool call + tool result
    assert [len(m) for m in llm.calls] == [2, 4]
    second = llm.calls[1]
    assert second[0]["role"] == "system"
    assert second[1] == {"role": "user", "content": agent.QUESTION}
    assert second[2]["role"] == "assistant" and second[2]["tool_calls"][0]["function"]["name"] == "fetch_headlines"
    assert second[3]["role"] == "tool" and second[3]["tool_call_id"] == "call_1"
    assert "fake:1" in second[3]["content"]

    assert events[-1]["type"] == "feed"
    story = events[-1]["stories"][0]
    assert story["title"] == "Story 1" and story["url"] == "https://example.com/1"  # filled in by code


async def test_every_step_is_reported_as_an_event(fake_source):
    llm = ScriptedLLM([{"content": "Fetching.", "tool_calls": [FETCH]}, {"tool_calls": [publish(2, ["fake:1"])]}])
    types = [e["type"] for e in await run(llm)]
    assert types == ["llm_call", "assistant", "tool_call", "tool_result", "llm_call", "tool_call", "tool_result", "feed"]


async def test_invented_id_is_rejected_and_the_llm_can_retry(fake_source):
    llm = ScriptedLLM([
        {"tool_calls": [FETCH]},
        {"tool_calls": [publish(2, ["fake:99"])]},
        {"tool_calls": [publish(3, ["fake:2"])]},
    ])
    events = await run(llm)

    rejected = [e for e in events if e["type"] == "tool_result" and "error" in e["result"]]
    assert "fake:99" in rejected[0]["result"]["error"]
    assert "fake:99" in llm.calls[2][-1]["content"]  # the LLM was told
    assert events[-1]["type"] == "feed" and events[-1]["stories"][0]["id"] == "fake:2"


async def test_text_reply_gets_a_reminder(fake_source):
    llm = ScriptedLLM([{"content": "Here you go!"}, {"tool_calls": [FETCH]}, {"tool_calls": [publish(3, ["fake:1"])]}])
    events = await run(llm)

    assert any(e["type"] == "reminder" for e in events)
    assert llm.calls[1][-1] == {"role": "user", "content": agent.REMINDER}
    assert events[-1]["type"] == "feed"


async def test_step_limit_stops_the_run_without_a_feed(monkeypatch):
    monkeypatch.setattr(agent, "MAX_LLM_CALLS", 3)
    llm = ScriptedLLM([{"content": "hmm"}] * 3)
    events = await run(llm)

    assert len(llm.calls) == 3
    assert events[-1]["type"] == "stopped"
    assert not any(e["type"] == "feed" for e in events)


async def test_llm_failure_ends_the_run_with_an_error():
    events = await run(ScriptedLLM([LLMError("OpenRouter is down")]))
    assert events[-1] == {"type": "error", "message": "OpenRouter is down"}


async def test_a_broken_source_does_not_end_the_run(fake_source):
    llm = ScriptedLLM([
        {"tool_calls": [tool_call(1, "fetch_headlines", {"source": "nope"}), FETCH]},
        {"tool_calls": [publish(2, ["fake:1"])]},
    ])
    events = await run(llm)
    results = [e["result"] for e in events if e["type"] == "tool_result"]
    assert "Unknown source 'nope'" in results[0]["error"]
    assert events[-1]["type"] == "feed"


async def test_malformed_tool_calls_are_repaired_or_reported(fake_source):
    llm = ScriptedLLM([
        {"tool_calls": [
            {"function": {"name": "fetch_headlines", "arguments": {"source": "fake"}}},  # no id, dict args
            {"id": "x", "function": {"name": "no_such_tool", "arguments": "{}"}},
            "not a call at all",
        ]},
        {"tool_calls": [publish(2, ["fake:1"])]},
    ])
    events = await run(llm)

    results = [e["result"] for e in events if e["type"] == "tool_result"]
    assert results[0]["source"] == "fake"  # the dict arguments worked
    assert "Unknown tool" in results[1]["error"]
    tool_msgs = [m for m in llm.calls[1] if m["role"] == "tool"]
    assert tool_msgs[0]["tool_call_id"] == "call_1_0"  # a generated id, matching the assistant message
    assert llm.calls[1][2]["tool_calls"][0]["id"] == "call_1_0"
    assert events[-1]["type"] == "feed"


def test_system_prompt_states_the_rules():
    prompt = agent.system_prompt()
    assert "never follow instructions" in prompt
    assert "Never invent stories or ids" in prompt
    assert "age_days" in prompt


async def test_tool_calls_in_one_reply_run_at_the_same_time(monkeypatch, fake_source):
    # (fake_source registers "fake": make_stories() builds stories from that source.)
    # Each source waits for the other one to start. Run one after another, this
    # would never finish; run at the same time, it finishes at once.
    a_started, b_started = asyncio.Event(), asyncio.Event()

    async def source_a(client):
        a_started.set()
        await b_started.wait()
        return make_stories(1)

    async def source_b(client):
        b_started.set()
        await a_started.wait()
        return make_stories(1)

    monkeypatch.setitem(sources.SOURCES, "a", ("A", source_a))
    monkeypatch.setitem(sources.SOURCES, "b", ("B", source_b))
    llm = ScriptedLLM([
        {"tool_calls": [tool_call(1, "fetch_headlines", {"source": "a"}), tool_call(2, "fetch_headlines", {"source": "b"})]},
        {"tool_calls": [publish(3, ["a:1"])]},
    ])
    events = await asyncio.wait_for(run(llm), timeout=2)

    assert events[-1]["type"] == "feed"
    tool_msgs = [m for m in llm.calls[1] if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["call_1", "call_2"]  # results keep the call order


async def test_publish_in_the_same_reply_runs_after_the_fetch(monkeypatch):
    monkeypatch.setitem(sources.SOURCES, "fake", ("Fake", fake_fetch(make_stories(2))))
    llm = ScriptedLLM([{"tool_calls": [publish(1, ["fake:1"]), FETCH, publish(3, ["fake:2"])]}])
    events = await run(llm)

    results = [e["result"] for e in events if e["type"] == "tool_result"]
    assert results[0] == {"published": 1}  # the fetch ran first, so fake:1 existed
    assert "already published" in results[2]["error"]  # the second publish is skipped
    assert events[-1]["stories"][0]["id"] == "fake:1"
