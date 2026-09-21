const PROTOCOL_VERSION = 1;
const LOGICAL_SIZE = 480;
// Canonical learner-facing labels (see reachy_learning/display/labels.py).
// The server copy served by /api/device/config replaces this literal at start.
const DEFAULT_LABELS = {
  "max_label_length": 24,
  "actions": {
    "choose_lesson": "Choose a lesson",
    "repeat": "Hear it again",
    "hint": "Give me a hint",
    "skip": "Skip this one",
    "continue": "Ready",
    "confirm_asl": "I made the sign",
    "stop": "Stop"
  },
  "lessons": {
    "math": "Number games",
    "phonics": "Letter sounds",
    "geography": "Map games",
    "asl": "Hand letters",
    "mixed": "Mixed adventure"
  },
  "segments": {
    "math": "Number games",
    "phonics": "Letter sounds",
    "geography": "Map games",
    "asl": "Hand letters",
    "review": "Review time"
  },
  "frame_kinds": {
    "lesson_choice": "Choose a lesson",
    "question": "Your question",
    "hint_feedback": "A helpful hint",
    "asl_reference_card": "Make this sign",
    "segment_transition": "Next adventure",
    "break": "Wiggle break",
    "review": "Review time",
    "session_summary": "Great work!",
    "interrupted_error": "Let's pause"
  },
  "lifecycles": {
    "idle": "Waiting to start",
    "queued": "Getting ready",
    "speaking": "Reachy is speaking",
    "paused": "Paused",
    "completed": "Your turn",
    "interrupted": "Stopped",
    "error": "Needs a grown-up"
  },
  "overlays": {
    "connecting": {
      "title": "Connecting",
      "detail": "Looking for the lesson."
    },
    "reconnecting": {
      "title": "Reconnecting",
      "detail": "The lesson is safe. Please wait."
    },
    "offline": {
      "title": "Offline",
      "detail": "The lesson is safe. Please wait."
    },
    "timed_out": {
      "title": "Connection timed out",
      "detail": "The lesson is safe. Please wait."
    },
    "setup": {
      "title": "USB setup",
      "detail": "Ask a grown-up to finish setup."
    },
    "needs_attention": {
      "title": "Let's get help",
      "detail": "Ask a grown-up to check Reachy."
    },
    "paused": {
      "title": "Paused",
      "detail": "Reachy will continue soon."
    },
    "stopped": {
      "title": "Let's pause",
      "detail": "Reachy stopped talking."
    }
  }
};
let labels = DEFAULT_LABELS;
const stage = document.querySelector("#device-stage");
const screen = document.querySelector("#device-screen");
const modeSelect = document.querySelector("#mode");
const connectionOverlay = document.querySelector("#connection-overlay");
const clientId = sessionStorage.getItem("reachy-device-client") || `esp32-${crypto.randomUUID?.() || Date.now()}`;
sessionStorage.setItem("reachy-device-client", clientId);
document.querySelector("#client-id").textContent = clientId;

const queryMode = new URLSearchParams(location.search).get("mode");
if (["touch", "display_only"].includes(queryMode)) modeSelect.value = queryMode;
let mode = modeSelect.value;
let socket = null;
let frame = null;
let lastAction = null;
let reconnectAttempts = 0;
let reconnectTimer = null;
let intentionalDisconnect = false;
let lastAckRevision = null;
let reconnectBaseMilliseconds = null;
let reconnectMaxMilliseconds = null;
let serverLifecycle = "disconnected";

function resizeDevice() {
  const availableWidth = Math.max(280, Math.min(LOGICAL_SIZE, innerWidth - 28));
  const availableHeight = innerWidth <= 880 ? LOGICAL_SIZE : Math.max(300, innerHeight - 116);
  const scale = Math.min(availableWidth / LOGICAL_SIZE, availableHeight / LOGICAL_SIZE);
  stage.style.width = `${LOGICAL_SIZE * scale}px`;
  stage.style.height = `${LOGICAL_SIZE * scale}px`;
  screen.style.transform = `scale(${scale})`;
}
addEventListener("resize", resizeDevice);
resizeDevice();

