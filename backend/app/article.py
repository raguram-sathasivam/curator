"""Open a story's web page and reduce it to plain text, safely.

Safety rules:
- Only http(s) links.
- Before every request (including each redirect) the host is resolved and
  refused if any address is not public (localhost, 10.x, 192.168.x,
  169.254.x cloud metadata, ...). This stops a malicious story link from
  making the container probe your machine or network.
  (Basic guard: it doesn't defend against DNS that changes between the
  check and the request.)
- Only HTML or plain text, and at most MAX_ARTICLE_DOWNLOAD_BYTES.
- The text is returned as data; nothing in it is followed.
"""

import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from app.limits import MAX_ARTICLE_DOWNLOAD_BYTES, MAX_REDIRECTS


class ArticleError(Exception):
    """The page can't be read. The message says why, in plain words."""


async def check_public_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ArticleError("only http(s) links can be read")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            parts.hostname, port, type=socket.SOCK_STREAM
        )
    except socket.gaierror as e:
        raise ArticleError(f"could not resolve host {parts.hostname}") from e
    for info in infos:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise ArticleError(f"{parts.hostname} points to a private or local address")


def page_text(html: str) -> str:
    """Keep the main readable text of a page, without scripts, menus and footers."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "nav", "header", "footer", "aside", "form", "svg"]):
        tag.decompose()
    main = soup.find("article") or soup.find("main") or soup.body or soup
    return " ".join(main.get_text(" ").split())


async def fetch_page_text(client: httpx.AsyncClient, url: str) -> str:
    for _ in range(MAX_REDIRECTS + 1):
        await check_public_url(url)
        async with client.stream("GET", url, follow_redirects=False) as resp:
            if resp.is_redirect:
                url = urljoin(url, resp.headers.get("location", ""))
                continue
            resp.raise_for_status()

            ctype = resp.headers.get("content-type", "").split(";")[0].strip()
            if ctype not in ("text/html", "application/xhtml+xml", "text/plain"):
                raise ArticleError(f"the page is {ctype or 'an unknown type'}, not HTML")

            body = bytearray()
            async for chunk in resp.aiter_bytes():
                body.extend(chunk)
                if len(body) >= MAX_ARTICLE_DOWNLOAD_BYTES:
                    break
            del body[MAX_ARTICLE_DOWNLOAD_BYTES:]  # a chunk can overshoot the cap
            html = bytes(body).decode(resp.encoding or "utf-8", errors="replace")
            return page_text(html) if ctype != "text/plain" else " ".join(html.split())
    raise ArticleError("too many redirects")
