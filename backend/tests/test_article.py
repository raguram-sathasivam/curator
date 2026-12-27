"""read_article's safety checks and text extraction (no network: IP literals and mock transports)."""

import httpx
import pytest

from app import article
from app.article import ArticleError, check_public_url, fetch_page_text, page_text

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8000/health",
        "http://10.0.0.5/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data",  # cloud metadata
        "http://[::1]/",
        "file:///etc/passwd",
        "ftp://8.8.8.8/",
    ],
)
async def test_private_and_non_http_urls_are_blocked(url):
    with pytest.raises(ArticleError):
        await check_public_url(url)


async def test_public_address_is_allowed():
    await check_public_url("https://8.8.8.8/page")  # no exception


def mock_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_redirect_to_a_private_address_is_blocked():
    def handler(request):
        return httpx.Response(302, headers={"location": "http://127.0.0.1/admin"})

    async with mock_client(handler) as client:
        with pytest.raises(ArticleError, match="private or local"):
            await fetch_page_text(client, "https://8.8.8.8/story")


async def test_only_html_or_text_is_read():
    def handler(request):
        return httpx.Response(200, content=b"%PDF-1.7", headers={"content-type": "application/pdf"})

    async with mock_client(handler) as client:
        with pytest.raises(ArticleError, match="application/pdf"):
            await fetch_page_text(client, "https://8.8.8.8/paper.pdf")


async def test_download_is_capped(monkeypatch):
    monkeypatch.setattr(article, "MAX_ARTICLE_DOWNLOAD_BYTES", 50)

    def handler(request):
        return httpx.Response(200, content=b"a" * 10_000, headers={"content-type": "text/plain"})

    async with mock_client(handler) as client:
        text = await fetch_page_text(client, "https://8.8.8.8/big.txt")
    assert len(text) == 50


def test_page_text_keeps_the_article_and_drops_scripts_and_menus():
    html = """<html><body><nav>Home | About</nav>
      <article><h1>Title</h1><p>Body <script>steal()</script>text.</p></article>
      <footer>Copyright</footer></body></html>"""
    assert page_text(html) == "Title Body text."