function overlayFor(state) {
  const key = ({ connecting: "connecting", recovering: "reconnecting", disconnected: "offline", "stale/timed-out": "timed_out" })[state] || "offline";
  return labels.overlays[key];
}

function connectionState(state, detail = "") {
  document.querySelector("#connection-state").textContent = state;
  document.querySelector("#connection-detail").textContent = detail || "—";
  const offline = !["connected", "recovering"].includes(state);
  connectionOverlay.hidden = !offline;
  const overlay = overlayFor(state);
  document.querySelector("#overlay-title").textContent = overlay.title;
  document.querySelector("#overlay-detail").textContent = overlay.detail;
}

function setResult(value) { document.querySelector("#transport-result").textContent = value || "—"; }
function actionLabel(action) { return labels.actions[action] || action; }
function lessonLabel(lesson) { return labels.lessons[lesson] || lesson; }
function kindTitle(kind) { return labels.frame_kinds[kind] || "Learning time"; }
function lifecycleStatus(lifecycle) { return labels.lifecycles[lifecycle] || "Learning time"; }

function renderLifecycleCard(current) {
  const card = document.querySelector("#lifecycle-card");
  const title = document.querySelector("#lifecycle-title");
  const detail = document.querySelector("#lifecycle-detail");
  if (current.lifecycle === "paused") {
    title.textContent = labels.overlays.paused.title;
    detail.textContent = labels.overlays.paused.detail;
    card.hidden = false;
  } else if (current.lifecycle === "error") {
    title.textContent = labels.overlays.needs_attention.title;
    detail.textContent = current.error || labels.overlays.needs_attention.detail;
    card.hidden = false;
  } else if (current.lifecycle === "interrupted" || current.kind === "interrupted_error") {
    title.textContent = labels.overlays.stopped.title;
    detail.textContent = current.error || labels.overlays.stopped.detail;
    card.hidden = false;
  } else {
    card.hidden = true;
  }
}

function renderVisual(activity, assets) {
  const visual = document.querySelector("#device-visual");
  visual.replaceChildren();
  visual.classList.remove("dense");
  if (!activity) { visual.textContent = "●‿●"; return; }
  const values = activity.visual_values || [];
  visual.classList.toggle("dense", (activity.visual_kind === "objects" && Number(values[1]) > 6)
    || (activity.visual_kind === "choice" && values.length > 2)
    || activity.visual_kind === "sequence");
  if (activity.visual_kind === "asl_hand" && assets?.[0]?.startsWith("asl_letter_")) {
    const letter = assets[0].slice(-1);
    const image = document.createElement("img");
    image.src = `/static/asl/letter-${letter}.png`;
    image.alt = `Local ASL reference for ${values[0] || letter.toUpperCase()}`;
    visual.append(image);
  } else if (activity.visual_kind === "objects") {
    // Counts run to fifteen; the firmware lays those out as three rows of five.
    const count = Math.min(15, Math.max(1, Number(values[1]) || 1));
    visual.textContent = Array.from({ length: count }, () => values[0] || "●").join(" ");
  }
  else if (activity.visual_kind === "choice") visual.textContent = values.join(values.length === 2 ? "  or  " : "   ");
  else if (activity.visual_kind === "sequence") visual.textContent = `${values.join("   ")}   ?`;
  else if (activity.visual_kind === "equation") visual.textContent = values.join(" ");
  else if (["picture_word", "cvc_word"].includes(activity.visual_kind)) visual.textContent = values.slice(0, 2).join("  ");
  else if (["picture_choice", "place_picture"].includes(activity.visual_kind)) renderGeography(visual, activity.visual_kind, values);
  else visual.textContent = values[0] || "●‿●";
}

// Geography: the first value names a local picture (state outline, flag, map,
// landmark), the rest are the choice cards in spoken order; the emulator draws
// the same picture + cards layout the firmware does.
function renderGeography(visual, kind, values) {
  const name = String(values[0] || "");
  const row = document.createElement("div");
  row.className = "geo-row";
  if (/^[a-z0-9-]{1,24}$/.test(name)) {
    const image = document.createElement("img");
    image.className = "geo-picture";
    image.src = `/static/geography/${name}.${name.startsWith("landmark-") ? "jpg" : "png"}`;
    image.alt = "";
    row.append(image);
  }
  if (kind === "place_picture") {
    const label = document.createElement("span");
    label.className = "geo-name";
    label.textContent = String(values[1] || "");
    row.append(label);
  } else {
    const cards = document.createElement("div");
    cards.className = "geo-cards";
    values.slice(1, 4).forEach((choice) => {
      const card = document.createElement("span");
      card.textContent = String(choice);
      cards.append(card);
    });
    row.append(cards);
  }
  visual.append(row);
}

