"""HTTP entry point for the Curator backend."""

import functools
import json
import logging
import os
import sqlite3

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app import storage
from app.agent import run_agent
from app.llm import DEFAULT_MODEL, chat
from app.sources import make_client
from app.tools import RunState, ToolError, fetch_headlines, record_feedback

logger = logging.getLogger(__name__)

app = FastAPI(title="Curator backend")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/debug/headlines/{source}")
async def debug_headlines(source: str) -> dict:
    """Run fetch_headlines without the LLM and return exactly what the LLM would see."""
    state = RunState()
    async with make_client() as client:
        try:
            return await fetch_headlines(state, client, source)
        except ToolError as e:
            return {"error": str(e)}


class FeedbackRequest(BaseModel):
    topic: str
    liked: bool


@app.post("/feedback")
def feedback(req: FeedbackRequest) -> dict:
    """The panel's up/down arrows. Saves directly, no LLM involved."""
    try:
        return record_feedback(req.topic, req.liked)
    except ToolError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


def ndjson(event: dict) -> str:
    """One event per line: the panel reads the stream line by line."""
    return json.dumps(event, ensure_ascii=False) + "\n"


@app.get("/latest")
def latest() -> dict:
    """The last run that published a feed (or null), plus the user's votes.

    The panel calls this when it opens, so reopening shows the saved feed
    instead of running the agent again.
    """
    try:
        return {"run": storage.load_last_run(), "votes": storage.load_votes()}
    except sqlite3.Error:
        return {"run": None, "votes": {}}


@app.post("/run")
async def run() -> StreamingResponse:
    """Run the agent and stream every step as a line of JSON.

    When the feed is published, the whole run is saved to SQLite *before*
    the feed event is sent, so it's kept even if the panel closes right then.
    If the panel closes earlier, the connection drops, Starlette cancels this
    generator, the run stops, and the previously saved run stays as it was.
    """

    async def events():
        api_key = os.environ.get("OPENROUTER_API_KEY")
        if not api_key:
            yield ndjson({
                "type": "error",
                "message": "OPENROUTER_API_KEY is not set. Add it to .env and restart docker compose.",
            })
            return
        model = os.environ.get("DEFAULT_MODEL") or DEFAULT_MODEL
        start = {"type": "start", "model": model}
        log = [start]
        yield ndjson(start)

        try:
            async with make_client() as http:
                call_llm = functools.partial(chat, http, api_key, model)
                async for event in run_agent(call_llm, http):
                    log.append(event)
                    if event["type"] == "feed":
                        try:
                            storage.save_last_run(log)
                        except sqlite3.Error:
                            logger.exception("could not save the run")  # the feed is still shown
                    yield ndjson(event)
        except Exception:  # a bug: end the run with a message instead of a silent cut-off
            logger.exception("run failed")
            yield ndjson({
                "type": "error",
                "message": "The backend hit an unexpected error. See the docker compose logs.",
            })

    return StreamingResponse(events(), media_type="application/x-ndjson")
