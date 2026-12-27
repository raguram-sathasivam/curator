"""Shared test helpers: a scripted fake LLM and fake news sources."""

import copy
import json

from app.sources import Story


def tool_call(i: int, name: str, args: dict) -> dict:
    """A tool call as the LLM API returns it."""
    return {"id": f"call_{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class ScriptedLLM:
    """Returns pre-written replies in order and records every messages list it was sent."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls: list[list[dict]] = []

    async def __call__(self, messages, tools):
        self.calls.append(copy.deepcopy(messages))
        if not self.replies:
            raise AssertionError("the LLM was called more times than scripted")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def make_stories(n: int, **extra) -> list[Story]:
    return [
        Story(source="fake", title=f"Story {i}", url=f"https://example.com/{i}", **extra)
        for i in range(1, n + 1)
    ]


def fake_fetch(stories):
    async def fetch(client):
        return stories

    return fetch
