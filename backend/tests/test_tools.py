"""Each tool: its checks, its limits and its error messages."""

from datetime import date, timedelta

import httpx
import pytest

from app import limits, sources, tools
from app.article import ArticleError
from app.sources import Story
from app.tools import RunState, ToolError, run_tool

from .helpers import fake_fetch, make_stories

pytestmark = pytest.mark.anyio


async def call(state, name, raw_args):
    return await run_tool(state, None, name, raw_args)


# --- run_tool: the single entry point ----------------------------------------


async def test_unknown_tool():
    result = await call(RunState(), "delete_everything", "{}")
    assert "Unknown tool 'delete_everything'" in result["error"]
    assert "fetch_headlines" in result["error"]  # says what exists


@pytest.mark.parametrize("raw", ["not json", "[1, 2]", '"text"'])
async def test_arguments_must_be_a_json_object(raw):
    result = await call(RunState(), "fetch_headlines", raw)
    assert "not a JSON object" in result["error"]


async def test_wrong_argument_names():
    result = await call(RunState(), "fetch_headlines", '{"site": "hn"}')
    assert "Wrong argument names" in result["error"] and "site" in result["error"]


async def test_unexpected_exception_becomes_a_tool_error(monkeypatch):
    async def broken(state, http):
        raise RuntimeError("bug")

    monkeypatch.setitem(tools.TOOLS, "get_my_interests", broken)
    result = await call(RunState(), "get_my_interests", "{}")
    assert "failed unexpectedly (RuntimeError)" in result["error"]


# --- fetch_headlines ------------------------------------------------------------


async def test_unknown_source_lists_valid_ones():
    result = await call(RunState(), "fetch_headlines", '{"source": "reddit"}')
    assert "Unknown source 'reddit'" in result["error"] and "hn" in result["error"]


async def test_headlines_are_capped_and_given_ids(monkeypatch):
    stories = make_stories(25)
    stories[0].title = "x" * 500
    monkeypatch.setitem(sources.SOURCES, "fake", ("Fake", fake_fetch(stories)))
    state = RunState()

    result = await call(state, "fetch_headlines", '{"source": "fake"}')

    assert len(result["headlines"]) == limits.MAX_HEADLINES_PER_SOURCE
    assert result["headlines"][0]["id"] == "fake:1"
    assert len(result["headlines"][0]["title"]) == limits.MAX_TITLE_CHARS
    assert set(state.stories) == {f"fake:{i}" for i in range(1, 21)}
    assert "url" not in result["headlines"][0]  # links stay in the backend


async def test_headlines_carry_age_and_tags(monkeypatch):
    two_days_ago = (date.today() - timedelta(days=2)).isoformat()
    story = Story(source="fake", title="T", url="https://e.com", published=two_days_ago, tags=["rust"], points=5)
    monkeypatch.setitem(sources.SOURCES, "fake", ("Fake", fake_fetch([story])))
    headline = (await call(RunState(), "fetch_headlines", '{"source": "fake"}'))["headlines"][0]
    assert headline["age_days"] == 2 and headline["tags"] == ["rust"] and headline["points"] == 5


async def test_quiet_sources_send_only_a_few_older_headlines(monkeypatch):
    old = (date.today() - timedelta(days=10)).isoformat()
    new = (date.today() - timedelta(days=1)).isoformat()
    stories = (
        [Story(source="fake", title=f"new {i}", url="https://e.com", published=new) for i in range(2)]
        + [Story(source="fake", title=f"old {i}", url="https://e.com", published=old) for i in range(10)]
        + [Story(source="fake", title="undated", url="https://e.com")]
    )
    monkeypatch.setitem(sources.SOURCES, "fake", ("Fake", fake_fetch(stories)))
    result = await call(RunState(), "fetch_headlines", '{"source": "fake"}')

    titles = [h["title"] for h in result["headlines"]]
    assert titles == ["new 0", "new 1", "old 0", "old 1", "old 2", "undated"]  # undated counts as recent
    assert result["older_omitted"] == 7
    assert [h["id"] for h in result["headlines"]] == [f"fake:{i}" for i in range(1, 7)]  # ids stay consecutive


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (httpx.HTTPStatusError("x", request=httpx.Request("GET", "https://e.com"),
                               response=httpx.Response(503)), "HTTP 503"),
        (httpx.ConnectTimeout("slow"), "Could not reach source"),
        (ValueError("bad xml"), "could not be parsed"),
    ],
)
async def test_source_failures_say_skip_and_continue(monkeypatch, exc, expected):
    async def failing(client):
        raise exc

    monkeypatch.setitem(sources.SOURCES, "fake", ("Fake", failing))
    result = await call(RunState(), "fetch_headlines", '{"source": "fake"}')
    assert expected in result["error"] and "continue with the other sources" in result["error"]


