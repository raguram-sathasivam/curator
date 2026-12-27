const BACKEND_URL = "http://127.0.0.1:8000";

const $ = (id) => document.getElementById(id);
const statusDot = $("status");
const runBtn = $("run");
const progressEl = $("progress");
const progressText = $("progress-text");
const errorEl = $("error");
const emptyEl = $("empty");
const feedEl = $("feed");
const chainBox = $("chain-box");
const chainEl = $("chain");
const chainCount = $("chain-count");

// Everything shown comes from the web or the LLM, so text is always set with
// textContent and elements are built one by one. No innerHTML anywhere.

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// --- Small formatting helpers ------------------------------------------------

$("today").textContent = new Date().toLocaleDateString(undefined, {
  weekday: "long",
  day: "numeric",
  month: "long",
});

function formatDate(isoDay) {
  if (!isoDay) return null;
  const day = new Date(`${isoDay}T00:00:00`);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const diff = Math.round((today - day) / 86_400_000);
  if (diff === 0) return "today";
  if (diff === 1) return "yesterday";
  if (diff > 1 && diff < 7) return `${diff} days ago`;
  return day.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

function compact(n) {
  return n >= 1000 ? `${(n / 1000).toFixed(1).replace(/\.0$/, "")}k` : String(n);
}

function safeLink(url, text, className) {
  // Only http(s) links become clickable; anything else is shown as plain text.
  let ok = false;
  try {
    ok = ["http:", "https:"].includes(new URL(url).protocol);
  } catch {}
  if (!ok) return el("span", className, text);
  const a = el("a", className, text);
  a.href = url;
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  return a;
}

// --- Backend status ----------------------------------------------------------

async function checkBackend() {
  try {
    const res = await fetch(`${BACKEND_URL}/health`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    statusDot.className = "status-dot ok";
    statusDot.title = "backend: ok";
  } catch (err) {
    statusDot.className = "status-dot down";
    statusDot.title = `backend unreachable (${err.message}). Is "docker compose up" running?`;
  }
}

// --- Progress & errors -------------------------------------------------------

// Source keys -> display names, learned from get_my_interests during the run.
let sourceNames = {};

function friendlyStep(event) {
  switch (event.name) {
    case "get_my_interests":
      return "Consulting your collection notes…";
    case "fetch_headlines": {
      let source = "";
      try {
        source = JSON.parse(event.arguments).source;
      } catch {}
      return `Visiting ${sourceNames[source] ?? source ?? "a source"}…`;
    }
    case "read_article":
      return "Examining a piece up close…";
    case "publish_feed":
      return "Hanging the exhibition…";
    default:
      return "Working…";
  }
}

function showProgress(text, done = false) {
  progressText.textContent = text;
  progressEl.classList.toggle("done", done);
  progressEl.hidden = false;
}

function showError(message) {
  errorEl.textContent = message;
  errorEl.hidden = false;
}

// --- Reasoning chain ---------------------------------------------------------

function summarizeResult(result) {
  if (result.error) return `error: ${result.error}`;
  if (result.headlines) {
    const older = result.older_omitted ? ` (${result.older_omitted} older left out)` : "";
    return `${result.headlines.length} headlines from ${result.source}${older}`;
  }
  if (result.topics) return `${result.topics.length} topics, ${result.likes.length} liked, ${result.dislikes.length} disliked`;
  if (result.text !== undefined) return `${result.text.length} chars from the ${result.from}${result.truncated ? " (cut)" : ""}`;
  if (result.published !== undefined) return `published ${result.published} stories`;
  return "ok";
}

function prettyJson(raw) {
  try {
    return JSON.stringify(JSON.parse(raw), null, 2);
  } catch {
    return raw;
  }
}

function addChainItem(event) {
  const li = el("li", event.type);

  switch (event.type) {
    case "start":
      li.append(el("span", "label", "Start"), el("code", "", event.model));
      break;
    case "llm_call":
      li.append(el("span", "label", `LLM call ${event.step}`), `sending ${event.message_count} messages`);
      break;
    case "assistant":
      li.append(el("span", "label", "Assistant"), event.content);
      break;
    case "reminder":
      li.append(el("span", "label", "Reminder"), event.content);
      break;
    case "tool_call":
      if (event.arguments.length <= 60) {
        li.append(el("span", "label", `→ ${event.name}`), el("code", "", event.arguments));
      } else {
        const details = el("details");
        const summary = el("summary");
        summary.append(el("span", "label", `→ ${event.name}`), `${event.arguments.length} chars of arguments`);
        details.append(summary, el("pre", "", prettyJson(event.arguments)));
        li.append(details);
      }
      break;
    case "tool_result": {
      if (event.result.error) li.classList.add("is-error");
      const details = el("details");
      const summary = el("summary");
      summary.append(el("span", "label", `← ${event.name}`), summarizeResult(event.result));
      details.append(summary, el("pre", "", JSON.stringify(event.result, null, 2)));
      li.append(details);
      break;
    }
    default:
      return; // feed / error / stopped are shown elsewhere
  }
  chainEl.append(li);
}

// --- Votes -------------------------------------------------------------------

const SVG_NS = "http://www.w3.org/2000/svg";

function arrowIcon(direction) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(SVG_NS, "path");
  // An outlined arrow; filled in when the vote is active (see CSS).
  path.setAttribute(
    "d",
    direction === "up" ? "M12 4 L20 13 H15 V20 H9 V13 H4 Z" : "M12 20 L20 11 H15 V4 H9 V11 H4 Z",
  );
  svg.append(path);
  return svg;
}

// Saved votes, {lowercased topic: liked}. Loaded from /latest, updated on click.
let votes = {};

function paintVote(card) {
  const liked = votes[card.dataset.topic.toLowerCase()];
  card.querySelector(".vote.up").setAttribute("aria-pressed", String(liked === true));
  card.querySelector(".vote.down").setAttribute("aria-pressed", String(liked === false));
}

// Feedback is per topic, so a vote lights up every card with the same topic.
function markVote(topic, liked) {
  votes[topic.toLowerCase()] = liked;
  for (const card of feedEl.querySelectorAll(".card")) paintVote(card);
}

function flashNote(card, text) {
  const note = card.querySelector(".note");
  note.textContent = text;
  note.classList.add("show");
  clearTimeout(note._timer);
  note._timer = setTimeout(() => note.classList.remove("show"), 2500);
}

// Upvote/downvote saves the story's topic straight to the backend. No LLM involved.
async function vote(card, topic, liked) {
  const button = card.querySelector(liked ? ".vote.up" : ".vote.down");
  if (button.getAttribute("aria-pressed") === "true") return; // already saved
  try {
    const res = await fetch(`${BACKEND_URL}/feedback`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ topic, liked }),
    });
    const body = await res.json();
    if (!res.ok) throw new Error(body.detail ?? `HTTP ${res.status}`);
    markVote(topic, liked);
    flashNote(card, liked ? `Noted: more ${body.saved}` : `Noted: less ${body.saved}`);
  } catch (err) {
    flashNote(card, `Couldn't save: ${err.message}`);
  }
}

