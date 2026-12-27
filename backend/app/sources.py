"""The sites Curator reads, and how to turn each one into a list of Story objects.

Each source has a fetch function that takes an httpx client and returns
stories in the site's own order. Parsers only read data; nothing here
follows instructions found in web content.
"""

from dataclasses import dataclass

import httpx

from app.limits import HTTP_TIMEOUT_SECONDS

USER_AGENT = "Curator/0.1 (personal news reader)"


@dataclass
class Story:
    """One story as the code knows it. The LLM only ever sees its id and title."""

    source: str                  # source key, e.g. "hn"
    title: str
    url: str                     # article link (falls back to the discussion page)
    discussion_url: str | None = None
    points: int | None = None
    comments: int | None = None


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=HTTP_TIMEOUT_SECONDS,
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
    )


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
                points=hit.get("points"),
                comments=hit.get("num_comments"),
            )
        )
    return stories


# --- Registry ----------------------------------------------------------------

# key -> (display name, fetch function). More sources arrive in milestone 4.
SOURCES = {
    "hn": ("Hacker News", fetch_hn),
}