# --- publish_feed ---------------------------------------------------------------


@pytest.fixture(autouse=True)
def register_fake_source(fake_source):
    """Stories built by state_with() use source "fake", so it must be registered."""


def state_with(n=3) -> RunState:
    state = RunState()
    for i, s in enumerate(make_stories(n), start=1):
        state.stories[f"fake:{i}"] = s
    return state


def feed_args(*items):
    import json
    return json.dumps({"stories": [dict(zip(("id", "reason", "topic"), item)) for item in items]})


async def test_publish_fills_in_titles_and_links():
    state = state_with()
    result = await call(state, "publish_feed", feed_args(("fake:2", "why", "Rust")))
    assert result == {"published": 1}
    assert state.feed[0]["title"] == "Story 2" and state.feed[0]["url"] == "https://example.com/2"


async def test_publish_rejects_unknown_ids_and_lists_them():
    state = state_with()
    result = await call(state, "publish_feed", feed_args(("fake:1", "a", "t"), ("hn:404", "b", "t"), ("made-up", "c", "t")))
    assert "hn:404" in result["error"] and "made-up" in result["error"]
    assert state.feed is None  # nothing published


async def test_publish_rejects_too_many():
    state = state_with(12)
    items = [(f"fake:{i}", "r", "t") for i in range(1, 12)]
    result = await call(state, "publish_feed", feed_args(*items))
    assert "Too many stories (11)" in result["error"]


@pytest.mark.parametrize(("reason", "topic", "expected"), [("", "Rust", "no reason"), ("why", "", "needs a short 'topic'")])
async def test_publish_needs_reason_and_topic(reason, topic, expected):
    result = await call(state_with(), "publish_feed", feed_args(("fake:1", reason, topic)))
    assert expected in result["error"]


async def test_publish_ignores_duplicates():
    state = state_with()
    await call(state, "publish_feed", feed_args(("fake:1", "a", "t"), ("fake:1", "b", "t")))
    assert len(state.feed) == 1


async def test_publish_needs_a_list():
    result = await call(state_with(), "publish_feed", '{"stories": []}')
    assert "non-empty list" in result["error"]


# --- read_article ---------------------------------------------------------------


async def test_read_article_unknown_id():
    result = await call(RunState(), "read_article", '{"id": "hn:1"}')
    assert "Unknown story id 'hn:1'" in result["error"]


async def test_read_article_text_is_capped(monkeypatch):
    async def page(http, url):
        return "word " * 2000

    monkeypatch.setattr(tools, "fetch_page_text", page)
    result = await call(state_with(), "read_article", '{"id": "fake:1"}')
    assert result["from"] == "article"
    assert len(result["text"]) == limits.MAX_ARTICLE_CHARS and result["truncated"] is True


async def test_read_article_falls_back_to_feed_summary(monkeypatch):
    async def blocked(http, url):
        raise ArticleError("example.com points to a private or local address")

    monkeypatch.setattr(tools, "fetch_page_text", blocked)
    state = state_with()
    state.stories["fake:1"].summary = "The feed's own summary."
    result = await call(state, "read_article", '{"id": "fake:1"}')
    assert result["from"] == "feed summary" and result["text"] == "The feed's own summary."
    assert "private or local address" in result["note"]


async def test_read_article_without_summary_says_use_the_headline(monkeypatch):
    async def down(http, url):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(tools, "fetch_page_text", down)
    result = await call(state_with(), "read_article", '{"id": "fake:1"}')
    assert "ConnectError" in result["error"] and "headline" in result["error"]


# --- get_my_interests & feedback ---------------------------------------------------


async def test_interests_include_saved_votes():
    tools.record_feedback("eBPF", True)
    tools.record_feedback("crypto", False)
    result = await call(RunState(), "get_my_interests", "{}")
    assert result["likes"] == ["eBPF"] and result["dislikes"] == ["crypto"]
    assert "Go" in result["topics"] and result["sources"]["hn"] == "Hacker News"


def test_feedback_tidies_whitespace():
    assert tools.record_feedback("  Linux   internals ", True) == {"saved": "Linux internals", "liked": True}


@pytest.mark.parametrize(
    ("topic", "liked", "expected"),
    [("", True, "non-empty"), ("x" * 81, True, "too long"), ("Rust", "yes", "must be true")],
)
def test_feedback_validation(topic, liked, expected):
    with pytest.raises(ToolError, match=expected):
        tools.record_feedback(topic, liked)


def test_save_feedback_is_not_an_llm_tool():
    names = [t["function"]["name"] for t in tools.TOOL_SCHEMAS]
    assert names == ["get_my_interests", "fetch_headlines", "read_article", "publish_feed"]
    assert set(names) == set(tools.TOOLS)  # every schema has an implementation and vice versa