function sendAction(action, lessonType = null, revision = frame?.revision, actionId = crypto.randomUUID?.() || `action-${Date.now()}`) {
  if (mode === "display_only" || socket?.readyState !== WebSocket.OPEN || !frame) return;
  const message = { protocol_version: PROTOCOL_VERSION, type: "action", action_id: actionId, revision, action };
  if (lessonType) message.lesson_type = lessonType;
  lastAction = message;
  socket.send(JSON.stringify(message));
}

function renderActions(current) {
  const container = document.querySelector("#device-actions");
  container.replaceChildren();
  if (mode === "display_only") return;
  if (current.actions.includes("choose_lesson")) {
    current.available_lessons.forEach((lesson) => {
      const button = document.createElement("button");
      button.textContent = lessonLabel(lesson);
      button.addEventListener("click", () => sendAction("choose_lesson", lesson));
      container.append(button);
    });
    return;
  }
  current.actions.forEach((action) => {
    const button = document.createElement("button");
    button.textContent = actionLabel(action);
    if (action === "stop") button.classList.add("danger");
    button.addEventListener("click", () => sendAction(action));
    container.append(button);
  });
}

function renderFrame(next) {
  if (frame && next.revision < frame.revision) { setResult(`Ignored stale frame r${next.revision}`); return; }
  frame = next;
  document.querySelector("#frame-revision").textContent = `r${next.revision}`;
  document.querySelector("#last-frame").textContent = `r${next.revision} · ${next.kind} · ${next.lifecycle}`;
  document.querySelector("#device-kind").textContent = kindTitle(next.kind);
  document.querySelector("#lifecycle-status").textContent = lifecycleStatus(next.lifecycle);
  document.querySelector("#device-text").textContent = next.display_text;
  const error = document.querySelector("#device-error");
  error.hidden = !next.error; error.textContent = next.error || "";
  const progress = document.querySelector("#progress");
  progress.hidden = !next.progress;
  if (next.progress) {
    document.querySelector("#progress-label").textContent = next.progress.label;
    document.querySelector("#progress-count").textContent = `${next.progress.current}/${next.progress.total}`;
  }
  renderVisual(next.activity, next.assets);
  renderActions(next);
  renderLifecycleCard(next);
}

function acknowledgeFrame(revision) {
  if (document.querySelector("#drop-ack").checked || document.querySelector("#timeout-transport").checked) return;
  const delay = document.querySelector("#delay-ack").checked ? 1400 : 0;
  setTimeout(() => {
    if (socket?.readyState !== WebSocket.OPEN) return;
    socket.send(JSON.stringify({ protocol_version: PROTOCOL_VERSION, type: "frame_ack", revision }));
  }, delay);
}

function scheduleReconnect() {
  if (intentionalDisconnect || reconnectTimer) return;
  if (reconnectBaseMilliseconds === null || reconnectMaxMilliseconds === null) {
    connectionState("disconnected", "Reconnect configuration is unavailable.");
    return;
  }
  const delay = reconnectDelayForAttempt(reconnectAttempts);
  reconnectAttempts += 1;
  document.querySelector("#reconnect-count").textContent = reconnectAttempts;
  connectionState("recovering", `Retrying in ${delay} ms…`);
  reconnectTimer = setTimeout(() => { reconnectTimer = null; connect(); }, delay);
}

