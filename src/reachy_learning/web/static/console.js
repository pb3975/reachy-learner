const profileSelect = document.querySelector("#profile-select");
const profileStatus = document.querySelector("#profile-status");
const curriculumStatus = document.querySelector("#curriculum-status");
const exportStatus = document.querySelector("#export-status");
const ASL_PRACTICE_LABEL = "Manual ASL practice";
let profiles = [];
let activeProfileId = null;
let selectedProfileId = null;
let selectionGeneration = 0;
let selectionController = null;
const profileActionControllers = new Set();

async function request(url, options = {}) {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.detail || "Request failed");
  return payload;
}

function text(selector, value) {
  const element = document.querySelector(selector);
  if (element) element.textContent = value ?? "—";
}

function escapeHtml(value) {
  return String(value).replace(/[&<>'"]/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;",
  })[character]);
}

function displayDate(value) {
  if (!value) return "Not finished";
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? value : date.toLocaleString();
}

function title(value) {
  return String(value || "").replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function selectedProfile() {
  return profiles.find((item) => item.id === selectedProfileId) || null;
}

function setBusy(element, busy) {
  element.disabled = busy;
  element.setAttribute("aria-busy", String(busy));
}

function cancelProfileActions() {
  profileActionControllers.forEach((controller) => controller.abort());
  profileActionControllers.clear();
}

function beginProfileAction() {
  const action = {
    generation: selectionGeneration,
    profileId: selectedProfileId,
    controller: new AbortController(),
  };
  profileActionControllers.add(action.controller);
  return action;
}

function finishProfileAction(action) {
  profileActionControllers.delete(action.controller);
}

function profileActionIsCurrent(action) {
  return action.generation === selectionGeneration && action.profileId === selectedProfileId;
}

function renderProfileSelectors() {
  profileSelect.replaceChildren(...profiles.map((profile) => {
    const option = document.createElement("option");
    option.value = String(profile.id);
    option.textContent = `${profile.nickname}${profile.active ? " · active" : ""}${profile.archived ? " · archived" : ""}`;
    return option;
  }));
  if (selectedProfileId !== null) profileSelect.value = String(selectedProfileId);
  const replacement = document.querySelector("#archive-replacement");
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = "Choose replacement";
  replacement.replaceChildren(placeholder, ...profiles
    .filter((profile) => !profile.archived && profile.id !== selectedProfileId)
    .map((profile) => {
      const option = document.createElement("option");
      option.value = String(profile.id);
      option.textContent = profile.nickname;
      return option;
    }));
  const profile = selectedProfile();
  document.querySelector("#rename-nickname").value = profile?.nickname || "";
  document.querySelector("#rename-profile-form").querySelectorAll("input, button").forEach((control) => {
    control.disabled = !profile || profile.archived;
    control.setAttribute("aria-busy", "false");
  });
  const activate = document.querySelector("#activate-profile");
  activate.disabled = !profile || profile.active || profile.archived;
  activate.setAttribute("aria-busy", "false");
  const archive = document.querySelector("#archive-profile");
  archive.disabled = !profile || profile.archived;
  archive.setAttribute("aria-busy", "false");
  const exportButton = document.querySelector("#export-data");
  exportButton.disabled = !profile;
  exportButton.setAttribute("aria-busy", "false");
}

async function refreshProfiles(preferredId = selectedProfileId, action = null, allowProfileChange = false) {
  const payload = await request("/api/parent/profiles", action ? { signal: action.controller.signal } : {});
  if (action && !profileActionIsCurrent(action)) return false;
  profiles = payload.profiles;
  activeProfileId = payload.active_profile_id;
  const preferred = profiles.find((item) => item.id === preferredId);
  selectedProfileId = preferred?.id ?? activeProfileId ?? profiles[0]?.id ?? null;
  if (action && allowProfileChange) action.profileId = selectedProfileId;
  renderProfileSelectors();
  if (selectedProfileId !== null) await loadSelectedProfile({ advanceGeneration: !action });
  return !action || profileActionIsCurrent(action);
}

function renderMastery(items) {
  const chart = document.querySelector("#mastery-chart");
  chart.innerHTML = items.length ? items.map((item) => {
    const percentage = Math.round(item.mastery_score * 100);
    return `<div class="mastery-bar" role="progressbar" tabindex="0" aria-label="${escapeHtml(item.domain)} ${escapeHtml(item.display_name)} mastery ${percentage} percent" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percentage}"><span>${escapeHtml(title(item.domain))} · ${escapeHtml(item.display_name)}</span><div class="progress-track"><div class="progress-fill" style="width:${percentage}%"></div></div><strong>${percentage}%</strong></div>`;
  }).join("") : '<p class="muted">No scored attempts yet.</p>';
  const body = document.querySelector("#mastery-table tbody");
  body.innerHTML = items.length ? items.map((item) => `<tr><td>${escapeHtml(title(item.domain))}</td><td>${escapeHtml(item.display_name)}</td><td>${Math.round(item.mastery_score * 100)}%</td><td>${item.correct_attempts}</td><td>${item.attempts}</td><td>${escapeHtml(displayDate(item.last_practiced))}</td></tr>`).join("") : '<tr><td colspan="6">No scored attempts yet.</td></tr>';
}

function statusLabel(session) {
  return session.completion_label || title(session.completion_status);
}

function renderSessions(items, generation, profileId) {
  const body = document.querySelector("#sessions-table tbody");
  body.innerHTML = items.length ? items.map((session) => `<tr><td>${escapeHtml(displayDate(session.started_at))}</td><td>${escapeHtml(title(session.lesson_type))}</td><td>${escapeHtml(statusLabel(session))}</td><td>${session.scored.math.correct_attempts}/${session.scored.math.attempts}</td><td>${session.scored.phonics.correct_attempts}/${session.scored.phonics.attempts}</td><td>${session.scored.geography ? `${session.scored.geography.correct_attempts}/${session.scored.geography.attempts}` : "—"}</td><td>${session.self_reported_practice.asl.manual_practice_count}${session.self_reported_practice.asl.skip_count === null ? " · skips unavailable" : ` · ${session.self_reported_practice.asl.skip_count} skips`}</td><td><button type="button" data-session-id="${session.session_id}">Details</button></td></tr>`).join("") : '<tr><td colspan="8">No sessions match these filters.</td></tr>';
  body.querySelectorAll("[data-session-id]").forEach((button) => button.addEventListener("click", () => loadSessionDetail(Number(button.dataset.sessionId), generation, profileId)));
}

const CONFIRMATION_LABELS = { typed: "Typed", tap: "Tap after speech", voice_echo: "Voice (echoed)", voice_yes: "Voice (said yes)" };

function interpreterLabel(item) {
  if (!item.interpreter_source) return "—";
  const confidence = typeof item.confidence === "number" ? ` ${Math.round(item.confidence * 100)}%` : "";
  return `${title(item.interpreter_source)}${confidence}`;
}

function renderAttempts(items) {
  const body = document.querySelector("#attempts-table tbody");
  body.innerHTML = items.length ? items.map((item) => `<tr><td>${escapeHtml(displayDate(item.created_at))}</td><td>${escapeHtml(title(item.domain))}</td><td>${escapeHtml(title(item.skill))}</td><td>${escapeHtml(title(item.result))}</td><td>${escapeHtml(item.submitted_answer)}</td><td>${escapeHtml(item.expected_answer)}</td><td>${escapeHtml(item.transcript || "—")}</td><td>${escapeHtml(CONFIRMATION_LABELS[item.confirmation] || title(item.confirmation || "typed"))}</td><td>${escapeHtml(interpreterLabel(item))}</td></tr>`).join("") : '<tr><td colspan="9">No scored attempts yet.</td></tr>';
}

function renderAsl(items) {
  const body = document.querySelector("#asl-table tbody");
  body.innerHTML = items.length ? items.map((item) => `<tr><td>${escapeHtml(displayDate(item.practiced_at))}</td><td>${escapeHtml(item.letter)}</td><td>${escapeHtml(title(item.outcome))}</td><td>${escapeHtml(title(item.confirmation_method))}</td></tr>`).join("") : '<tr><td colspan="4">No manual ASL practice yet.</td></tr>';
}

function renderCurriculum(configuration, archived) {
  document.querySelectorAll("input[name='enabled']").forEach((input) => { input.checked = configuration.enabled_lessons.includes(input.value); });
  document.querySelector("#default-lesson").value = configuration.default_lesson;
  document.querySelector("#math-items").value = configuration.mixed.math_items;
  document.querySelector("#phonics-items").value = configuration.mixed.phonics_items;
  document.querySelector("#geography-items").value = configuration.mixed.geography_items ?? 0;
  document.querySelector("#geography-naming").checked = Boolean(configuration.geography?.naming);
  document.querySelector("#asl-items").value = configuration.mixed.asl_items;
  document.querySelector("#review-items").value = configuration.mixed.review_items;
  document.querySelectorAll("input[name='break']").forEach((input) => { input.checked = configuration.mixed.breaks_after.includes(input.value); });
  document.querySelector("#curriculum-form").querySelectorAll("input, select, button").forEach((control) => { control.disabled = archived; });
  curriculumStatus.textContent = archived ? "Archived profiles are read-only." : "";
}

function renderDashboard(dashboard, generation, profileId) {
  text("#selected-nickname", dashboard.learner.nickname);
  renderMastery(dashboard.mastery);
  renderSessions(dashboard.sessions, generation, profileId);
  renderAttempts(dashboard.attempt_history);
  renderAsl(dashboard.asl_practice_history);
  document.querySelector("#session-detail").innerHTML = '<p class="muted">Choose session details to inspect one session.</p>';
}

async function loadSelectedProfile({ advanceGeneration = true } = {}) {
  if (selectedProfileId === null) return;
  if (advanceGeneration) {
    selectionGeneration += 1;
    cancelProfileActions();
    curriculumStatus.textContent = "";
    exportStatus.textContent = "";
  }
  const generation = selectionGeneration;
  const profileId = selectedProfileId;
  selectionController?.abort();
  selectionController = new AbortController();
  const query = new URLSearchParams({ lesson_type: document.querySelector("#lesson-filter").value, range: document.querySelector("#range-filter").value });
  profileStatus.textContent = "Loading learner data…";
  try {
    const dashboard = await request(`/api/parent/learners/${profileId}/dashboard?${query}`, { signal: selectionController.signal });
    if (generation !== selectionGeneration || profileId !== selectedProfileId) return;
    renderDashboard(dashboard, generation, profileId);
    const profile = selectedProfile();
    const curriculum = await request(`/api/parent/learners/${profileId}/curriculum`, { signal: selectionController.signal });
    if (generation !== selectionGeneration || profileId !== selectedProfileId) return;
    renderCurriculum(curriculum, Boolean(profile?.archived));
    profileStatus.textContent = "";
  } catch (error) {
    if (error.name !== "AbortError" && generation === selectionGeneration) profileStatus.textContent = error.message;
  }
}

async function loadSessionDetail(sessionId, generation, profileId) {
  const detail = document.querySelector("#session-detail");
  detail.textContent = "Loading session details…";
  try {
    const session = await request(`/api/parent/learners/${profileId}/sessions/${sessionId}`);
    if (generation !== selectionGeneration || profileId !== selectedProfileId) return;
    const mixed = session.mixed ? `<p><strong>Mixed segments:</strong> ${escapeHtml(JSON.stringify(session.mixed.segments))}</p><p><strong>Review:</strong> ${escapeHtml(JSON.stringify(session.mixed.review))}</p>` : "";
    detail.innerHTML = `<h3>${escapeHtml(title(session.lesson_type))} session ${session.session_id}</h3><p><strong>${escapeHtml(statusLabel(session))}</strong> · ${escapeHtml(displayDate(session.started_at))} to ${escapeHtml(displayDate(session.ended_at))}</p><p>Scored math ${session.scored.math.correct_attempts}/${session.scored.math.attempts}; scored phonics ${session.scored.phonics.correct_attempts}/${session.scored.phonics.attempts}; scored geography ${session.scored.geography ? `${session.scored.geography.correct_attempts}/${session.scored.geography.attempts}` : "—"}.</p><p>Manual ASL practice: ${session.self_reported_practice.asl.manual_practice_count}. ASL is not scored.</p><p>Question seed: ${session.seed === null || session.seed === undefined ? "not recorded (session predates per-session seeds)" : `<code>${escapeHtml(String(session.seed))}</code> — replay it with the developer view`}</p>${mixed}`;
  } catch (error) {
    if (generation === selectionGeneration && profileId === selectedProfileId) detail.textContent = error.message;
  }
}

profileSelect.addEventListener("change", () => {
  selectedProfileId = Number(profileSelect.value);
  renderProfileSelectors();
  loadSelectedProfile();
});
document.querySelector("#lesson-filter").addEventListener("change", loadSelectedProfile);
document.querySelector("#range-filter").addEventListener("change", loadSelectedProfile);

document.querySelector("#create-profile-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector("button");
  const action = beginProfileAction();
  setBusy(button, true);
  profileStatus.textContent = "Creating profile…";
  try {
    const payload = await request("/api/parent/profiles", { method: "POST", body: JSON.stringify({ nickname: document.querySelector("#new-nickname").value }), signal: action.controller.signal });
    if (!profileActionIsCurrent(action)) return;
    document.querySelector("#new-nickname").value = "";
    if (await refreshProfiles(payload.profile.id, action, true)) profileStatus.textContent = "Profile created.";
  } catch (error) {
    if (error.name !== "AbortError" && profileActionIsCurrent(action)) profileStatus.textContent = error.message;
  } finally {
    if (profileActionIsCurrent(action)) setBusy(button, false);
    finishProfileAction(action);
  }
});

