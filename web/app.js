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

const runPanel = document.getElementById("runPanel");
const runStatus = document.getElementById("runStatus");
const attentionEl = document.getElementById("attention");
const runResumeBtn = document.getElementById("runResume");
const runStopBtn = document.getElementById("runStop");
const runLink = document.getElementById("runLink");

const agentState = new Map();
let busy = false;
let lastRunId = null;
let lastSid = null; // id of the last event seen (file offset), for reconnect
let terminal = false; // the run reached pipeline_done or stopped
let temporalOn = false;
let pollTimer = null;
let reconnects = 0;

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
  temporalOn = !!data.temporal;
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
    if (ev.run_id) history.replaceState(null, "", `#run=${ev.run_id}`);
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
  if (t === "agent_skipped") {
    setAgent(ev.agent, "skipped");
    pushTimeline("agent", ev.agent, "skipped by the user", "agent");
    return;
  }
  if (t === "agent_retry") {
    setAgent(ev.agent, "active");
    pushTimeline(
      "agent",
      ev.agent,
      ev.continues_saved_state ? "retry: continuing saved state" : "retry: starting fresh",
      "agent"
    );
    return;
  }
  if (t === "pipeline_paused" && ev.backend === "temporal") {
    // Temporal run: the stream stays open; the Run panel has the controls.
    const label = ev.reason === "attention" ? "Needs attention" : "Paused (billing)";
    phaseDetail.textContent = `${label} · run ${ev.run_id || lastRunId || "?"}`;
    addMessage("error", ev.message || label, "pipeline");
    setPhases(null);
    refreshRun();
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
    terminal = true;
    hideResume();
    refreshRun();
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

function setBusy(on) {
  busy = on;
  sendBtn.disabled = on;
  resumeBtn.disabled = on;
  input.disabled = on;
  if (!on) input.focus();
}

async function readStream(res) {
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
      const lines = chunk.split("\n");
      const idLine = lines.find((l) => l.startsWith("id: "));
      if (idLine) lastSid = idLine.slice(4).trim();
      const line = lines.find((l) => l.startsWith("data: "));
      if (!line) continue;
      try {
        handleEvent(JSON.parse(line.slice(6)));
      } catch {
        /* ignore malformed */
      }
    }
  }
}

// After a dropped connection, pick the run up again from the last event id.
async function reconnectIfNeeded() {
  while (temporalOn && lastRunId && !terminal && reconnects < 8) {
    reconnects += 1;
    await new Promise((r) => setTimeout(r, 1000));
    phaseDetail.textContent = `Reconnecting to run ${lastRunId}…`;
    try {
      const res = await fetch(`/api/runs/${lastRunId}/events?after=${lastSid || 0}`);
      if (!res.ok) return;
      reconnects = 0;
      await readStream(res);
    } catch {
      /* try again */
    }
  }
}

async function streamEndpoint(url, body) {
  setBusy(true);
  terminal = false;
  lastSid = null;
  reconnects = 0;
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
    addMessage("error", detail(err) || "Request failed", "error");
    setBusy(false);
    return;
  }
  startPolling();
  try {
    await readStream(res);
    await reconnectIfNeeded();
  } finally {
    setBusy(false);
    refreshRun();
  }
}

// Open the live stream of a run that is already going (page reload, shared link).
async function attachRun(runId) {
  setBusy(true);
  terminal = false;
  lastRunId = runId;
  lastSid = null;
  reconnects = 0;
  timelineEl.innerHTML = "";
  try {
    const info = await fetch(`/api/runs/${runId}`);
    if (!info.ok) {
      addMessage("error", `Unknown run ${runId}`, "error");
      history.replaceState(null, "", location.pathname);
      return;
    }
    const data = await info.json();
    if (data.stage && data.stage.user_message) addMessage("user", data.stage.user_message);
    renderRun(data);
    startPolling();
    const res = await fetch(`/api/runs/${runId}/events?after=0`);
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }));
      addMessage("error", detail(err), "error");
      return;
    }
    await readStream(res);
    await reconnectIfNeeded();
  } finally {
    setBusy(false);
    refreshRun();
  }
}

