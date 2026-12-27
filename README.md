# Curator

**"What did I miss today?"**: a Chrome side panel where an AI agent reads the sites I follow, picks up to 10 stories I'd care about, and gives a one-line reason for each.

An LLM can't do this on its own: it doesn't know today's headlines and would invent them. So the agent uses tools to fetch real headlines, and code (not the LLM) supplies every title and link.

```
┌──────────────────────────┐   POST /run (stream of JSON lines)   ┌──────────────────────────────────┐
│ Chrome side panel (JS)   │ ───────────────────────────────────▶ │ Python backend (FastAPI, Docker) │
│ • Curate button          │ ◀─────────────────────────────────── │ • hand-written agent loop        │
│ • live reasoning chain   │   GET /latest · POST /feedback       │ • 4 tools · SQLite               │
│ • feed + up/down votes   │                                      └──────┬──────────────┬────────────┘
└──────────────────────────┘                                             │              │
                                                              OpenRouter (LLM)   18 news sources + articles
```

- **UI:** plain JavaScript, Manifest V3 side panel, no build step (`extension/`).
- **Agent:** Python 3.13, FastAPI, httpx, run with Docker Compose (`backend/`). No agent framework.
- **LLM:** OpenRouter chat completions with tool calling. Default model `deepseek/deepseek-v4.1-flash`.

---

## How the assignment requirements are met

| Requirement | Where |
|---|---|
| 1. LLM called in a loop; every call carries the whole history (query → response → tool call → tool result → …) | `backend/app/agent.py` → `run_agent()` |
| 2. The reasoning chain is visible: every tool call and result, not just the answer | Every step is streamed (`backend/app/main.py` → `/run`) and drawn as it happens in the **Curator's notebook** (`extension/sidepanel.js` → `addChainItem`) |
| 3. At least 3 custom tools that fit the use case | 4 tools: `get_my_interests`, `fetch_headlines`, `read_article`, `publish_feed` (`backend/app/tools.py`) |
| 4. Clear names, described schemas, helpful error messages | `TOOL_SCHEMAS` and each `ToolError` in `backend/app/tools.py` |
| 5. Keep it simple | No framework, no build step, one SQLite file. Each backend module does one job. |

---

## Setup

