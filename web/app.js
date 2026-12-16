const messagesEl = document.getElementById("messages");
const timelineEl = document.getElementById("timeline");
const rosterEl = document.getElementById("roster");
const phaseDetail = document.getElementById("phaseDetail");
const input = document.getElementById("input");
const form = document.getElementById("composer");
const sendBtn = document.getElementById("send");
const modelPill = document.getElementById("modelPill");
const readyPill = document.getElementById("readyPill");
const resumeBar = document.getElementById("resumeBar");
const resumeLabel = document.getElementById("resumeLabel");
const resumeBtn = document.getElementById("resumeBtn");

const agentState = new Map();
let busy = false;
let lastRunId = null;

function addMessage(role, text, who = "") {
  const div = document.createElement("div");
  div.className = `msg ${role}`;
  if (who) {
    const w = document.createElement("span");
    w.className = "who";
    w.textContent = who;
    div.appendChild(w);
  }
  div.appendChild(document.createTextNode(text));
  messagesEl.appendChild(div);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  return div;
}

function setPhases(active) {
  document.querySelectorAll(".phase").forEach((el) => {
    el.classList.toggle("on", el.dataset.phase === active);
  });
}

function pushTimeline(tag, agent, body, tagClass) {
  const li = document.createElement("li");
  const head = document.createElement("div");
  const t = document.createElement("span");
  t.className = `tag ${tagClass || tag}`;
  t.textContent = tag;
  head.appendChild(t);
  if (agent) {
    const a = document.createElement("span");
    a.className = "agent-name";
    a.textContent = agent;
    head.appendChild(a);
  }
  li.appendChild(head);
  if (body) {
    const b = document.createElement("div");
    b.className = "body";
    b.textContent = body;
    li.appendChild(b);
  }
  timelineEl.prepend(li);
}

function renderRoster(roster) {
  rosterEl.innerHTML = "";
  for (const a of roster) {
    agentState.set(a.id, "idle");
    const li = document.createElement("li");
    li.dataset.agent = a.id;
    li.className = "idle";
    li.innerHTML = `<span class="dot"></span><span class="name">${a.label}</span><span class="role">${a.role}</span>`;
    rosterEl.appendChild(li);
  }
}

function setAgent(id, state) {
  if (!id) return;
  agentState.set(id, state);
  const li = rosterEl.querySelector(`[data-agent="${id}"]`);
  if (!li) return;
  li.classList.remove("active", "done", "idle");
  li.classList.add(state);
}

function formatToolInput(input) {
  if (!input || typeof input !== "object") return "";
  const path = input.path || input.query || input.target;
  if (path) return String(path);
  try {
    return JSON.stringify(input).slice(0, 180);
  } catch {
    return "";
  }
}

function showResume(runId, detail) {
  lastRunId = runId;
  resumeLabel.textContent = detail || `Run ${runId} paused (billing). Add credits, then Resume.`;
  resumeBar.hidden = false;
}

function hideResume() {
  resumeBar.hidden = true;
}

async function boot() {
  const res = await fetch("/api/roster");
  const data = await res.json();
  renderRoster(data.roster || []);
  modelPill.textContent = data.model || "no model";
  if (data.ready) {
    readyPill.textContent = data.temporal ? "live + temporal" : "live ready";
    readyPill.className = "pill ok";
  } else {
    readyPill.textContent = "missing API key";
    readyPill.className = "pill warn";
  }
}