document.querySelector("#rename-profile-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector("button");
  const action = beginProfileAction();
  const profileId = selectedProfileId;
  setBusy(button, true);
  try {
    await request(`/api/parent/profiles/${profileId}`, { method: "PATCH", body: JSON.stringify({ nickname: document.querySelector("#rename-nickname").value }), signal: action.controller.signal });
    if (await refreshProfiles(profileId, action)) profileStatus.textContent = "Nickname updated.";
  } catch (error) {
    if (error.name !== "AbortError" && profileActionIsCurrent(action)) profileStatus.textContent = error.message;
  } finally {
    if (profileActionIsCurrent(action)) renderProfileSelectors();
    finishProfileAction(action);
  }
});

document.querySelector("#activate-profile").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  const action = beginProfileAction();
  const profileId = selectedProfileId;
  setBusy(button, true);
  try {
    await request(`/api/parent/profiles/${profileId}/activate`, { method: "POST", signal: action.controller.signal });
    if (await refreshProfiles(profileId, action)) profileStatus.textContent = "The child view now uses this learner.";
  } catch (error) {
    if (error.name !== "AbortError" && profileActionIsCurrent(action)) profileStatus.textContent = error.message;
  } finally {
    if (profileActionIsCurrent(action)) renderProfileSelectors();
    finishProfileAction(action);
  }
});

