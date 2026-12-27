"""Parsers for each kind of source, fed with canned responses (no network)."""

import httpx
import pytest

from app import sources

pytestmark = pytest.mark.anyio


def client_returning(body, content_type="application/json", status=200):
    def handler(request):
        return httpx.Response(status, content=body if isinstance(body, bytes) else body.encode(),
                              headers={"content-type": content_type})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_hacker_news():
    body = """{"hits": [
        {"objectID": "1", "title": "A link", "url": "https://a.com", "points": 10, "num_comments": 2,
         "created_at": "2026-12-26T10:00:00Z"},
        {"objectID": "2", "title": "Ask HN: no url"},
        {"objectID": "3", "title": null}
    ]}"""
    async with client_returning(body) as client:
        stories = await sources.fetch_hn(client)

    assert [s.title for s in stories] == ["A link", "Ask HN: no url"]
    assert stories[0].url == "https://a.com" and stories[0].published == "2026-12-26"
    assert stories[0].points == 10 and stories[0].comments == 2
    assert stories[1].url == "https://news.ycombinator.com/item?id=2"  # falls back to the discussion


async def test_lobsters_keeps_tags():
    body = """[
        {"title": "Rust thing", "url": "https://r.rs", "score": 30, "comment_count": 4, "tags": ["rust", "compilers"],
         "comments_url": "https://lobste.rs/s/abc", "created_at": "2026-12-27T08:00:00.000-06:00",
         "description": "<p>Some <b>bold</b> text</p>"},
        {"title": "Text post", "url": "", "comments_url": "https://lobste.rs/s/def", "tags": []}
    ]"""
    async with client_returning(body) as client:
        stories = await sources.fetch_lobsters(client)

    assert stories[0].tags == ["rust", "compilers"] and stories[0].points == 30
    assert stories[0].summary == "Some bold text"  # HTML reduced to plain text
    assert stories[1].url == "https://lobste.rs/s/def"


RSS = b"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>Feed</title>
  <item><title>  Spaced   title </title><link>https://f.com/1</link>
        <pubDate>Fri, 25 Dec 2026 09:00:00 GMT</pubDate>
        <description><![CDATA[<p>Hello <script>alert(1)</script><a href="x">world</a></p>]]></description></item>
  <item><title>No link</title></item>
</channel></rss>"""


async def test_rss_feed():
    fetch = sources.rss_fetcher("test", "https://f.com/rss")
    async with client_returning(RSS, "application/rss+xml") as client:
        stories = await fetch(client)

    assert len(stories) == 1  # the item without a link is skipped
    s = stories[0]
    assert s.title == "Spaced title" and s.url == "https://f.com/1" and s.published == "2026-12-25"
    assert "<" not in s.summary and "world" in s.summary


async def test_empty_feed_is_a_parse_error():
    fetch = sources.rss_fetcher("test", "https://f.com/rss")
    async with client_returning(b"<html>not a feed</html>", "text/html") as client:
        with pytest.raises(ValueError):
            await fetch(client)


async def test_http_error_is_raised_for_the_tool_to_report():
    async with client_returning("{}", status=503) as client:
        with pytest.raises(httpx.HTTPStatusError):
            await sources.fetch_hn(client)


def test_all_sources_are_registered():
    assert list(sources.SOURCES) == [
        "hn", "lobsters",
        "simonwillison", "latentspace", "huggingface", "vllm", "chipsandcheese",
        "lwn",
        "thehackernews", "projectzero", "krebs",
        "physorg", "universetoday", "quanta",
        "ieeerobotics", "hackaday",
        "voxeu",
        "lesswrong",
    ]