function handleEvent(ev) {
  const t = ev.type;
  if (ev.run_id) lastRunId = ev.run_id;
  if (t === "session") {
    if (ev.roster) renderRoster(ev.roster);
    if (ev.model) modelPill.textContent = ev.model;
    pushTimeline(
      "session",
      null,
      `model ${ev.model}${ev.run_id ? ` · run ${ev.run_id}` : ""}${ev.resume ? " · resume" : ""}`,
      "agent"
    );
    return;
  }
  if (t === "user") {
    addMessage("user", ev.text);
    return;
  }
  if (t === "agent_start") {
    setAgent(ev.agent, "active");
    pushTimeline("agent", ev.agent, "started", "agent");
    return;
  }
  if (t === "agent_end") {
    setAgent(ev.agent, ev.stop_reason === "paused_billing" ? "active" : "done");
    pushTimeline("agent", ev.agent, `ended (${ev.stop_reason})`, "agent");
    return;
  }
  if (t === "agent_idle") {
    setAgent(ev.agent, "idle");
    return;
  }
  if (t === "phase") {
    setPhases(ev.phase);
    phaseDetail.textContent = ev.detail || `${ev.agent}: ${ev.phase}`;
    return;
  }
  if (t === "plan") {
    setPhases("plan");
    pushTimeline("plan", ev.agent, ev.text, "plan");
    return;
  }
  if (t === "act") {
    setPhases("act");
    const detail = `${ev.name} ${formatToolInput(ev.input)}`.trim();
    pushTimeline("act", ev.agent, detail, "act");
    return;
  }
  if (t === "observe") {
    setPhases("observe");
    const prefix = ev.is_error ? "error · " : "";
    pushTimeline("observe", ev.agent, `${prefix}${ev.name}: ${ev.content}`, "observe");
    return;
  }
  if (t === "assistant") {
    addMessage("assistant", ev.text, ev.agent);
    return;
  }
  if (t === "pipeline_paused") {
    showResume(ev.run_id || lastRunId, ev.message);
    phaseDetail.textContent = `Paused · run ${ev.run_id || lastRunId || "?"} · ${ev.reason || "billing"}`;
    addMessage("error", ev.message || "Paused for billing. Use Resume after adding credits.", "pipeline");
    setPhases(null);
    return;
  }
  if (t === "pipeline_done") {
    hideResume();
    if (ev.summary) addMessage("assistant", ev.summary, "pipeline");
    phaseDetail.textContent = `Done · agents: ${(ev.agents || []).join(", ") || "none"}`;
    setPhases(null);
    return;
  }
  if (t === "error") {
    addMessage("error", ev.message, "error");
    phaseDetail.textContent = "Run failed";
    return;
  }
}

async function streamEndpoint(url, body) {
  busy = true;
  sendBtn.disabled = true;
  resumeBtn.disabled = true;
  input.disabled = true;
  timelineEl.innerHTML = "";
  setPhases(null);
  phaseDetail.textContent = body.resume ? "Resuming pipeline…" : "Starting pipeline…";

  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    addMessage("error", err.detail || "Request failed", "error");
    busy = false;
    sendBtn.disabled = false;
    resumeBtn.disabled = false;
    input.disabled = false;
    return;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const chunks = buffer.split("\n\n");
    buffer = chunks.pop() || "";
    for (const chunk of chunks) {
      const line = chunk.split("\n").find((l) => l.startsWith("data: "));
      if (!line) continue;
      try {
        handleEvent(JSON.parse(line.slice(6)));
      } catch {
        /* ignore malformed */
      }
    }
  }

  busy = false;
  sendBtn.disabled = false;
  resumeBtn.disabled = false;
  input.disabled = false;
  input.focus();
}

async function runChat(message) {
  hideResume();
  await streamEndpoint("/api/chat", {
    message,
    max_turns: 10,
    max_tokens: 2500,
  });
}

async function runResume() {
  if (!lastRunId || busy) return;
  await streamEndpoint("/api/resume", {
    run_id: lastRunId,
    max_turns: 10,
    max_tokens: 2500,
    resume: true,
  });
}

form.addEventListener("submit", (e) => {
  e.preventDefault();
  if (busy) return;
  const message = input.value.trim();
  if (!message) return;
  input.value = "";
  runChat(message);
});

resumeBtn.addEventListener("click", () => {
  runResume();
});

input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    form.requestSubmit();
  }
});

boot().catch((err) => {
  readyPill.textContent = "boot failed";
  addMessage("error", String(err), "error");
});
