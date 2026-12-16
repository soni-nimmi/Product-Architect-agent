const messagesEl = document.getElementById("messages");
const timelineEl = document.getElementById("timeline");
const rosterEl = document.getElementById("roster");
const phaseDetail = document.getElementById("phaseDetail");
const input = document.getElementById("input");
const form = document.getElementById("composer");
const sendBtn = document.getElementById("send");
const resumeBtn = document.getElementById("resume");
const runMeta = document.getElementById("runMeta");
const modelPill = document.getElementById("modelPill");
const readyPill = document.getElementById("readyPill");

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
  li.classList.remove("active", "done", "idle", "paused");
  li.classList.add(state);
}

function showRunMeta(runId, extra = "") {
  if (!runId) {
    runMeta.hidden = true;
    return;
  }
  lastRunId = runId;
  runMeta.hidden = false;
  runMeta.textContent = `run_id: ${runId}${extra ? " · " + extra : ""}`;
}

function setResumeVisible(visible) {
  resumeBtn.hidden = !visible;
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

async function boot() {
  const res = await fetch("/api/roster");
  const data = await res.json();
  renderRoster(data.roster || []);
  modelPill.textContent = data.model || "no model";
  if (data.ready) {
    readyPill.textContent = "live ready";
    readyPill.className = "pill ok";
  } else {
    readyPill.textContent = "missing API key";
    readyPill.className = "pill warn";
  }
}

function handleEvent(ev) {
  const t = ev.type;
  if (t === "session") {
    if (ev.roster) renderRoster(ev.roster);
    if (ev.model) modelPill.textContent = ev.model;
    if (ev.run_id) showRunMeta(ev.run_id, ev.resumed ? "resumed" : "started");
    pushTimeline("session", null, `model ${ev.model} · run ${ev.run_id || "?"}`, "agent");
    return;
  }
  if (t === "user") {
    addMessage("user", ev.text);
    return;
  }
  if (t === "resume") {
    pushTimeline("resume", ev.agent, ev.detail || "resuming", "agent");
    return;
  }
  if (t === "agent_start") {
    setAgent(ev.agent, "active");
    pushTimeline("agent", ev.agent, ev.resumed ? "resumed" : "started", "agent");
    return;
  }
  if (t === "agent_end") {
    const paused = ev.status === "paused_billing" || ev.stop_reason === "paused_billing";
    setAgent(ev.agent, paused ? "paused" : "done");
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
    if (ev.run_id) showRunMeta(ev.run_id, "paused — billing");
    setResumeVisible(true);
    addMessage(
      "error",
      ev.summary || "Paused for billing/credits. Top up, then click Resume run.",
      "paused",
    );
    phaseDetail.textContent = `Paused · run_id ${ev.run_id}`;
    setPhases(null);
    return;
  }
  if (t === "pipeline_done") {
    if (ev.run_id) showRunMeta(ev.run_id, ev.status || "done");
    if (ev.status === "paused_billing") {
      setResumeVisible(true);
    } else {
      setResumeVisible(false);
    }
    if (ev.summary) addMessage("assistant", ev.summary, "pipeline");
    phaseDetail.textContent = `Done · agents: ${(ev.agents || []).join(", ") || "none"}`;
    setPhases(null);
    return;
  }
  if (t === "error") {
    if (ev.error_class === "billing" || ev.status === "paused_billing") {
      setResumeVisible(true);
      if (lastRunId) showRunMeta(lastRunId, "paused — billing");
    }
    addMessage("error", ev.message, "error");
    phaseDetail.textContent = "Run failed";
    return;
  }
}

async function readSSE(res) {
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
}

async function runChat(message) {
  busy = true;
  sendBtn.disabled = true;
  resumeBtn.disabled = true;
  input.disabled = true;
  setResumeVisible(false);
  timelineEl.innerHTML = "";
  setPhases(null);
  phaseDetail.textContent = "Starting pipeline…";

  const res = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message, max_turns: 10, max_tokens: 2500 }),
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

  await readSSE(res);

  busy = false;
  sendBtn.disabled = false;
  resumeBtn.disabled = false;
  input.disabled = false;
  input.focus();
}

async function runResume() {
  if (!lastRunId || busy) return;
  busy = true;
  sendBtn.disabled = true;
  resumeBtn.disabled = true;
  input.disabled = true;
  phaseDetail.textContent = `Resuming ${lastRunId}…`;

  const res = await fetch("/api/resume", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ run_id: lastRunId, max_turns: 10, max_tokens: 2500 }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    addMessage("error", err.detail || "Resume failed", "error");
    busy = false;
    sendBtn.disabled = false;
    resumeBtn.disabled = false;
    input.disabled = false;
    setResumeVisible(true);
    return;
  }

  await readSSE(res);

  busy = false;
  sendBtn.disabled = false;
  resumeBtn.disabled = false;
  input.disabled = false;
  input.focus();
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