document.querySelector("#archive-profile").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  const profileId = selectedProfileId;
  const action = beginProfileAction();
  const replacementValue = document.querySelector("#archive-replacement").value;
  setBusy(button, true);
  try {
    await request(`/api/parent/profiles/${profileId}/archive`, { method: "POST", body: JSON.stringify({ replacement_id: replacementValue ? Number(replacementValue) : null }), signal: action.controller.signal });
    if (await refreshProfiles(profileId, action)) profileStatus.textContent = "Profile archived. Learning history was preserved.";
  } catch (error) {
    if (error.name !== "AbortError" && profileActionIsCurrent(action)) profileStatus.textContent = error.message;
  } finally {
    if (profileActionIsCurrent(action)) renderProfileSelectors();
    finishProfileAction(action);
  }
});

document.querySelector("#curriculum-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector("button[type='submit']");
  const action = beginProfileAction();
  setBusy(button, true);
  curriculumStatus.textContent = "Saving…";
  const profileId = selectedProfileId;
  const enabled = [...document.querySelectorAll("input[name='enabled']:checked")].map((input) => input.value);
  const breaks = [...document.querySelectorAll("input[name='break']:checked")].map((input) => input.value);
  const payload = { enabled_lessons: enabled, default_lesson: document.querySelector("#default-lesson").value, mixed: { math_items: Number(document.querySelector("#math-items").value), phonics_items: Number(document.querySelector("#phonics-items").value), geography_items: Number(document.querySelector("#geography-items").value), asl_items: Number(document.querySelector("#asl-items").value), review_items: Number(document.querySelector("#review-items").value), breaks_after: breaks }, geography: { naming: document.querySelector("#geography-naming").checked } };
  try {
    const saved = await request(`/api/parent/learners/${profileId}/curriculum`, { method: "PUT", body: JSON.stringify(payload), signal: action.controller.signal });
    if (profileActionIsCurrent(action)) {
      renderCurriculum(saved, Boolean(selectedProfile()?.archived));
      curriculumStatus.textContent = "Curriculum saved.";
    }
  } catch (error) {
    if (error.name !== "AbortError" && profileActionIsCurrent(action)) curriculumStatus.textContent = error.message;
  } finally {
    if (profileActionIsCurrent(action)) {
      button.disabled = Boolean(selectedProfile()?.archived);
      button.setAttribute("aria-busy", "false");
    }
    finishProfileAction(action);
  }
});