function voteButton(card, topic, liked) {
  const b = el("button", `vote ${liked ? "up" : "down"}`);
  b.type = "button";
  b.title = liked ? `More stories about ${topic}` : `Fewer stories about ${topic}`;
  b.setAttribute("aria-label", b.title);
  b.setAttribute("aria-pressed", "false");
  b.append(arrowIcon(liked ? "up" : "down"));
  b.addEventListener("click", () => vote(card, topic, liked));
  return b;
}

// --- Feed --------------------------------------------------------------------

const ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"];

function renderStory(s, index) {
  const card = el("li", "card");
  card.dataset.topic = s.topic;

  const voteBox = el("div", "votes");
  voteBox.append(voteButton(card, s.topic, true), voteButton(card, s.topic, false));

  const body = el("div", "body");

  const top = el("div", "meta-top");
  top.append(el("span", "source", s.source));
  const when = formatDate(s.published);
  if (when) top.append(` · ${when}`);

  const meta = el("div", "meta");
  meta.append(el("span", "topic", s.topic));
  if (s.points != null) meta.append(el("span", "", `${compact(s.points)} points`));
  if (s.discussion_url && s.discussion_url !== s.url) {
    const label = s.comments != null ? `${compact(s.comments)} comments` : "discussion";
    meta.append(safeLink(s.discussion_url, label));
  }
  meta.append(el("span", "note"));

  const number = el("span", "catalogue", `No. ${ROMAN[index] ?? index + 1}`);
  body.append(number, safeLink(s.url, s.title, "title"), top, el("p", "reason", s.reason), meta);
  card.append(voteBox, body);
  paintVote(card);
  return card;
}

