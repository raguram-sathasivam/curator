"""The sites Curator reads, and how to turn each one into a list of Story objects.

Each source has a fetch function that takes an httpx client and returns
stories in the site's own order (newest/hottest first). Parsers only read
data; nothing here follows instructions found in web content, and any HTML
is reduced to plain text.
"""

import time
from dataclasses import dataclass, field

import feedparser
import httpx
from bs4 import BeautifulSoup

from app.limits import HTTP_TIMEOUT_SECONDS

USER_AGENT = "Curator/0.1 (personal news reader)"


@dataclass
class Story:
    """One story as the code knows it. The LLM sees its id, title and a few hints."""

    source: str                       # source key, e.g. "hn"
    title: str
    url: str                          # article link (falls back to the discussion page)
    discussion_url: str | None = None
    published: str | None = None      # YYYY-MM-DD
    points: int | None = None
    comments: int | None = None
    tags: list[str] = field(default_factory=list)  # Lobsters topic tags
    summary: str | None = None        # plain-text summary from the feed, if any


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=HTTP_TIMEOUT_SECONDS,
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
    )


def html_to_text(html: str) -> str:
    """Strip tags and collapse whitespace. The result is plain text, safe to show."""
    return " ".join(BeautifulSoup(html, "html.parser").get_text(" ").split())


# --- Hacker News (Algolia JSON API) -----------------------------------------

HN_URL = "https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=30"


async def fetch_hn(client: httpx.AsyncClient) -> list[Story]:
    resp = await client.get(HN_URL)
    resp.raise_for_status()
    stories = []
    for hit in resp.json().get("hits", []):
        title = hit.get("title")
        if not title:
            continue
        discussion = f"https://news.ycombinator.com/item?id={hit['objectID']}"
        stories.append(
            Story(
                source="hn",
                title=title,
                url=hit.get("url") or discussion,  # "Ask HN" posts have no url
                discussion_url=discussion,
                published=(hit.get("created_at") or "")[:10] or None,
                points=hit.get("points"),
                comments=hit.get("num_comments"),
            )
        )
    return stories


# --- Lobsters (JSON) ---------------------------------------------------------

LOBSTERS_URL = "https://lobste.rs/hottest.json"


async def fetch_lobsters(client: httpx.AsyncClient) -> list[Story]:
    resp = await client.get(LOBSTERS_URL)
    resp.raise_for_status()
    stories = []
    for item in resp.json():
        title = item.get("title")
        discussion = item.get("comments_url")
        url = item.get("url") or discussion  # text posts have no url
        if not title or not url:
            continue
        stories.append(
            Story(
                source="lobsters",
                title=title,
                url=url,
                discussion_url=discussion,
                published=(item.get("created_at") or "")[:10] or None,
                points=item.get("score"),
                comments=item.get("comment_count"),
                tags=[str(t) for t in item.get("tags") or []],
                summary=html_to_text(item.get("description") or "") or None,
            )
        )
    return stories


# --- RSS feeds -----------------------------------------------------------------


def _entry_date(entry) -> str | None:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    return time.strftime("%Y-%m-%d", parsed) if parsed else None


def rss_fetcher(key: str, url: str):
    """Build a fetch function for one RSS/Atom feed."""

    async def fetch(client: httpx.AsyncClient) -> list[Story]:
        resp = await client.get(url)
        resp.raise_for_status()
        feed = feedparser.parse(resp.content)
        if not feed.entries:
            raise ValueError(f"feed has no entries ({feed.get('bozo_exception')})")
        stories = []
        for entry in feed.entries:
            title = " ".join((entry.get("title") or "").split())
            link = entry.get("link")
            if not title or not link:
                continue
            stories.append(
                Story(
                    source=key,
                    title=title,
                    url=link,
                    published=_entry_date(entry),
                    summary=html_to_text(entry.get("summary") or "") or None,
                )
            )
        return stories

    return fetch


# --- Registry ----------------------------------------------------------------

# key -> (display name, fetch function)
SOURCES = {
    # General tech front pages
    "hn": ("Hacker News", fetch_hn),
    "lobsters": ("Lobsters", fetch_lobsters),
    # AI agents & inference
    "simonwillison": ("Simon Willison", rss_fetcher("simonwillison", "https://simonwillison.net/atom/everything/")),
    "latentspace": ("Latent Space", rss_fetcher("latentspace", "https://www.latent.space/feed")),
    "huggingface": ("Hugging Face Blog", rss_fetcher("huggingface", "https://huggingface.co/blog/feed.xml")),
    "vllm": ("vLLM Blog", rss_fetcher("vllm", "https://vllm.ai/blog/rss.xml")),
    "chipsandcheese": ("Chips and Cheese", rss_fetcher("chipsandcheese", "https://chipsandcheese.com/feed/")),
    # Linux & systems
    "lwn": ("LWN.net", rss_fetcher("lwn", "https://lwn.net/headlines/rss")),
    # Security
    "thehackernews": ("The Hacker News", rss_fetcher("thehackernews", "https://feeds.feedburner.com/TheHackersNews")),
    "projectzero": ("Google Project Zero", rss_fetcher("projectzero", "https://googleprojectzero.blogspot.com/feeds/posts/default")),
    "krebs": ("Krebs on Security", rss_fetcher("krebs", "https://krebsonsecurity.com/feed/")),
    # Space & science
    "physorg": ("Phys.org Space", rss_fetcher("physorg", "https://phys.org/rss-feed/space-news/")),
    "universetoday": ("Universe Today", rss_fetcher("universetoday", "https://www.universetoday.com/feed/")),
    "quanta": ("Quanta Magazine", rss_fetcher("quanta", "https://www.quantamagazine.org/feed/")),
    # Hardware & robotics
    "ieeerobotics": ("IEEE Spectrum Robotics", rss_fetcher("ieeerobotics", "https://spectrum.ieee.org/feeds/topic/robotics.rss")),
    "hackaday": ("Hackaday", rss_fetcher("hackaday", "https://hackaday.com/blog/feed/")),
    # Economics
    "voxeu": ("VoxEU", rss_fetcher("voxeu", "https://cepr.org/rss/vox-content")),
    # AI alignment & rationality. Front page, only posts with 30+ karma: keeps the well-received ones.
    "lesswrong": ("LessWrong", rss_fetcher("lesswrong", "https://www.lesswrong.com/feed.xml?view=frontpage-rss&karmaThreshold=30")),
}