document.querySelector("#export-data").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  const profile = selectedProfile();
  if (!profile) return;
  const action = beginProfileAction();
  setBusy(button, true);
  exportStatus.textContent = "Preparing local export…";
  try {
    const response = await fetch(`/api/parent/learners/${profile.id}/export`, { signal: action.controller.signal });
    if (!profileActionIsCurrent(action)) return;
    if (!response.ok) throw new Error((await response.json()).detail || "Export failed");
    const blob = await response.blob();
    if (!profileActionIsCurrent(action)) return;
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = `reachy-learner-${profile.slug}.zip`;
    link.click();
    URL.revokeObjectURL(link.href);
    exportStatus.textContent = "Export downloaded.";
  } catch (error) {
    if (error.name !== "AbortError" && profileActionIsCurrent(action)) exportStatus.textContent = error.message;
  } finally {
    if (profileActionIsCurrent(action)) setBusy(button, false);
    finishProfileAction(action);
  }
});

function resultLabel(data) {
  const latest = [...(data.event_log || [])].reverse().find((item) => ["answer_evaluated", "asl_practice_self_reported", "question_skipped", "asl_card_skipped"].includes(item.event));
  if (latest?.event === "answer_evaluated") return latest.correct ? "Correct" : "Incorrect";
  if (latest?.event === "asl_practice_self_reported") return "Self-reported practice";
  if (["question_skipped", "asl_card_skipped"].includes(latest?.event)) return "Skipped";
  return "—";
}

