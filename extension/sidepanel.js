const BACKEND_URL = "http://127.0.0.1:8000";

const statusEl = document.getElementById("status");
const form = document.getElementById("ask");
const questionEl = document.getElementById("question");
const askBtn = document.getElementById("ask-btn");
const errorEl = document.getElementById("error");
const chainSection = document.getElementById("chain-section");
const chainEl = document.getElementById("chain");
const feedSection = document.getElementById("feed-section");
const feedEl = document.getElementById("feed");

// Everything shown comes from the web or the LLM, so use textContent, never innerHTML.

async function checkBackend() {
  try {
    const res = await fetch(`${BACKEND_URL}/health`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const body = await res.json();
    statusEl.textContent =
      body.status === "ok" ? "backend: ok" : "backend: unexpected reply";
  } catch (err) {
    statusEl.textContent = `backend: unreachable (${err.message}). Is "docker compose up" running?`;
  }
}

function showError(message) {
  errorEl.textContent = message;
  errorEl.hidden = false;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// --- Reasoning chain ---------------------------------------------------------

function summarizeResult(result) {
  if (result.error) return `error: ${result.error}`;
  if (result.headlines) return `${result.headlines.length} headlines from ${result.source}`;
  if (result.topics) return `${result.topics.length} topics, ${result.likes.length} likes, ${result.dislikes.length} dislikes`;
  if (result.text !== undefined) return `${result.text.length} chars from the ${result.from}${result.truncated ? " (cut)" : ""}`;
  if (result.saved) return `saved: ${result.liked ? "more" : "less"} "${result.saved}"`;
  if (result.published !== undefined) return `published ${result.published} stories`;
  return "ok";
}

function addChainItem(event) {
  const li = el("li", event.type);

  switch (event.type) {
    case "start":
      li.append(el("span", "label", "Start"), `model ${event.model}`);
      break;
    case "llm_call":
      li.append(
        el("span", "label", `LLM call ${event.step}`),
        `sending ${event.message_count} messages`,
      );
      break;
    case "assistant":
      li.append(el("span", "label", "Assistant:"), event.content);
      break;
    case "reminder":
      li.append(el("span", "label", "Reminder sent:"), event.content);
      break;
    case "tool_call":
      li.append(el("span", "label", `→ ${event.name}`), event.arguments);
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
      return; // feed / error / stopped are handled elsewhere
  }
  chainEl.append(li);
}

// --- Feed --------------------------------------------------------------------

function safeLink(url, text) {
  // Only http(s) links become clickable; anything else is shown as plain text.
  let ok = false;
  try {
    ok = ["http:", "https:"].includes(new URL(url).protocol);
  } catch {}
  if (!ok) return el("span", "", text);
  const a = el("a", "", text);
  a.href = url;
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  return a;
}

function renderFeed(stories) {
  feedEl.replaceChildren();
  for (const s of stories) {
    const li = el("li");
    li.append(safeLink(s.url, s.title), " ", el("span", "source", `(${s.source})`));
    li.append(el("span", "reason", s.reason));
    feedEl.append(li);
  }
  feedSection.hidden = false;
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

async function runAgent(question) {
  askBtn.disabled = true;
  errorEl.hidden = true;
  chainEl.replaceChildren();
  feedEl.replaceChildren();
  feedSection.hidden = true;
  chainSection.hidden = false;

  try {
    const res = await fetch(`${BACKEND_URL}/run`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);

    for await (const event of readEvents(res)) {
      addChainItem(event);
      if (event.type === "feed") renderFeed(event.stories);
      if (event.type === "error" || event.type === "stopped") showError(event.message);
    }
  } catch (err) {
    showError(`Request failed: ${err.message}`);
  } finally {
    askBtn.disabled = false;
  }
}

form.addEventListener("submit", (e) => {
  e.preventDefault();
  runAgent(questionEl.value.trim());
});

checkBackend();
