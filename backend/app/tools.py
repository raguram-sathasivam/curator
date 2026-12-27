"""Tools the agent can call.

Each tool returns plain JSON-able data for the LLM, or raises ToolError
with a message that says what went wrong and what to try next.
run_tool() is the single entry point the agent loop uses; it always
returns a dict, so a broken tool call never ends the run.
"""

import inspect
import json

import httpx

from app.limits import (
    MAX_FEED_STORIES,
    MAX_HEADLINES_PER_SOURCE,
    MAX_REASON_CHARS,
    MAX_TITLE_CHARS,
)
from app.sources import SOURCES, Story


class ToolError(Exception):
    """A failure the LLM should read and react to. Never ends the run."""


class RunState:
    """Memory for one run.

    stories: maps ids like "hn:3" to the real Story. The LLM refers to
             stories by id only; publish_feed rejects ids not in here,
             so the LLM can't invent a story.
    feed:    set by publish_feed when it succeeds; that ends the run.
    """

    def __init__(self) -> None:
        self.stories: dict[str, Story] = {}
        self.feed: list[dict] | None = None


# --- Tool implementations ----------------------------------------------------


async def fetch_headlines(state: RunState, http: httpx.AsyncClient, source: str) -> dict:
    """Fetch recent headlines from one source and give each an id."""
    if source not in SOURCES:
        raise ToolError(
            f"Unknown source '{source}'. Valid sources: {', '.join(SOURCES)}."
        )
    _name, fetch = SOURCES[source]

    try:
        stories = await fetch(http)
    except httpx.HTTPStatusError as e:
        raise ToolError(
            f"Source '{source}' answered HTTP {e.response.status_code}. "
            "Skip it and continue with the other sources."
        ) from e
    except httpx.HTTPError as e:
        raise ToolError(
            f"Could not reach source '{source}' ({type(e).__name__}). "
            "Skip it and continue with the other sources."
        ) from e
    except ValueError as e:  # malformed JSON / unexpected shape
        raise ToolError(
            f"Source '{source}' returned data that could not be parsed. "
            "Skip it and continue with the other sources."
        ) from e

    headlines = []
    for n, story in enumerate(stories[:MAX_HEADLINES_PER_SOURCE], start=1):
        story_id = f"{source}:{n}"
        state.stories[story_id] = story
        headlines.append(
            {
                "id": story_id,
                "title": story.title[:MAX_TITLE_CHARS],
                "points": story.points,
                "comments": story.comments,
            }
        )
    return {"source": source, "headlines": headlines}


async def publish_feed(state: RunState, http: httpx.AsyncClient, stories: list) -> dict:
    """Check the chosen ids, fill in titles and links from RunState, and end the run."""
    if not isinstance(stories, list) or not stories:
        raise ToolError(
            "'stories' must be a non-empty list of objects like "
            '{"id": "hn:3", "reason": "..."}.'
        )
    if len(stories) > MAX_FEED_STORIES:
        raise ToolError(
            f"Too many stories ({len(stories)}). Pick at most {MAX_FEED_STORIES} "
            "and call publish_feed again."
        )

    feed, unknown, seen = [], [], set()
    for item in stories:
        if not isinstance(item, dict):
            raise ToolError('Each story must be an object with "id" and "reason".')
        story_id = str(item.get("id", "")).strip()
        reason = str(item.get("reason", "")).strip()
        if story_id not in state.stories:
            unknown.append(story_id or "(empty)")
            continue
        if story_id in seen:  # ignore duplicates
            continue
        if not reason:
            raise ToolError(
                f"Story {story_id} has no reason. Give every story a one-line "
                "reason and call publish_feed again."
            )
        seen.add(story_id)
        story = state.stories[story_id]
        feed.append(
            {
                "id": story_id,
                "title": story.title,
                "url": story.url,
                "source": SOURCES[story.source][0],
                "reason": reason[:MAX_REASON_CHARS],
            }
        )

    if unknown:
        raise ToolError(
            f"Unknown story ids: {', '.join(unknown)}. Use only ids returned by "
            "fetch_headlines in this run, then call publish_feed again."
        )

    state.feed = feed
    return {"published": len(feed)}


# --- Schemas the LLM sees (OpenAI/OpenRouter tool format) ---------------------

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "fetch_headlines",
            "description": (
                "Fetch today's top headlines from one news source. Each headline has "
                "an id (like 'hn:3') that you must use to refer to it later."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {
                        "type": "string",
                        "enum": list(SOURCES),
                        "description": "Which source to read. "
                        + ", ".join(f"'{k}' = {name}" for k, (name, _) in SOURCES.items()),
                    }
                },
                "required": ["source"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "publish_feed",
            "description": (
                "Publish the final feed and end the run. Call it once, at the end, "
                f"with up to {MAX_FEED_STORIES} stories chosen from fetched headlines, "
                "most important first."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "stories": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": MAX_FEED_STORIES,
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {
                                    "type": "string",
                                    "description": "A story id exactly as returned by fetch_headlines, e.g. 'hn:3'.",
                                },
                                "reason": {
                                    "type": "string",
                                    "description": "One short line on why this user would care.",
                                },
                            },
                            "required": ["id", "reason"],
                            "additionalProperties": False,
                        },
                    }
                },
                "required": ["stories"],
                "additionalProperties": False,
            },
        },
    },
]

TOOLS = {
    "fetch_headlines": fetch_headlines,
    "publish_feed": publish_feed,
}


async def run_tool(state: RunState, http: httpx.AsyncClient, name: str, raw_args: str) -> dict:
    """Run one tool call from the LLM. Always returns a dict: the result or {"error": ...}."""
    tool = TOOLS.get(name)
    if tool is None:
        return {"error": f"Unknown tool '{name}'. Available tools: {', '.join(TOOLS)}."}

    try:
        args = json.loads(raw_args or "{}")
        if not isinstance(args, dict):
            raise ValueError
    except ValueError:
        return {
            "error": f"Arguments for {name} were not a JSON object. "
            "Send arguments as a JSON object matching the tool schema."
        }

    try:
        inspect.signature(tool).bind(state, http, **args)
    except TypeError:
        return {
            "error": f"Wrong argument names for {name}: got {sorted(args)}. "
            "Check the tool schema and call it again."
        }

    try:
        return await tool(state, http, **args)
    except ToolError as e:
        return {"error": str(e)}