function renderDiagnostic(data) {
  const presentation = data.presentation?.active;
  const ready = !presentation || ["completed", "interrupted"].includes(presentation.lifecycle);
  const isScored = ["math", "phonics", "geography"].includes(data.active_domain);
  const canContinue = ["SEGMENT_TRANSITION", "BREAK", "REVIEW_INTRODUCTION"].includes(data.state);
  text("#state", data.state); text("#lesson-type", data.lesson_type); text("#active-domain", data.active_domain); text("#current-segment", data.current_segment); text("#behavior", data.robot_behavior); text("#result", resultLabel(data)); text("#spoken-output", data.speech?.text); text("#presentation-revision", presentation?.revision); text("#presentation-lifecycle", presentation?.lifecycle); text("#presentation-queue", data.presentation?.queue_depth ?? 0); text("#voice-profile", data.voice_profile ? JSON.stringify(data.voice_profile) : null); text("#resolved-voice", data.presentation?.resolved_browser_voice ? JSON.stringify(data.presentation.resolved_browser_voice) : "Not reported yet"); text("#presentation-diagnostic", data.presentation?.last_error?.detail || data.presentation?.last_interruption?.reason); text("#question", data.question?.prompt); text("#asl-card", data.asl_card ? `${data.asl_card.letter} · ${data.asl_card.id}` : null); text("#expected", data.question?.expected_answer); text("#submitted", data.submitted_answer); text("#mixed-plan", data.mixed_plan ? JSON.stringify(data.mixed_plan) : null); text("#segment-progress-console", data.segment_progress ? JSON.stringify(data.segment_progress) : null); text("#review-queue", data.review_queue?.length ? data.review_queue.map((item) => item.identity).join(" → ") : null);
  document.querySelector("[data-command='confirm']").disabled = !ready || data.active_domain !== "asl" || data.state !== "WAITING_FOR_CONFIRMATION";
  document.querySelector("#console-continue").disabled = !ready || !canContinue;
  document.querySelector("[data-command='skip']").disabled = !ready || !["WAITING_FOR_ANSWER", "WAITING_FOR_CONFIRMATION"].includes(data.state);
  document.querySelector("[data-command='repeat']").disabled = !ready || !presentation;
  document.querySelector("[data-presentation-command='pause']").disabled = presentation?.lifecycle !== "speaking";
  document.querySelector("[data-presentation-command='resume']").disabled = presentation?.lifecycle !== "paused";
  document.querySelector("[data-presentation-command='stop']").disabled = !["queued", "speaking", "paused"].includes(presentation?.lifecycle);
  document.querySelectorAll("[data-command='correct'], [data-command='incorrect'], [data-command='hint'], #speech-form input, #speech-form button").forEach((element) => { element.disabled = !ready || !isScored || data.state !== "WAITING_FOR_ANSWER"; });
  document.querySelector("#events").innerHTML = data.event_log?.length ? [...data.event_log].reverse().map((item) => `<li><strong>${escapeHtml(item.event)}</strong></li>`).join("") : '<li class="muted">Start a session to see events.</li>';
}