function renderFeed(stories) {
  feedEl.replaceChildren(...stories.map((s, i) => renderStory(s, i)));
}

// --- Streaming ---------------------------------------------------------------

// The backend sends one JSON event per line. Read the body as it arrives.
async function* readEvents(response) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    let newline;
    while ((newline = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, newline).trim();
      buffer = buffer.slice(newline + 1);
      if (line) yield JSON.parse(line);
    }
  }
}

function timeAgo(iso) {
  const minutes = Math.round((Date.now() - new Date(iso)) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  return new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

function resetView() {
  errorEl.hidden = true;
  emptyEl.hidden = true;
  feedEl.replaceChildren();
  chainEl.replaceChildren();
  chainCount.textContent = "";
  chainBox.hidden = false;
  sourceNames = {};
}

// One handler for both a live run and a saved run being shown again.
// `live` is false when replaying, so there's no "Thinking…" flicker.
function handleEvent(event, counts, live) {
  addChainItem(event);
  switch (event.type) {
    case "llm_call":
      counts.llm = event.step;
      counts.fetches = 0;
      if (live) showProgress("Deliberating…");
      break;
    case "tool_call":
      counts.tools += 1;
      // One reply's tool calls run at the same time, so sum up the fetches.
      if (event.name === "fetch_headlines") counts.fetches = (counts.fetches ?? 0) + 1;
      if (live) {
        showProgress(counts.fetches > 1 ? `Visiting ${counts.fetches} sources…` : friendlyStep(event));
      }
      break;
    case "tool_result":
      if (event.result.sources) sourceNames = event.result.sources;
      break;
    case "feed":
      renderFeed(event.stories);
      chainBox.open = false;
      break;
    case "error":
    case "stopped":
      progressEl.hidden = true;
      showError(event.message);
      break;
  }
  chainCount.textContent = `· ${counts.llm} LLM calls, ${counts.tools} tool calls`;
}

// On open: show the last saved run instead of running the agent again.
async function loadLatest() {
  try {
    const res = await fetch(`${BACKEND_URL}/latest`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const body = await res.json();
    votes = {};
    for (const [topic, liked] of Object.entries(body.votes)) votes[topic.toLowerCase()] = liked;
    if (!body.run) return; // first time: keep the empty state

    resetView();
    const counts = { llm: 0, tools: 0 };
    let stories = 0;
    for (const event of body.run.events) {
      handleEvent(event, counts, false);
      if (event.type === "feed") stories = event.stories.length;
    }
    showProgress(`${stories} pieces on view · hung ${timeAgo(body.run.finished_at)}`, true);
    runBtn.textContent = "Re-curate";
  } catch {
    // Backend down: the status dot already says so; keep the empty state.
  }
}

async function runAgent() {
  runBtn.disabled = true;
  resetView();
  chainBox.open = true;
  showProgress("Opening the gallery…");
  const counts = { llm: 0, tools: 0 };

  try {
    const res = await fetch(`${BACKEND_URL}/run`, { method: "POST" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);

    let finished = false;
    for await (const event of readEvents(res)) {
      handleEvent(event, counts, true);
      if (["feed", "error", "stopped"].includes(event.type)) finished = true;
      if (event.type === "feed") {
        showProgress(`${event.stories.length} pieces on view · hung just now`, true);
      }
    }
    if (!finished) {
      progressEl.hidden = true;
      showError("The run ended unexpectedly. Check that the backend is still running.");
    }
  } catch (err) {
    progressEl.hidden = true;
    showError(
      err instanceof TypeError // fetch() throws TypeError when it can't connect
        ? `Can't reach the backend at ${BACKEND_URL}. Is "docker compose up" running?`
        : `Request failed: ${err.message}`,
    );
  } finally {
    runBtn.disabled = false;
    runBtn.textContent = "Re-curate";
  }
}

runBtn.addEventListener("click", runAgent);
checkBackend();
loadLatest();
