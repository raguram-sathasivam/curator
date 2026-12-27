import pytest

from app import llm, sources, storage

from .helpers import fake_fetch, make_stories


@pytest.fixture
def anyio_backend():
    # Async tests run on asyncio through anyio's pytest plugin (installed with FastAPI).
    return "asyncio"


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    """Every test gets its own empty SQLite file."""
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "test.db")


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    monkeypatch.setattr(llm, "LLM_RETRY_DELAY_SECONDS", 0)


@pytest.fixture
def fake_source(monkeypatch):
    """Registers a source called "fake" with 3 stories, no network needed."""
    stories = make_stories(3)
    monkeypatch.setitem(sources.SOURCES, "fake", ("Fake News", fake_fetch(stories)))
    return stories