function renderAudioBoard(board) {
  const button = document.querySelector("#reset-audio");
  if (!board) {
    text("#audio-board", "No Reachy audio board on this server.");
    button.disabled = true;
    return;
  }
  const dsp = board.dsp_responding === null ? "unknown" : board.dsp_responding ? "responding" : "NOT responding (halted)";
  const probed = board.probed_seconds_ago === null ? "" : ` · probed ${Math.round(board.probed_seconds_ago)} s ago`;
  const streak = ` · silent captures in a row: ${board.capture_silent_streak}`;
  const last = board.last_reset ? ` · last reset: ${board.last_reset.outcome} (${Math.round(board.last_reset.at_seconds_ago)} s ago)` : "";
  text("#audio-board", `DSP ${dsp}${probed}${streak}${last}${board.last_probe_error ? ` · ${board.last_probe_error}` : ""}`);
  button.disabled = !board.available || board.resetting;
}

function renderPresence(presence) {
  if (!presence) { text("#presence", "No presence adapters on this server."); return; }
  const moves = presence.moves || {};
  const tracking = presence.tracking;
  const idle = presence.idle;
  const parts = [
    `head owner: ${presence.arbiter?.owner || "free"}`,
    `moves ${moves.enabled ? "on" : "off"} · catalog ${moves.catalog_size ?? 0}${moves.current ? ` · playing ${moves.current}` : ""} · played ${moves.played ?? 0} · failures ${moves.failures ?? 0}`,
    tracking ? `tracking ${tracking.tracking ? "on" : "off"}${tracking.enabled ? "" : " (disabled)"} · faces ${tracking.faces ?? 0}${tracking.bearing ? ` · bearing yaw ${tracking.bearing.yaw_degrees}° pitch ${tracking.bearing.pitch_degrees}°` : ""} · aims ${tracking.aims ?? 0}${tracking.last_error ? ` · ${tracking.last_error}` : ""}` : "tracking off",
    idle ? `idle life ${idle.enabled ? "on" : "off"} · played ${idle.played}${idle.last ? ` · last ${idle.last}` : ""}` : "idle life off",
  ];
  if (presence.errors?.length) parts.push(presence.errors.join(" | "));
  text("#presence", parts.join(" · "));
}

function renderDeviceDiagnostic(data) {
  renderAudioBoard(data.audio_board);
  renderPresence(data.presence);
  const connections = data.transport?.connections || [];
  const summary = connections.length
    ? connections.map((item) => `${item.client_id}: ${item.lifecycle}, sent r${item.last_sent_revision ?? "—"}, ack r${item.last_acknowledged_revision ?? "—"}, retries ${item.retry_count}`).join(" | ")
    : data.enabled ? "Emulator enabled; no device connected." : "Emulator transport disabled.";
  text("#device-transport", summary);
}

async function refreshDiagnostics() {
  try {
    const [state, device] = await Promise.all([request("/api/state?developer=true"), request("/api/device/diagnostics")]);
    renderDiagnostic(state); renderDeviceDiagnostic(device); document.querySelector("#connection").textContent = "Connected";
  }
  catch (_) { document.querySelector("#connection").textContent = "Reconnecting"; }
}

