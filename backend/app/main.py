"""HTTP entry point for the Curator backend."""

import functools
import json
import os

from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agent import run_agent
from app.llm import DEFAULT_MODEL, chat
from app.sources import make_client
from app.tools import RunState, ToolError, fetch_headlines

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


class RunRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    model: str | None = None  # the side panel can override the default model


def ndjson(event: dict) -> str:
    """One event per line: the panel reads the stream line by line."""
    return json.dumps(event, ensure_ascii=False) + "\n"


@app.post("/run")
async def run(req: RunRequest) -> StreamingResponse:
    """Run the agent and stream every step as a line of JSON.

    If the panel closes, the connection drops and Starlette cancels this
    generator, which stops the run.
    """

    async def events():
        api_key = os.environ.get("OPENROUTER_API_KEY")
        if not api_key:
            yield ndjson({
                "type": "error",
                "message": "OPENROUTER_API_KEY is not set. Add it to .env and restart docker compose.",
            })
            return
        model = req.model or os.environ.get("DEFAULT_MODEL") or DEFAULT_MODEL
        yield ndjson({"type": "start", "model": model, "question": req.question})

        async with make_client() as http:
            call_llm = functools.partial(chat, http, api_key, model)
            async for event in run_agent(req.question, call_llm, http):
                yield ndjson(event)

    return StreamingResponse(events(), media_type="application/x-ndjson")