function connect() {
  if (reconnectBaseMilliseconds === null || reconnectMaxMilliseconds === null) return;
  clearTimeout(reconnectTimer); reconnectTimer = null;
  intentionalDisconnect = false;
  connectionState(reconnectAttempts ? "recovering" : "connecting", "Waiting for a full-state sync…");
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${scheme}://${location.host}/ws/device`);
  socket.addEventListener("open", () => socket.send(JSON.stringify({ protocol_version: PROTOCOL_VERSION, type: "hello", client_id: clientId, mode })));
  socket.addEventListener("message", (event) => {
    const message = JSON.parse(event.data);
    if (message.type === "frame") {
      const renderingLifecycle = ["connecting", "recovering"].includes(serverLifecycle)
        ? serverLifecycle
        : "connected";
      connectionState(renderingLifecycle, "Rendering full state; waiting for acknowledgement…");
      renderFrame(message.frame);
      acknowledgeFrame(message.frame.revision);
    } else if (message.type === "frame_ack_result") {
      if (message.accepted || message.duplicate) {
        lastAckRevision = message.revision;
        document.querySelector("#last-ack").textContent = `r${lastAckRevision}`;
        serverLifecycle = message.lifecycle || "connected";
        connectionState(serverLifecycle);
        reconnectAttempts = 0;
        document.querySelector("#reconnect-count").textContent = reconnectAttempts;
      }
    } else if (message.type === "heartbeat" && !document.querySelector("#timeout-transport").checked) {
      socket.send(JSON.stringify({ protocol_version: PROTOCOL_VERSION, type: "heartbeat", revision: frame?.revision || 0 }));
      connectionState(serverLifecycle === "connected" ? "connected" : "recovering");
    } else if (message.type === "heartbeat_ack") {
      serverLifecycle = message.lifecycle || serverLifecycle;
      connectionState(serverLifecycle);
    } else if (message.type === "diagnostic") {
      serverLifecycle = message.lifecycle;
      connectionState(message.lifecycle, message.detail);
    } else if (message.type === "action_result") {
      setResult(message.accepted ? `Action accepted; now r${message.revision}` : message.duplicate ? "Duplicate action ignored" : message.error);
    } else if (message.type === "error") setResult(message.detail);
  });
  socket.addEventListener("close", () => { connectionState("disconnected"); scheduleReconnect(); });
  socket.addEventListener("error", () => connectionState("stale/timed-out", "Transport error; the lesson remains intact."));
}

modeSelect.addEventListener("change", () => { mode = modeSelect.value; intentionalDisconnect = true; socket?.close(); setTimeout(connect, 0); });
document.querySelector("#disconnect").addEventListener("click", () => { intentionalDisconnect = true; clearTimeout(reconnectTimer); reconnectTimer = null; socket?.close(); connectionState("disconnected"); });
document.querySelector("#reconnect").addEventListener("click", connect);
document.querySelector("#stale-action").addEventListener("click", () => { const action = frame?.actions.find((item) => item !== "choose_lesson" && item !== "stop") || "stop"; sendAction(action, null, Math.max(0, (frame?.revision || 0) - 1)); });
document.querySelector("#duplicate-action").addEventListener("click", () => { if (mode === "touch" && lastAction && socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(lastAction)); });
document.querySelector("#timeout-transport").addEventListener("change", (event) => { if (!event.target.checked && socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ protocol_version: PROTOCOL_VERSION, type: "heartbeat", revision: frame?.revision || 0 })); });

function reconnectDelayForAttempt(attempt) {
  return Math.min(reconnectMaxMilliseconds, reconnectBaseMilliseconds * (2 ** attempt));
}

window.reachyEmulatorDiagnostics = {
  reconnectDelayForAttempt,
  get reconnectBaseMilliseconds() { return reconnectBaseMilliseconds; },
  get reconnectMaxMilliseconds() { return reconnectMaxMilliseconds; },
};

async function initializeTransport() {
  const response = await fetch("/api/device/config");
  if (!response.ok) throw new Error("Could not load device reconnect configuration");
  const configuration = await response.json();
  reconnectBaseMilliseconds = configuration.reconnect_base_seconds * 1000;
  reconnectMaxMilliseconds = configuration.reconnect_max_seconds * 1000;
  if (configuration.labels?.actions && configuration.labels?.overlays) labels = configuration.labels;
  connect();
}

initializeTransport().catch((error) => {
  connectionState("disconnected", error.message);
  setResult(error.message);
});