async function emulationRequest(url, body = null) {
  try {
    const options = { method: "POST" };
    if (body) options.body = JSON.stringify(body);
    const result = await request(url, options);
    text("#device-transport", JSON.stringify(result));
  } catch (error) { text("#device-transport", error.message); }
}
document.querySelector("#reset-audio").addEventListener("click", async () => {
  const button = document.querySelector("#reset-audio");
  const status = document.querySelector("#audio-reset-status");
  if (!window.confirm("Soft-reboot Reachy's audio board? Sound stops for about 12 seconds. Only do this when the DSP is not responding.")) return;
  setBusy(button, true);
  status.textContent = "Resetting the audio board…";
  try {
    const result = await request("/api/parent/audio/reset", { method: "POST" });
    const messages = { healthy: "The audio board was already healthy; nothing was changed.", rebooted: "Audio board rebooted and its DSP is responding again.", still_halted: "The board still does not respond; unplug the robot USB cable and retry.", unavailable: "The board rejected the reset; re-plug the robot USB cable and try again." };
    status.textContent = messages[result.outcome] || result.outcome;
    renderAudioBoard(result.audio_board);
  } catch (error) {
    status.textContent = error.message;
  } finally {
    setBusy(button, false);
  }
});
document.querySelector("#fake-speaker-start").addEventListener("click", () => emulationRequest("/api/emulation/speaker/start"));
document.querySelector("#fake-speaker-complete").addEventListener("click", () => emulationRequest("/api/emulation/speaker/complete"));
document.querySelector("#fake-microphone-start").addEventListener("click", () => emulationRequest("/api/emulation/microphone/start"));
document.querySelector("#fake-microphone-inject").addEventListener("click", () => emulationRequest("/api/emulation/microphone/inject", { fixture_id: "four" }));
document.querySelector("#simulated-asl-letter").addEventListener("click", () => emulationRequest("/api/emulation/asl/observe", { kind: "candidate_letter", candidate_letter: "A" }));

document.querySelectorAll("[data-command]").forEach((button) => button.addEventListener("click", async () => {
  const command = button.dataset.command;
  const url = command === "start" ? "/api/session/start?developer=true" : command === "stop" ? "/api/session/stop?developer=true" : command === "continue" ? "/api/session/continue?developer=true" : command === "confirm" ? "/api/asl/confirm?developer=true" : `/api/control/${command}?developer=true`;
  const options = { method: "POST" };
  if (command === "start") options.body = JSON.stringify({ learner: selectedProfile()?.slug, lesson_type: button.dataset.lesson || "math" });
  try {
    if (command === "confirm") { const state = await request("/api/state?developer=true"); if (!state.asl_card) return; options.body = JSON.stringify({ activity_id: state.asl_card.id }); }
    renderDiagnostic(await request(url, options));
  } catch (error) { profileStatus.textContent = error.message; }
}));
document.querySelectorAll("[data-presentation-command]").forEach((button) => button.addEventListener("click", async () => { try { renderDiagnostic(await request(`/api/presentation/control/${button.dataset.presentationCommand}?developer=true`, { method: "POST" })); } catch (error) { profileStatus.textContent = error.message; } }));
document.querySelector("#speech-form").addEventListener("submit", async (event) => { event.preventDefault(); const input = document.querySelector("#speech-input"); try { renderDiagnostic(await request("/api/answer?developer=true", { method: "POST", body: JSON.stringify({ answer: input.value }) })); input.value = ""; } catch (error) { profileStatus.textContent = error.message; } });

window.parentPortal = { loadSelectedProfile, refreshProfiles, get selectionGeneration() { return selectionGeneration; }, get selectedProfileId() { return selectedProfileId; } };
refreshProfiles().catch((error) => { profileStatus.textContent = error.message; });
refreshDiagnostics();
window.setInterval(refreshDiagnostics, 1000);


// ---- Voice preview -----------------------------------------------------------
const voicePlayer = document.querySelector("#voice-player");
function playPreview(url) {
  voicePlayer.hidden = false;
  voicePlayer.src = `${url}${url.includes("?") ? "&" : "?"}t=${Date.now()}`;
  voicePlayer.play().catch(() => {});
}