function detail(err) {
  const d = err && err.detail;
  return typeof d === "string" ? d : d ? JSON.stringify(d) : "";
}

// ---- Run panel: state comes from the workflow snapshot, not from guesses ----

const SNAPSHOT_TO_ROSTER = {
  running: "active",
  completed: "done",
  failed: "failed",
  skipped: "skipped",
  paused_billing: "paused",
  stopped: "failed",
};

function startPolling() {
  if (pollTimer || !temporalOn) return;
  pollTimer = setInterval(() => {
    refreshRun();
  }, 2000);
}

function stopPolling() {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = null;
}

async function refreshRun() {
  if (!lastRunId || !temporalOn) return;
  try {
    const res = await fetch(`/api/runs/${lastRunId}`);
    if (res.ok) renderRun(await res.json());
  } catch {
    /* the next poll will retry */
  }
}

function renderRun(data) {
  const wf = data.workflow;
  if (!data.temporal || !wf) return;
  runPanel.hidden = false;

  for (const [agent, st] of Object.entries(wf.agents || {})) {
    const paused = (wf.paused_agents || []).includes(agent);
    setAgent(agent, paused ? "paused" : SNAPSHOT_TO_ROSTER[st] || "idle");
  }

  const status = wf.status;
  const labels = {
    in_progress: ["Running · " + (wf.phase || ""), ""],
    paused_billing: ["Paused: out of credits. Add credits, then Resume.", "warn"],
    needs_attention: ["Needs attention: an agent failed.", "bad"],
    completed: ["Completed.", "good"],
    stopped: ["Stopped.", "bad"],
    failed: ["Failed.", "bad"],
  };
  const [text, cls] = labels[status] || [status, ""];
  runStatus.textContent = text;
  runStatus.className = `run-status ${cls}`;

  const active = status === "in_progress" || status === "paused_billing" || status === "needs_attention";
  runResumeBtn.hidden = !(status === "paused_billing");
  runStopBtn.hidden = !active;
  if (data.temporal_ui) {
    runLink.href = data.temporal_ui;
    runLink.hidden = false;
  }

  attentionEl.innerHTML = "";
  for (const agent of wf.needs_attention || []) {
    const li = document.createElement("li");
    const who = document.createElement("div");
    who.className = "who";
    who.textContent = agent;
    const why = document.createElement("div");
    why.className = "why";
    why.textContent = (wf.failure_reasons || {})[agent] || "failed";
    const row = document.createElement("div");
    row.className = "row";
    const retry = document.createElement("button");
    retry.type = "button";
    retry.textContent = "Retry";
    retry.addEventListener("click", () => control("retry", agent, [retry, skip]));
    const skip = document.createElement("button");
    skip.type = "button";
    skip.className = "ghost";
    skip.textContent = "Skip";
    skip.addEventListener("click", () => control("skip", agent, [retry, skip]));
    row.append(retry, skip);
    li.append(who, why, row);
    attentionEl.appendChild(li);
  }

  if (!active) stopPolling();
}

async function control(action, agent, buttons) {
  if (!lastRunId) return;
  (buttons || []).forEach((b) => (b.disabled = true));
  try {
    const res = await fetch(`/api/runs/${lastRunId}/control`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, agent: agent || null }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      addMessage("error", detail(body) || `${action} failed`, "control");
    } else {
      pushTimeline("control", agent || "run", action + (body.restarted ? " (restarted from checkpoint)" : ""), "agent");
      if (body.restarted && !busy) attachRun(lastRunId);
    }
  } finally {
    (buttons || []).forEach((b) => (b.disabled = false));
    refreshRun();
  }
}

runResumeBtn.addEventListener("click", () => control("resume", null, [runResumeBtn]));
runStopBtn.addEventListener("click", () => {
  if (confirm("Stop this run? Finished PRDs are kept.")) control("stop", null, [runStopBtn]);
});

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

boot()
  .then(() => {
    const m = location.hash.match(/^#run=([A-Za-z0-9_-]{4,64})$/);
    if (m && temporalOn) attachRun(m[1]);
  })
  .catch((err) => {
    readyPill.textContent = "boot failed";
    addMessage("error", String(err), "error");
  });