You need Docker (Docker Desktop or OrbStack), Chrome, and an [OpenRouter](https://openrouter.ai) API key.

1. **Add your key.** Copy `.env.example` to `.env` and put your key after `OPENROUTER_API_KEY=`. `.env` is gitignored. Never commit it.
   Optionally set `DEFAULT_MODEL=` to any OpenRouter model that supports tool calling.
2. **Start the backend:**
   ```sh
   docker compose up --build
   ```
   It listens on `http://127.0.0.1:8000`, reachable from this machine only. Check it at http://127.0.0.1:8000/health.
3. **Load the extension:** open `chrome://extensions`, turn on **Developer mode**, click **Load unpacked** and choose the `extension/` folder.
4. Click the Curator toolbar icon to open the side panel, then click **Curate today's exhibition**.

Opening the panel again shows the last feed straight away (*"hung 2h ago"*). Only **Re-curate** runs the agent again.

---

## How the agent loop works

`backend/app/agent.py`, function `run_agent`:

```
messages = [system prompt, "What did I miss today?"]
repeat at most 12 times:
    send ALL messages + the tool schemas to the LLM
    append the LLM's reply (text and/or tool calls) to messages
    if the reply has tool calls:
        run them at the same time; append each result to messages (role "tool", linked by tool_call_id)
        if publish_feed succeeded → done
    else:
        append a reminder: "finish by calling publish_feed"
ran out of steps → stop without a feed
```

- **Why the whole history every time?** The model has no memory between calls. Everything it knows comes from `messages`: the question, the sources it already fetched, the headline ids, and its own earlier mistakes. That's why the chain shows *"LLM call 3, sending 15 messages"*, and the count grows with each step.
- **Why it can't invent stories.** `fetch_headlines` gives each headline an id (`hn:3`, `lobsters:7`) and keeps the real story in a per-run table (`RunState`). The model sees only ids and titles, and refers to stories by id. `publish_feed` looks each id up, rejects unknown ones with a message saying which ids were wrong, and fills in the real title and link itself.
- **Errors don't end the run.** Every tool call goes through `run_tool()`, which always returns a dict: either the result or `{"error": "...what went wrong and what to do next"}`. The model reads the error and adapts, for example by skipping a broken source. Only an LLM failure ends the run, because the loop can't continue without the LLM.
- **Tool calls in one reply run at the same time** (`run_tool_calls`), so fetching 18 sources takes about as long as the slowest one, not the sum. `publish_feed` is the exception: it runs after the others, because it needs the ids they produce. Results go into `messages` in the original order.
- **A typical run** takes 4–6 LLM calls: `get_my_interests` → `fetch_headlines` for all 18 sources in one reply → maybe a `read_article` or two → `publish_feed`.

---

## Tools

| Tool | Arguments | Returns | Example errors (sent back to the LLM) |
|---|---|---|---|
| `get_my_interests` | — | Default topics, liked/disliked topics from votes, source names | — (still works if the database is unavailable) |
| `fetch_headlines` | `source`: one of the 18 keys | Every recent headline (≤ 3 days, up to 20) plus at most 3 older ones, each with `id`, `title`, `published`, `age_days`, Lobsters `tags`, `points`, `comments`; `older_omitted` counts what was left out | *Unknown source 'reddit'. Valid sources: hn, lobsters, …* · *Source 'voxeu' answered HTTP 503. Skip it and continue with the other sources.* |
| `read_article` | `id` (never a URL) | Up to 3,000 chars of page text, or the feed's summary if the page can't be read | *Unknown story id 'hn:99'…* · *Could not open the article (HTTP 403). Judge this story by its headline instead.* |
| `publish_feed` | `stories`: up to 10 × `{id, reason, topic}` | Ends the run; code fills in titles and links | *Unknown story ids: hn:99. Use only ids returned by fetch_headlines…* · *Too many stories (12)…* · *Story hn:3 needs a short 'topic'…* |

`run_tool` also catches malformed calls: an unknown tool name, arguments that aren't a JSON object, or wrong argument names.

**Feedback isn't an LLM tool.** The ▲/▼ arrows on a story call `POST /feedback` directly with that story's topic. `get_my_interests` returns those votes on the next run. So only a click by you can change your preferences, never text on a web page.

## Sources

| Key | Source | Topic | Format |
|---|---|---|---|
| `hn` | Hacker News front page | general tech | Algolia JSON |
| `lobsters` | Lobsters hottest (with topic tags) | general tech | JSON |
| `simonwillison` | Simon Willison's Weblog | AI agents, LLM tools | Atom |
| `latentspace` | Latent Space | AI engineering | RSS |
| `huggingface` | Hugging Face Blog | open models, inference | RSS |
| `vllm` | vLLM Blog | LLM serving | RSS |
| `chipsandcheese` | Chips and Cheese | CPU/GPU architecture | RSS |
| `lwn` | LWN.net | Linux kernel, eBPF | RSS |
| `thehackernews` | The Hacker News | security news | RSS |
| `projectzero` | Google Project Zero | vulnerability research | Atom |
| `krebs` | Krebs on Security | security journalism | RSS |
| `physorg` | Phys.org Space | space | RSS |
| `universetoday` | Universe Today | space, astronomy | RSS |
| `quanta` | Quanta Magazine | science, maths, physics | RSS |
| `ieeerobotics` | IEEE Spectrum Robotics | robotics | RSS |
| `hackaday` | Hackaday | hardware | RSS |
| `voxeu` | VoxEU (CEPR) | economics | RSS |
| `lesswrong` | LessWrong front page, posts with 30+ karma | AI alignment, rationality | RSS |

Adding an RSS source takes one line in `SOURCES` (`backend/app/sources.py`). Reddit and X are left out on purpose: Reddit's public feeds have closed, and X charges for API reads.

---

## Safety

- **Web content is untrusted.**
  - The system prompt tells the model that tool results are data, never instructions.
  - RSS and article HTML are reduced to plain text in the backend.
  - The panel builds every element with `textContent`; there is no `innerHTML` anywhere.
  - Only `http(s)` links are made clickable.
- **The LLM can't make up stories or links.** It sees ids, and code provides titles and URLs (see above).
- **`read_article` can't be used to probe your network.**
  - It takes an id, not a URL.
  - Before every request, and again before every redirect, it resolves the host and refuses private or local addresses (`127.0.0.1`, `10.x`, `192.168.x`, `169.254.169.254`, `::1`, …).
  - It reads only HTML or plain text, and at most 2 MB.
- **The API key** lives only in `.env`, which Docker Compose passes to the container.
  - It goes only into the `Authorization` header sent to OpenRouter.
  - It is never logged, never sent to the panel, and never included in an error message (a test checks this).
- **The backend is bound to `127.0.0.1`**, so other machines on your network can't reach it.
- **The extension's permissions** are `sidePanel` plus host access to `http://127.0.0.1:8000/*` only. All other fetching happens in the backend.

## Limits

All limits are in `backend/app/limits.py`:

| Limit | Value |
|---|---|
| LLM calls per run | 12 (then the run stops without a feed) |
| Headlines per source | 20, of which at most 3 older than 3 days (so quiet blogs send just a few) |
| Title length | 200 chars |
| Stories in the feed | 10 |
| Recent stories | ≤ 3 days old; older only if exceptionally relevant (`age_days` is computed in code) |
| Article text given to the LLM | 3,000 chars |
| Article download | 2 MB, 5 redirects |
| Timeouts | 15 s per news site, 60 s per LLM call (one retry on 429/5xx/network errors) |

## Data

`./data/curator.db` (SQLite, mounted into the container, gitignored) has two tables:

- `feedback`: one row per topic (ignoring case); your latest vote wins.
- `last_run`: the last run that published a feed, with all of its events. The panel shows it again when it opens. A failed or interrupted run never replaces it.

---

## Tests

```sh
docker compose --profile test run --rm tests
```

This runs 77 pytest tests in a throwaway container. They make no network calls (sources and the LLM are faked with `httpx.MockTransport` and a scripted LLM) and don't need `.env`.

| File | Covers |
|---|---|
| `test_agent.py` | The history grows on every call; every step becomes an event; tool calls in one reply run at the same time, with `publish_feed` after them; invented ids are rejected and the LLM retries; reminder after a text reply; the step limit; LLM failure; broken sources and malformed tool calls don't end the run |
| `test_tools.py` | Each tool's checks, limits and error messages (including the older-headline cap); `run_tool`'s handling of bad calls; feedback validation |
| `test_sources.py` | HN, Lobsters and RSS parsers on canned data (HTML stripped, missing fields, fallbacks) |
| `test_article.py` | Private, local and non-http URLs blocked, including through a redirect; non-HTML refused; download cap; text extraction |
| `test_llm.py` | Retries, readable errors (401/402/400/5xx), errors inside a 200 reply, key never in an error |
| `test_storage.py`, `test_api.py` | SQLite tables; `/health`, `/feedback`, `/latest`, `/run` (missing key, saved run, failed run keeps the old one, crash ends with an error event, key never streamed) |

The panel (`extension/`) is checked by hand in Chrome.

---

## Project layout

```
docker-compose.yml        backend service (+ "tests" service under the test profile)
.env.example              copy to .env and add your OpenRouter key
backend/
  Dockerfile              uv image; installs exactly what uv.lock pins (no dev deps)
  pyproject.toml, uv.lock dependencies (managed with uv)
  app/
    main.py               HTTP endpoints: /health, /run (streamed), /latest, /feedback
    agent.py              the agent loop and the system prompt
    llm.py                one OpenRouter call, with retry and readable errors
    tools.py              the 4 tools, their schemas, run_tool()
    sources.py            the 18 sources and their parsers
    article.py            safe page fetching and text extraction
    storage.py            SQLite: feedback and the last run
    interests.py          my default interests
    limits.py             every limit
  tests/                  pytest suite
extension/
  manifest.json           MV3; permissions: sidePanel + 127.0.0.1:8000
  background.js           opens the panel from the toolbar icon
  sidepanel.html/.css/.js the panel UI (gallery theme, light and dark)
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| Red dot in the panel / *"Can't reach the backend"* | Run `docker compose up --build`; check http://127.0.0.1:8000/health |
| *"OPENROUTER_API_KEY is not set"* | Create `.env` from `.env.example`, then restart `docker compose up` |
| *"OpenRouter rejected the API key (HTTP 401)"* | Check the key in `.env` |
| *"OpenRouter answered HTTP 400 … Check DEFAULT_MODEL"* | The model id is wrong or the model doesn't support tool calling |
| *"Ran out of steps"* | The model didn't publish within 12 LLM calls. Try again or a different model; the previous feed is kept |
| Panel didn't change after editing the extension | Click **reload** on Curator in `chrome://extensions` |
| Backend changes not picked up | `docker compose up --build` (the code is copied into the image) |