async function loadVoices() {
  try {
    const data = await request("/api/parent/voices");
    const active = data.active
      ? `${data.active.engine}${data.active.voice ? ` · ${data.active.voice}` : ""}${data.active.engine === "cached" ? ` · ${data.active.clips} cached sentences, ${data.active.misses} fallback uses` : ""}`
      : `speech output: ${data.speech_output} (no Reachy speaker on this server)`;
    text("#voice-active", `Active: ${active}`);
    const list = document.querySelector("#voice-list");
    list.replaceChildren();
    data.cached_voices.forEach((voice) => {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = `Preview ${voice.voice}${voice.active ? " (active)" : ""}`;
      button.disabled = !voice.preview_ready;
      button.addEventListener("click", () => playPreview(`/api/parent/voices/preview?voice=${encodeURIComponent(voice.voice)}`));
      item.append(button, ` ${voice.engine}, ${voice.clips} sentences`);
      list.append(item);
    });
    (data.sound_cues?.names || []).forEach((name) => {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = `Cue: ${name}${data.sound_cues.enabled ? "" : " (cues off)"}`;
      button.addEventListener("click", () => playPreview(`/api/parent/voices/preview?cue=${encodeURIComponent(name)}`));
      item.append(button);
      list.append(item);
    });
    if (!data.cached_voices.length) {
      const item = document.createElement("li");
      item.className = "muted";
      item.textContent = "No cached voices on this server.";
      list.append(item);
    }
    const form = document.querySelector("#piper-preview-form");
    form.hidden = !data.piper.preview_available;
    if (data.piper.speaker_id !== null) document.querySelector("#piper-speaker").value = data.piper.speaker_id;
  } catch (error) {
    text("#voice-active", `Voice information unavailable: ${error.message}`);
  }
}

document.querySelector("#piper-preview-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const speaker = Number(document.querySelector("#piper-speaker").value);
  playPreview(`/api/parent/voices/preview?speaker_id=${speaker}`);
});
loadVoices();


// ---- Moves preview -------------------------------------------------------------
async function playMove(name) {
  const status = document.querySelector("#moves-play-status");
  status.textContent = `Playing ${name}…`;
  document.querySelectorAll("#moves-list button").forEach((button) => setBusy(button, true));
  try {
    const result = await request(`/api/parent/moves/play?name=${encodeURIComponent(name)}`, { method: "POST" });
    status.textContent = `${result.move.name} played${result.sound_played ? " with its sound" : ""}.`;
    renderRecentMoves(result.state);
  } catch (error) {
    status.textContent = error.message;
  } finally {
    document.querySelectorAll("#moves-list button").forEach((button) => setBusy(button, false));
  }
}

function renderRecentMoves(state) {
  const recent = state?.moves?.recent || [];
  text("#moves-recent", recent.length ? `Last moves: ${recent.slice(-6).reverse().map((item) => `${item.move} (${item.reason}, ${item.outcome})`).join(" · ")}` : "No moves played yet.");
}

async function loadMoves() {
  try {
    const data = await request("/api/parent/moves");
    const list = document.querySelector("#moves-list");
    list.replaceChildren();
    if (!data.catalog) {
      text("#moves-status", data.enabled ? "Move catalog unavailable." : "Recorded moves are off on this server (REACHY_BUDDY_MOVES=off).");
      renderRecentMoves(data.state);
      return;
    }
    const moments = data.catalog.moments || {};
    const byMove = {};
    Object.entries(moments).forEach(([moment, names]) => names.forEach((name) => { (byMove[name] = byMove[name] || []).push(moment); }));
    text("#moves-status", `${data.moves.length} allowlisted moves${data.enabled ? "" : " (moves off)"} · moments on: ${(data.state?.moves?.enabled_moments || []).join(", ") || "none"}`);
    data.moves.forEach((move) => {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = `Play ${move.name}`;
      button.disabled = !data.enabled;
      button.addEventListener("click", () => playMove(move.name));
      const m = move.measurement;
      item.append(button, ` ${move.duration_seconds} s${move.sound ? `, sound ${move.sound_seconds} s` : ""} · ${(byMove[move.name] || []).join("/") || "unassigned"} · lift ${m.head_z_mm} mm, roll ${m.roll_degrees}°, pitch ${m.pitch_degrees}°, yaw ${m.yaw_degrees}°, antennas ${m.antenna_rad} rad`);
      list.append(item);
    });
    renderRecentMoves(data.state);
  } catch (error) {
    text("#moves-status", `Move information unavailable: ${error.message}`);
  }
}
loadMoves();
