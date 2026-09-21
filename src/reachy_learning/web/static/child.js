const idle = document.querySelector("#idle-content");
const lesson = document.querySelector("#lesson-content");
const summary = document.querySelector("#summary-content");
const activityContent = document.querySelector("#activity-content");
const pauseContent = document.querySelector("#pause-content");
const feedback = document.querySelector("#feedback");
const microphoneButton = document.querySelector("#microphone");
const streamTalkButton = document.querySelector("#stream-talk");
const microphoneStatus = document.querySelector("#microphone-status");
const scoredAnswerControls = document.querySelector("#scored-answer-controls");
const answerInput = document.querySelector("#answer");
const answerSubmit = document.querySelector("#answer-submit");
const aslConfirmation = document.querySelector("#asl-confirmation");
const aslConfirmButton = document.querySelector("#asl-confirm");
const aslConfirmStatus = document.querySelector("#asl-confirm-status");
const continueButton = document.querySelector("#continue");
const continueStatus = document.querySelector("#continue-status");
const repeatButton = document.querySelector("#repeat");
const voiceControls = document.querySelector("#voice-controls");
const pauseVoiceButton = document.querySelector("#pause-voice");
const resumeVoiceButton = document.querySelector("#resume-voice");
const stopVoiceButton = document.querySelector("#stop-voice");
const voiceStatus = document.querySelector("#voice-status");
const hintButton = document.querySelector("#hint");
const skipButton = document.querySelector("#skip");

// Canonical learner-facing labels (see reachy_learning/display/labels.py).
// The server copy served by /api/child/config replaces this literal at start.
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

const PAUSE_STATES = new Set(["SEGMENT_TRANSITION", "BREAK", "REVIEW_INTRODUCTION"]);
const TERMINAL_PRESENTATION_STATES = new Set(["completed", "interrupted"]);
const clientId = window.crypto?.randomUUID?.() || `child-${Date.now()}-${Math.random()}`;
let microphoneAvailable = false;
let fakeMicrophoneEnabled = false;
let serverMicrophone = "browser";
let streamingSpeechEnabled = false;
let reachyMicrophoneState = "idle";
let speechOwner = "browser";
let mediaRecorder = null;
let microphoneStream = null;
let recordingGeneration = 0;
let discardRecording = false;
let selectedLessonType = "math";
let activeDomain = null;
let currentAslCardId = null;
let currentState = "IDLE";
let activePresentation = null;
let voiceProfile = null;
let currentUtterance = null;
let speechGeneration = 0;
let speechWatchdog = null;
let speechWatchdogDeadline = null;
let speechWatchdogRemaining = null;
let speechWatchdogHandler = null;
let localSpeechLifecycle = null;
let startingRevision = null;
let presentationDiagnostic = null;
let childConfigGeneration = 0;
let childConfiguration = null;
let autoListenEnabled = false;
let voiceConfirmation = "tap";
let voiceTurn = null;
let proposalText = null;
let currentQuestionId = null;

function applyLabels(catalog) {
  if (!catalog?.actions || !catalog?.lessons || !catalog?.segments) return;
  labels = catalog;
  continueButton.textContent = labels.actions.continue;
  aslConfirmButton.textContent = labels.actions.confirm_asl;
  hintButton.textContent = labels.actions.hint;
  skipButton.textContent = labels.actions.skip;
  repeatButton.textContent = `🔊 ${labels.actions.repeat}`;
  document.querySelectorAll("[data-start-lesson]").forEach((button) => {
    const name = labels.lessons[button.dataset.startLesson];
    if (name) button.querySelector("strong").textContent = name;
  });
}

function applyChildConfiguration(configuration) {
  childConfiguration = configuration;
  document.querySelector("#active-learner").textContent = `Learning with ${configuration.learner.nickname}`;
  applyLabels(configuration.labels);
  const enabled = new Set(configuration.curriculum.enabled_lessons);
  document.querySelectorAll("[data-start-lesson]").forEach((button) => {
    button.hidden = !enabled.has(button.dataset.startLesson);
    const isDefault = button.dataset.startLesson === configuration.curriculum.default_lesson;
    button.classList.toggle("default-choice", isDefault);
    button.setAttribute("aria-label", `${button.querySelector("strong").textContent}${isDefault ? " (default)" : ""}`);
  });
  if (!enabled.has(selectedLessonType)) selectedLessonType = configuration.curriculum.default_lesson;
  fakeMicrophoneEnabled = Boolean(configuration.emulation?.fake_microphone);
  serverMicrophone = configuration.emulation?.microphone || (fakeMicrophoneEnabled ? "fake" : "browser");
  speechOwner = configuration.emulation?.speech_owner || "browser";
  streamingSpeechEnabled = Boolean(configuration.emulation?.streaming_speech);
  autoListenEnabled = Boolean(configuration.emulation?.auto_listen);
  voiceConfirmation = configuration.emulation?.voice_confirmation || "tap";
  streamTalkButton.hidden = !streamingSpeechEnabled;
  if (fakeMicrophoneEnabled) {
    microphoneAvailable = true;
    microphoneStatus.textContent = "Fake Reachy microphone ready; deterministic fixtures only.";
    updateActionGating();
  }
}

function reachyMicrophoneEnabled() {
  return serverMicrophone === "reachy";
}

function reachyMicrophoneBusy() {
  return reachyMicrophoneEnabled() && ["listening", "processing"].includes(reachyMicrophoneState);
}

async function refreshChildConfiguration() {
  const generation = ++childConfigGeneration;
  try {
    const configuration = await request("/api/child/config");
    if (generation !== childConfigGeneration) return;
    applyChildConfiguration(configuration);
  } catch (_) { /* Keep the last safe configuration and retry. */ }
}

function presentationIsGating() {
  return Boolean(activePresentation) && !TERMINAL_PRESENTATION_STATES.has(activePresentation.lifecycle);
}

const SCORED_DOMAINS = new Set(["math", "phonics", "geography"]);

function isScoredActivity() {
  return SCORED_DOMAINS.has(activeDomain) && currentState === "WAITING_FOR_ANSWER";
}

async function request(url, options = {}) {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.detail || "Something went wrong");
  return payload;
}

function updateStreamTalkButton() {
  streamTalkButton.hidden = !streamingSpeechEnabled;
  const streaming = streamSocket?.readyState === WebSocket.OPEN;
  streamTalkButton.disabled = !streamingSpeechEnabled
    || (!streaming && (!isScoredActivity() || presentationIsGating()));
  streamTalkButton.classList.toggle("recording", streaming);
  streamTalkButton.textContent = streaming ? "■ Done talking" : "🎧 Talk from this device";
}

function updateMicrophoneButton() {
  updateStreamTalkButton();
  const recording = mediaRecorder?.state === "recording" || reachyMicrophoneState === "listening";
  microphoneButton.disabled = !isScoredActivity()
    || !microphoneAvailable
    || presentationIsGating()
    || reachyMicrophoneState === "processing";
  microphoneButton.classList.toggle("recording", recording);
  if (fakeMicrophoneEnabled) {
    microphoneButton.textContent = "🎙️ Start fake capture";
  } else if (reachyMicrophoneEnabled()) {
    microphoneButton.textContent = reachyMicrophoneState === "listening"
      ? "■ Stop listening"
      : reachyMicrophoneState === "processing" ? "… Listening carefully" : "🎙️ Talk to Reachy";
  } else {
    microphoneButton.textContent = recording ? "■ Stop and transcribe" : "🎙️ Start talking";
  }
}

function updateAslConfirmationButton() {
  const awaiting = activeDomain === "asl"
    && currentState === "WAITING_FOR_CONFIRMATION"
    && Boolean(currentAslCardId);
  aslConfirmButton.disabled = !awaiting || presentationIsGating();
  if (activeDomain === "asl") {
    aslConfirmStatus.textContent = presentationIsGating()
      ? "Listen first, then try it."
      : "Make the hand letter, then tap the button.";
  }
}

function updateVoiceControls() {
  const lifecycle = activePresentation?.lifecycle;
  const hasEvent = Boolean(activePresentation);
  voiceControls.hidden = !hasEvent;
  repeatButton.hidden = !hasEvent || !TERMINAL_PRESENTATION_STATES.has(lifecycle);
  repeatButton.disabled = repeatButton.hidden;
  pauseVoiceButton.hidden = lifecycle !== "speaking";
  pauseVoiceButton.disabled = pauseVoiceButton.hidden;
  resumeVoiceButton.hidden = lifecycle !== "paused";
  resumeVoiceButton.disabled = resumeVoiceButton.hidden;
  stopVoiceButton.hidden = !["queued", "speaking", "paused"].includes(lifecycle);
  stopVoiceButton.disabled = stopVoiceButton.hidden;
  voiceStatus.textContent = presentationDiagnostic || (hasEvent
    ? `Voice ${lifecycle}. Presentation ${activePresentation.revision}.`
    : "Voice is ready.");
}

function updateActionGating() {
  const transition = PAUSE_STATES.has(currentState);
  const inputReady = !presentationIsGating();
  if (inputReady && microphoneAvailable && microphoneStatus.textContent.startsWith("Reachy is speaking")) {
    microphoneStatus.textContent = "Ready when you are.";
  }
  const scoredReady = isScoredActivity() && inputReady;
  answerInput.disabled = !scoredReady;
  answerSubmit.disabled = !scoredReady;
  hintButton.disabled = !scoredReady;
  skipButton.disabled = transition || !inputReady
    || !["WAITING_FOR_ANSWER", "WAITING_FOR_CONFIRMATION"].includes(currentState);
  continueButton.disabled = !transition || !inputReady;
  continueStatus.textContent = inputReady
    ? "Ready when you are!"
    : "Listen first, then tap Ready.";
  updateVoiceControls();
  updateMicrophoneButton();
  updateAslConfirmationButton();
}

function clearSpeechWatchdog() {
  if (speechWatchdog !== null) window.clearTimeout(speechWatchdog);
  speechWatchdog = null;
  speechWatchdogDeadline = null;
  speechWatchdogRemaining = null;
  speechWatchdogHandler = null;
}

function armSpeechWatchdog(milliseconds, handler = speechWatchdogHandler) {
  if (speechWatchdog !== null) window.clearTimeout(speechWatchdog);
  speechWatchdogRemaining = Math.max(1, milliseconds);
  speechWatchdogDeadline = Date.now() + speechWatchdogRemaining;
  speechWatchdogHandler = handler;
  speechWatchdog = window.setTimeout(() => {
    const callback = speechWatchdogHandler;
    speechWatchdog = null;
    speechWatchdogDeadline = null;
    speechWatchdogRemaining = null;
    speechWatchdogHandler = null;
    callback?.();
  }, speechWatchdogRemaining);
}

function suspendSpeechWatchdog() {
  if (speechWatchdog === null || speechWatchdogDeadline === null) return;
  speechWatchdogRemaining = Math.max(1, speechWatchdogDeadline - Date.now());
  window.clearTimeout(speechWatchdog);
  speechWatchdog = null;
  speechWatchdogDeadline = null;
}

function resumeSpeechWatchdog() {
  if (speechWatchdog !== null || speechWatchdogRemaining === null
      || speechWatchdogHandler === null) return;
  armSpeechWatchdog(speechWatchdogRemaining, speechWatchdogHandler);
}

function stopTracks(stream) {
  stream?.getTracks().forEach((track) => track.stop());
}

async function discardActiveRecording(reason = "Recording stopped while Reachy speaks.") {
  if (streamSocket) stopStreamingCapture();
  const recorder = mediaRecorder;
  const stream = microphoneStream;
  recordingGeneration += 1;
  discardRecording = true;
  stopTracks(stream);
  microphoneStream = null;
  if (recorder?.state === "recording") {
    await new Promise((resolve) => {
      recorder.addEventListener("stop", resolve, { once: true });
      recorder.stop();
      window.setTimeout(resolve, 500);
    });
  }
  if (mediaRecorder === recorder) mediaRecorder = null;
  microphoneStatus.textContent = reason;
  updateActionGating();
}

function cancelLocalSpeech() {
  speechGeneration += 1;
  clearSpeechWatchdog();
  currentUtterance = null;
  localSpeechLifecycle = null;
  startingRevision = null;
  window.speechSynthesis?.cancel?.();
}

function voiceDiagnostic(voice, selection) {
  return {
    name: voice?.name || null,
    lang: voice?.lang || null,
    local_service: voice ? Boolean(voice.localService) : null,
    default: voice ? Boolean(voice.default) : null,
    selection,
  };
}

function deterministicVoiceSelection(voices, profile) {
  const stable = [...voices].sort((left, right) => (
    String(left.name).localeCompare(String(right.name))
    || String(left.lang).localeCompare(String(right.lang))
    || Number(Boolean(right.localService)) - Number(Boolean(left.localService))
  ));
  if (profile.preferred_voice_name) {
    const exact = stable.find((voice) => voice.name === profile.preferred_voice_name);
    if (exact) return { voice: exact, diagnostic: voiceDiagnostic(exact, "exact_override") };
  }
  const locale = profile.locale.toLowerCase();
  const localEnglish = stable.filter((voice) => (
    voice.localService && String(voice.lang).toLowerCase().startsWith("en")
  ));
  localEnglish.sort((left, right) => {
    const leftLang = String(left.lang).toLowerCase();
    const rightLang = String(right.lang).toLowerCase();
    return Number(rightLang === locale) - Number(leftLang === locale)
      || Number(Boolean(right.default)) - Number(Boolean(left.default))
      || leftLang.localeCompare(rightLang)
      || String(left.name).localeCompare(String(right.name));
  });
  if (localEnglish.length) {
    return {
      voice: localEnglish[0],
      diagnostic: voiceDiagnostic(localEnglish[0], "local_english"),
    };
  }
  return { voice: null, diagnostic: voiceDiagnostic(null, "browser_default") };
}

async function resolveBrowserVoice(profile, waitMilliseconds = 800) {
  if (!window.speechSynthesis || !window.SpeechSynthesisUtterance) {
    return { unavailable: true, voice: null, diagnostic: voiceDiagnostic(null, "browser_default") };
  }
  let voices = window.speechSynthesis.getVoices();
  if (!voices.length) {
    voices = await new Promise((resolve) => {
      let settled = false;
      const finish = () => {
        if (settled) return;
        settled = true;
        window.speechSynthesis.removeEventListener?.("voiceschanged", changed);
        resolve(window.speechSynthesis.getVoices());
      };
      const changed = () => finish();
      window.speechSynthesis.addEventListener?.("voiceschanged", changed, { once: true });
      window.setTimeout(finish, waitMilliseconds);
    });
  }
  return { unavailable: false, ...deterministicVoiceSelection(voices, profile) };
}

window.reachyVoiceDiagnostics = { deterministicVoiceSelection, resolveBrowserVoice };

async function acknowledgePresentation(action, revision, extras = {}) {
  return request("/api/presentation/ack", {
    method: "POST",
    body: JSON.stringify({ revision, action, client_id: clientId, ...extras }),
  });
}

async function failSpeech(revision, detail) {
  if (activePresentation?.revision !== revision) return;
  cancelLocalSpeech();
  voiceStatus.textContent = `${detail} The activity is still available.`;
  try { render(await acknowledgePresentation("error", revision, { detail })); }
  catch (_) { /* A newer revision already owns the turn. */ }
}

async function beginQueuedPresentation(event) {
  if (localSpeechLifecycle === "starting" && startingRevision === event.revision) return;
  cancelLocalSpeech();
  localSpeechLifecycle = "starting";
  startingRevision = event.revision;
  await discardActiveRecording();
  if (activePresentation?.revision !== event.revision || activePresentation.lifecycle !== "queued") return;
  const resolution = await resolveBrowserVoice(voiceProfile);
  if (activePresentation?.revision !== event.revision) return;
  if (resolution.unavailable) {
    await failSpeech(event.revision, "Browser speech synthesis is unavailable.");
    return;
  }
  const generation = ++speechGeneration;
  let started;
  try {
    started = await acknowledgePresentation("start", event.revision, {
      resolved_voice: resolution.diagnostic,
    });
    if (!started.presentation_acknowledgement?.accepted) return;
    activePresentation = started.presentation.active;
  } catch (error) {
    localSpeechLifecycle = null;
    voiceStatus.textContent = `Another display owns this voice turn. ${error.message}`;
    return;
  }
  if (generation !== speechGeneration || activePresentation?.revision !== event.revision) return;
  let utterance;
  try {
    utterance = new SpeechSynthesisUtterance(event.spoken_text);
  } catch (error) {
    await failSpeech(event.revision, `Browser speech error: ${error.message || "could not create utterance"}.`);
    return;
  }
  utterance.revision = event.revision;
  utterance.lang = voiceProfile.locale;
  utterance.rate = voiceProfile.rate;
  utterance.pitch = voiceProfile.pitch;
  utterance.volume = voiceProfile.volume;
  if (resolution.voice) utterance.voice = resolution.voice;
  currentUtterance = utterance;
  startingRevision = null;
  localSpeechLifecycle = "speaking";
  microphoneStatus.textContent = "Reachy is speaking. The microphone will wait.";
  utterance.onend = async () => {
    if (generation !== speechGeneration || currentUtterance !== utterance) return;
    clearSpeechWatchdog();
    currentUtterance = null;
    localSpeechLifecycle = null;
    try { render(await acknowledgePresentation("complete", event.revision)); }
    catch (_) { /* Stale completion must not affect a newer event. */ }
  };
  utterance.onerror = (speechError) => {
    if (generation !== speechGeneration || currentUtterance !== utterance) return;
    failSpeech(event.revision, `Browser speech error: ${speechError.error || "unknown"}.`);
  };
  try {
    window.speechSynthesis.speak(utterance);
  } catch (error) {
    await failSpeech(event.revision, `Browser speech error: ${error.message || "could not start"}.`);
    return;
  }
  const wordCount = event.spoken_text.trim().split(/\s+/).length;
  const estimated = Math.max(4000, wordCount * 900);
  const serverBound = Math.max(1000, Number(started.presentation.watchdog_seconds || 20) * 1000 - 250);
  armSpeechWatchdog(Math.min(estimated, serverBound), () => {
    if (generation === speechGeneration && currentUtterance === utterance) {
      failSpeech(event.revision, "Voice playback timed out.");
    }
  });
  updateActionGating();
}

function syncLocalSpeechToServer(event) {
  if (!event) {
    cancelLocalSpeech();
    return;
  }
  if (currentUtterance?.revision && currentUtterance.revision !== event.revision) cancelLocalSpeech();
  if (event.lifecycle === "queued") {
    beginQueuedPresentation(event);
  } else if (event.lifecycle === "paused" && localSpeechLifecycle === "speaking") {
    window.speechSynthesis.pause();
    localSpeechLifecycle = "paused";
    suspendSpeechWatchdog();
  } else if (event.lifecycle === "speaking" && localSpeechLifecycle === "paused") {
    window.speechSynthesis.resume();
    localSpeechLifecycle = "speaking";
    resumeSpeechWatchdog();
  } else if (TERMINAL_PRESENTATION_STATES.has(event.lifecycle) && currentUtterance) {
    cancelLocalSpeech();
  }
}

// Geography pictures are local static files named by the question's picture
// identifier (never a URL from the server); the choice cards repeat the names
// the prompt says aloud, in the same order, so "the second one" is unambiguous.
function geographyPictureSource(visual) {
  const name = String(visual.picture || "");
  if (!/^[a-z0-9-]{1,24}$/.test(name)) return null;
  const extension = name.startsWith("landmark-") ? "jpg" : "png";
  return `/static/geography/${name}.${extension}`;
}

function renderGeographyVisual(container, visual) {
  container.replaceChildren();
  const figure = document.createElement("div");
  figure.className = `geo-picture geo-${visual.picture_kind || "picture"}`;
  const source = geographyPictureSource(visual);
  if (source) {
    const image = document.createElement("img");
    image.src = source;
    image.alt = visual.kind === "place_picture" ? String(visual.name || "") : "";
    image.draggable = false;
    figure.append(image);
  }
  container.append(figure);
  if (visual.kind === "place_picture") {
    const name = document.createElement("div");
    name.className = "geo-name";
    name.textContent = String(visual.name || "");
    container.append(name);
    return;
  }
  const cards = document.createElement("ol");
  cards.className = "geo-choices";
  (visual.choices || []).slice(0, 3).forEach((choice) => {
    const card = document.createElement("li");
    card.textContent = String(choice);
    cards.append(card);
  });
  container.append(cards);
}

function renderVisual(visual) {
  if (!visual) return "🔢";
  // Counts run to fifteen, so the pictures are spaced: the row can wrap.
  if (visual.kind === "objects") return Array.from({ length: visual.count }, () => visual.emoji).join(" ");
  if (visual.kind === "number") return visual.value;
  if (visual.kind === "choice") return visual.values.join(visual.values.length === 2 ? "  or  " : "   ");
  if (visual.kind === "equation") return `${visual.left} ${visual.operator} ${visual.right}`;
  if (visual.kind === "sequence") return `${visual.values.join("   ")}   ?`;
  if (visual.kind === "letter" || visual.kind === "letter_sound") return visual.letter;
  if (visual.kind === "picture_word") return `${visual.emoji}  ${visual.word}`;
  if (visual.kind === "cvc_word") return `${visual.emoji}  ${"_ ".repeat(visual.blanks).trim()}`;
  return "🔢";
}

// Counts above ten and three-number comparisons need more room than one big
// glyph, so the panel drops to a smaller size rather than overflowing.
function visualIsDense(visual) {
  if (!visual) return false;
  if (visual.kind === "objects") return visual.count > 6;
  if (visual.kind === "choice") return visual.values.length > 2;
  if (visual.kind === "sequence") return true;
  if (visual.kind === "picture_word" || visual.kind === "cvc_word") return String(visual.word || "").length > 5;
  return false;
}

function segmentLabel(segment) {
  return labels.segments[segment] || labels.lessons.mixed;
}

function renderSegmentProgress(data) {
  const element = document.querySelector("#segment-progress");
  if (data.lesson_type !== "mixed" || !data.segment_progress) {
    element.hidden = true;
    return;
  }
  const segment = data.current_segment || data.segment_progress.next_segment;
  const completed = data.segment_progress.completed?.[segment] || 0;
  const planned = segment === "review"
    ? data.segment_progress.current.planned
    : data.segment_progress.planned?.[segment] || 0;
  const shownPosition = ["WAITING_FOR_ANSWER", "WAITING_FOR_CONFIRMATION"].includes(data.state)
    ? Math.min(completed + 1, planned)
    : completed;
  element.textContent = planned ? `${segmentLabel(segment)} · ${shownPosition} of ${planned}` : segmentLabel(segment);
  element.hidden = false;
}

function noteProposal(text) {
  proposalText = text;
  answerInput.value = text;
  answerInput.focus();
}

function voiceTurnStatus(snapshot) {
  const turn = snapshot?.voice_turn;
  if (!turn || (!turn.auto_listen && turn.confirmation !== "voice")) return null;
  const phase = turn.phase;
  if (reachyMicrophoneState === "listening" && snapshot.partial_text) return `Hearing: ${snapshot.partial_text}`;
  if (phase === "asking") return "Reachy is listening for yes or no…";
  if (phase === "starting" || phase === "listening") return "Reachy is listening… just say your answer.";
  if (["echoing", "asking_prompt", "nudged", "retry"].includes(phase) && turn.text) return turn.text;
  if (phase === "done" && turn.text) return turn.text;
  return null;
}

function render(data) {
  currentState = data.state;
  const questionId = data.question?.id || null;
  if (questionId !== currentQuestionId) {
    currentQuestionId = questionId;
    proposalText = null;
  }
  selectedLessonType = data.lesson_type || selectedLessonType;
  activeDomain = data.active_domain;
  currentAslCardId = data.asl_card?.id || null;
  activePresentation = data.presentation?.active || null;
  speechOwner = data.presentation?.owner_kind || speechOwner;
  voiceProfile = data.voice_profile || voiceProfile;
  presentationDiagnostic = data.presentation?.last_error?.revision === activePresentation?.revision
    ? data.presentation.last_error.detail
    : null;
  if (data.learner_profile?.nickname && !["IDLE", "SESSION_SUMMARY"].includes(data.state)) {
    document.querySelector("#active-learner").textContent = `Learning with ${data.learner_profile.nickname}`;
  }
  const active = data.state !== "IDLE" && data.state !== "SESSION_SUMMARY";
  const transition = PAUSE_STATES.has(data.state);
  document.body.classList.toggle("asl-active", active && !transition && activeDomain === "asl");
  idle.hidden = active || data.state === "SESSION_SUMMARY";
  lesson.hidden = !active;
  summary.hidden = data.state !== "SESSION_SUMMARY";
  pauseContent.hidden = !transition;
  activityContent.hidden = transition;
  renderSegmentProgress(data);

  document.querySelector("#robot-behavior").textContent = `Reachy is ${data.robot_behavior}`;
  document.querySelector("#skill").textContent = data.lesson_type === "mixed"
    ? segmentLabel(data.current_segment || data.segment_progress?.next_segment)
    : activeDomain === "asl" ? labels.lessons.asl : activeDomain || "Learning";
  if (transition) {
    document.querySelector("#pause-icon").textContent = data.state === "BREAK" ? "🤸" : data.state === "REVIEW_INTRODUCTION" ? "🌟" : "🚀";
    document.querySelector("#pause-message").textContent = activePresentation?.display_text || "Get ready for the next part!";
  }
  if (active && !transition && (data.question || data.asl_card)) {
    const isAsl = activeDomain === "asl";
    document.querySelector("#skill").textContent = data.lesson_type === "mixed"
      ? segmentLabel(data.current_segment)
      : isAsl ? labels.lessons.asl : data.question.skill.replaceAll("_", " ");
    const visual = document.querySelector("#visual");
    const aslReference = document.querySelector("#asl-reference");
    visual.hidden = isAsl;
    aslReference.hidden = !isAsl;
    scoredAnswerControls.hidden = isAsl;
    aslConfirmation.hidden = !isAsl;
    hintButton.hidden = isAsl;
    if (isAsl) {
      const card = data.asl_card;
      document.querySelector("#asl-letter").textContent = card.letter;
      const image = document.querySelector("#asl-image");
      image.src = card.asset;
      image.alt = card.alt_text;
      document.querySelector("#asl-movement-badge").hidden = !card.movement.is_moving;
      const movementCue = document.querySelector("#asl-movement-cue");
      movementCue.hidden = !card.movement.cue;
      movementCue.textContent = card.movement.cue || "";
    } else if (["picture_choice", "place_picture"].includes(data.question.visual?.kind)) {
      renderGeographyVisual(visual, data.question.visual);
      visual.classList.remove("dense");
      visual.classList.add("geography");
    } else {
      visual.classList.remove("geography");
      visual.textContent = renderVisual(data.question.visual);
      visual.classList.toggle("dense", visualIsDense(data.question.visual));
    }
    const eventText = activePresentation?.display_text || "";
    const basePrompt = isAsl ? data.asl_card.instruction : data.question.prompt;
    document.querySelector("#prompt").textContent = basePrompt;
    const message = eventText !== basePrompt ? eventText : "";
    feedback.textContent = message;
    feedback.hidden = !message;
    if (!isAsl) {
      answerInput.inputMode = activeDomain === "phonics" || activeDomain === "geography" ? "text" : "numeric";
      answerInput.placeholder = activeDomain === "phonics" ? "Type letters or a word"
        : activeDomain === "geography" ? "Type the name" : "Type a number";
    }
  }
  if (data.state === "SESSION_SUMMARY") {
    document.querySelector("#summary").textContent = activePresentation?.display_text || "Nice learning today!";
  }
  if (speechOwner === "browser") syncLocalSpeechToServer(activePresentation);
  else cancelLocalSpeech();
  updateActionGating();
}

async function refresh() {
  try { render(await request("/api/state")); } catch (_) { /* Retry on next poll. */ }
}

async function setupMicrophone() {
  if (fakeMicrophoneEnabled) {
    microphoneAvailable = true;
    microphoneStatus.textContent = "Fake Reachy microphone ready; deterministic fixtures only.";
    updateActionGating();
    return;
  }
  if (reachyMicrophoneEnabled()) {
    try {
      const status = await request("/api/stt/status");
      microphoneAvailable = status.available;
      microphoneStatus.textContent = status.available
        ? `Reachy's microphone is ready (${status.backend}).`
        : status.detail;
    } catch (_) {
      microphoneStatus.textContent = "Reachy's microphone is unavailable. Typed answers still work.";
    }
    updateActionGating();
    return;
  }
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
    microphoneStatus.textContent = "This browser cannot record audio. Typed answers still work.";
    return;
  }
  try {
    const status = await request("/api/stt/status");
    microphoneAvailable = status.available;
    microphoneStatus.textContent = status.available
      ? `Local speech recognition ready (${status.backend}).`
      : status.detail;
  } catch (_) {
    microphoneStatus.textContent = "Speech recognition is unavailable. Typed answers still work.";
  }
  updateActionGating();
}

async function transcribeRecording(blob, generation, presentationRevision) {
  if (generation !== recordingGeneration || presentationIsGating()
      || activePresentation?.revision !== presentationRevision) return;
  microphoneStatus.textContent = "Listening carefully…";
  microphoneButton.disabled = true;
  const body = new FormData();
  body.append("audio", blob, "child-answer.webm");
  try {
    const response = await fetch("/api/stt/transcribe", { method: "POST", body });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || "Transcription failed");
    if (generation !== recordingGeneration || presentationIsGating()
        || activePresentation?.revision !== presentationRevision) return;
    noteProposal(payload.text);
    microphoneStatus.textContent = `I heard “${payload.text}” — press Answer if that is right.`;
  } catch (error) {
    if (generation === recordingGeneration) microphoneStatus.textContent = `${error.message} Typed answers still work.`;
  } finally {
    updateActionGating();
  }
}

microphoneButton.addEventListener("click", async () => {
  if (reachyMicrophoneEnabled()) {
    if (reachyMicrophoneState === "listening") {
      try { applyReachyMicrophone(await request("/api/microphone/stop", { method: "POST" })); }
      catch (error) { microphoneStatus.textContent = error.message; }
      return;
    }
    if (!isScoredActivity() || presentationIsGating()) {
      microphoneStatus.textContent = "Wait until Reachy finishes speaking.";
      return;
    }
    try {
      const started = await request("/api/microphone/start", { method: "POST" });
      applyReachyMicrophone(started);
      microphoneStatus.textContent = started.mode === "stream"
        ? "Reachy is listening. Just talk; it stops when you finish."
        : "Reachy is listening. Speak, then press Stop.";
    } catch (error) {
      microphoneStatus.textContent = error.message;
    }
    return;
  }
  if (fakeMicrophoneEnabled) {
    if (!isScoredActivity() || presentationIsGating()) {
      microphoneStatus.textContent = "Wait until Reachy finishes speaking.";
      return;
    }
    try {
      await request("/api/emulation/microphone/start", { method: "POST" });
      microphoneStatus.textContent = "Fake capture is listening. Inject a fixture from developer diagnostics.";
    } catch (error) {
      microphoneStatus.textContent = error.message;
    }
    return;
  }
  if (mediaRecorder?.state === "recording") {
    mediaRecorder.stop();
    return;
  }
  if (!isScoredActivity() || presentationIsGating()) {
    microphoneStatus.textContent = "Wait until Reachy finishes speaking.";
    return;
  }
  const expectedRevision = activePresentation?.revision;
  const generation = ++recordingGeneration;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    if (generation !== recordingGeneration || presentationIsGating()
        || activePresentation?.revision !== expectedRevision) {
      stopTracks(stream);
      return;
    }
    microphoneStream = stream;
    const preferredType = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
      ? "audio/webm;codecs=opus"
      : "audio/webm";
    const recorder = new MediaRecorder(stream, { mimeType: preferredType });
    mediaRecorder = recorder;
    const chunks = [];
    discardRecording = false;
    recorder.addEventListener("dataavailable", (event) => {
      if (generation === recordingGeneration && event.data.size) chunks.push(event.data);
    });
    recorder.addEventListener("stop", async () => {
      stopTracks(stream);
      if (microphoneStream === stream) microphoneStream = null;
      if (mediaRecorder === recorder) mediaRecorder = null;
      const shouldDiscard = discardRecording || generation !== recordingGeneration;
      discardRecording = false;
      updateActionGating();
      if (shouldDiscard) return;
      await transcribeRecording(new Blob(chunks, { type: recorder.mimeType }), generation, expectedRevision);
    }, { once: true });
    recorder.start();
    microphoneStatus.textContent = "I’m listening. Speak, then press Stop.";
    updateActionGating();
  } catch (error) {
    if (generation === recordingGeneration) microphoneStatus.textContent = `Microphone unavailable: ${error.message}`;
  }
});

function applyReachyMicrophone(snapshot) {
  reachyMicrophoneState = snapshot?.state || "idle";
  voiceTurn = snapshot?.voice_turn || null;
  const voiceStatusLine = voiceTurnStatus(snapshot);
  if (reachyMicrophoneState === "error" && snapshot.last_error && !(voiceTurn && ["nudged", "retry", "done", "echoing", "asking_prompt"].includes(voiceTurn.phase))) {
    microphoneStatus.textContent = `${snapshot.last_error} Typed answers still work.`;
  } else if (voiceStatusLine) {
    microphoneStatus.textContent = voiceStatusLine;
  } else if (reachyMicrophoneState === "listening" && snapshot.partial_text) {
    microphoneStatus.textContent = `Hearing: ${snapshot.partial_text}`;
  }
  updateActionGating();
}

// ---- Streaming speech from this browser (provider-independent gateway) ----
let streamSocket = null;
let streamContext = null;
let streamProcessor = null;
let streamStream = null;
let streamGeneration = 0;
const STREAM_TARGET_RATE = 16000;
const STREAM_CHUNK_BYTES = 2048; // 64 ms at 16 kHz; the JSON message must stay under 4096 bytes

function encodeChunk(int16) {
  let binary = "";
  const bytes = new Uint8Array(int16.buffer, int16.byteOffset, int16.byteLength);
  for (let index = 0; index < bytes.length; index += 1) binary += String.fromCharCode(bytes[index]);
  return btoa(binary);
}

function downsampleTo16k(samples, sourceRate) {
  if (sourceRate === STREAM_TARGET_RATE) return samples;
  const ratio = sourceRate / STREAM_TARGET_RATE;
  const length = Math.floor(samples.length / ratio);
  const output = new Float32Array(length);
  for (let index = 0; index < length; index += 1) {
    const start = Math.floor(index * ratio);
    const end = Math.min(samples.length, Math.floor((index + 1) * ratio));
    let sum = 0;
    for (let cursor = start; cursor < end; cursor += 1) sum += samples[cursor];
    output[index] = end > start ? sum / (end - start) : 0;
  }
  return output;
}

function stopStreamingCapture() {
  streamGeneration += 1;
  if (streamProcessor) { try { streamProcessor.disconnect(); } catch (_) { /* already gone */ } }
  streamProcessor = null;
  if (streamContext) { streamContext.close().catch(() => {}); }
  streamContext = null;
  stopTracks(streamStream);
  streamStream = null;
  const socket = streamSocket;
  streamSocket = null;
  if (socket && socket.readyState === WebSocket.OPEN) socket.close();
  updateStreamTalkButton();
}

async function collectStreamingProposal() {
  try {
    const payload = await request("/api/speech/transcript", { method: "POST" });
    if (!payload.transcript) {
      microphoneStatus.textContent = "Reachy did not catch that. Try again or type the answer.";
      return;
    }
    noteProposal(payload.transcript.text);
    microphoneStatus.textContent = `I heard “${payload.transcript.text}” — press Answer if that is right.`;
  } catch (error) {
    microphoneStatus.textContent = error.message;
  }
}

async function startStreamingCapture() {
  if (!isScoredActivity() || presentationIsGating()) {
    microphoneStatus.textContent = "Wait until Reachy finishes speaking.";
    return;
  }
  const generation = ++streamGeneration;
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
  } catch (_) {
    microphoneStatus.textContent = "This browser cannot use the microphone. Typed answers still work.";
    return;
  }
  if (generation !== streamGeneration || presentationIsGating()) { stopTracks(stream); return; }
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${scheme}://${location.host}/api/speech/realtime`);
  streamSocket = socket;
  streamStream = stream;
  let pending = new Int16Array(0);
  socket.addEventListener("open", () => {
    socket.send(JSON.stringify({ type: "start" }));
    const context = new (window.AudioContext || window.webkitAudioContext)();
    streamContext = context;
    const source = context.createMediaStreamSource(stream);
    const processor = context.createScriptProcessor(2048, 1, 1);
    streamProcessor = processor;
    processor.addEventListener("audioprocess", (event) => {
      if (socket.readyState !== WebSocket.OPEN) return;
      const mono = downsampleTo16k(event.inputBuffer.getChannelData(0), context.sampleRate);
      const merged = new Int16Array(pending.length + mono.length);
      merged.set(pending);
      for (let index = 0; index < mono.length; index += 1) {
        const clamped = Math.max(-1, Math.min(1, mono[index]));
        merged[pending.length + index] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
      }
      let offset = 0;
      const samplesPerChunk = STREAM_CHUNK_BYTES / 2;
      while (merged.length - offset >= samplesPerChunk) {
        socket.send(JSON.stringify({ type: "audio_chunk", audio: encodeChunk(merged.subarray(offset, offset + samplesPerChunk)) }));
        offset += samplesPerChunk;
      }
      pending = merged.slice(offset);
    });
    source.connect(processor);
    processor.connect(context.destination);
    microphoneStatus.textContent = "Listening from this device. Speak, then press Done talking.";
    updateStreamTalkButton();
  });
  socket.addEventListener("message", (event) => {
    const message = JSON.parse(event.data);
    if (message.type === "speech_event") {
      const item = message.event;
      if (item.type === "partial_transcript" && item.text) microphoneStatus.textContent = `Hearing: ${item.text}`;
      else if (item.type === "speech_started") microphoneStatus.textContent = "Listening…";
      else if (item.type === "error") microphoneStatus.textContent = "Speech is unavailable right now. Typed answers still work.";
    } else if (message.type === "session") {
      if (message.state === "proposed" || (message.has_proposal && message.state !== "open")) {
        stopStreamingCapture();
        collectStreamingProposal();
      } else if (["cancelled", "error", "closed"].includes(message.state)) {
        stopStreamingCapture();
        if (message.state === "cancelled") microphoneStatus.textContent = "Reachy is speaking. The microphone will wait.";
        else if (message.state === "closed" && !message.has_proposal) microphoneStatus.textContent = "Reachy did not catch that. Try again or type the answer.";
      }
    } else if (message.type === "error") {
      microphoneStatus.textContent = message.detail;
      stopStreamingCapture();
    }
  });
  socket.addEventListener("close", () => { if (streamSocket === socket) stopStreamingCapture(); });
  socket.addEventListener("error", () => { microphoneStatus.textContent = "Speech is unavailable right now. Typed answers still work."; stopStreamingCapture(); });
}

streamTalkButton.addEventListener("click", async () => {
  if (streamSocket?.readyState === WebSocket.OPEN) {
    const socket = streamSocket;
    if (streamProcessor) { try { streamProcessor.disconnect(); } catch (_) { /* already gone */ } }
    stopTracks(streamStream);
    socket.send(JSON.stringify({ type: "end" }));
    microphoneStatus.textContent = "Listening carefully…";
    return;
  }
  await startStreamingCapture();
});

async function pollReachyMicrophone() {
  if (!reachyMicrophoneEnabled()) return;
  try {
    const snapshot = await request("/api/microphone/status");
    const previous = reachyMicrophoneState;
    applyReachyMicrophone(snapshot);
    if (reachyMicrophoneState === "processing" && previous !== "processing") {
      microphoneStatus.textContent = "Listening carefully…";
    }
    if (reachyMicrophoneState !== "ready" || !isScoredActivity() || presentationIsGating()) return;
    // In voice confirmation mode the server consumes the proposal itself.
    if (voiceTurn?.confirmation === "voice") return;
    const payload = await request("/api/microphone/transcript", { method: "POST" });
    applyReachyMicrophone(payload.microphone);
    if (!payload.transcript) return;
    noteProposal(payload.transcript.text);
    microphoneStatus.textContent = `I heard “${payload.transcript.text}” — press Answer if that is right.`;
  } catch (_) { /* Keep the last microphone state until the next poll. */ }
}

async function pollFakeTranscript() {
  if (!fakeMicrophoneEnabled || !isScoredActivity() || presentationIsGating()) return;
  try {
    const payload = await request("/api/emulation/microphone/transcript", { method: "POST" });
    if (!payload.transcript) return;
    noteProposal(payload.transcript.text);
    microphoneStatus.textContent = `I heard “${payload.transcript.text}” — press Answer if that is right.`;
  } catch (_) { /* The fake adapter may be disabled during a configuration refresh. */ }
}

async function lessonRequest(url, options = {}) {
  await discardActiveRecording();
  return request(url, options);
}

async function start(lessonType = selectedLessonType) {
  selectedLessonType = lessonType;
  cancelLocalSpeech();
  render(await lessonRequest("/api/session/start", {
    method: "POST",
    body: JSON.stringify({ lesson_type: lessonType }),
  }));
}

document.querySelectorAll("[data-start-lesson]").forEach((button) => {
  button.addEventListener("click", () => start(button.dataset.startLesson));
});
document.querySelector("#restart").addEventListener("click", () => start());
continueButton.addEventListener("click", async () => {
  if (presentationIsGating() || !PAUSE_STATES.has(currentState)) return;
  render(await lessonRequest("/api/session/continue", { method: "POST" }));
});
hintButton.addEventListener("click", async () => {
  if (!isScoredActivity() || presentationIsGating()) return;
  render(await lessonRequest("/api/control/hint", { method: "POST" }));
});
skipButton.addEventListener("click", async () => {
  if (presentationIsGating()) return;
  render(await lessonRequest("/api/control/skip", { method: "POST" }));
});
repeatButton.addEventListener("click", async () => {
  if (presentationIsGating()) return;
  render(await lessonRequest("/api/control/repeat", { method: "POST" }));
});
async function controlSharedPresentation(action) {
  try {
    render(await request(`/api/presentation/control/${action}`, { method: "POST" }));
  } catch (error) {
    voiceStatus.textContent = `Could not ${action} voice: ${error.message}`;
    updateActionGating();
  }
}

pauseVoiceButton.addEventListener("click", async () => {
  const revision = activePresentation?.revision;
  if (!revision || activePresentation.lifecycle !== "speaking") return;
  if (speechOwner !== "browser") { await controlSharedPresentation("pause"); return; }
  window.speechSynthesis.pause();
  localSpeechLifecycle = "paused";
  suspendSpeechWatchdog();
  pauseVoiceButton.disabled = true;
  try {
    render(await acknowledgePresentation("pause", revision));
  } catch (error) {
    window.speechSynthesis.resume();
    localSpeechLifecycle = "speaking";
    resumeSpeechWatchdog();
    voiceStatus.textContent = `Could not pause voice: ${error.message}`;
    updateActionGating();
  }
});
resumeVoiceButton.addEventListener("click", async () => {
  const revision = activePresentation?.revision;
  if (!revision || activePresentation.lifecycle !== "paused") return;
  if (speechOwner !== "browser") { await controlSharedPresentation("resume"); return; }
  resumeVoiceButton.disabled = true;
  try {
    render(await acknowledgePresentation("resume", revision));
  } catch (error) {
    voiceStatus.textContent = `Could not resume voice: ${error.message}`;
    updateActionGating();
  }
});
stopVoiceButton.addEventListener("click", async () => {
  const revision = activePresentation?.revision;
  if (!revision || !presentationIsGating()) return;
  if (speechOwner !== "browser") { await controlSharedPresentation("stop"); return; }
  cancelLocalSpeech();
  render(await acknowledgePresentation("interrupt", revision, { detail: "learner_stop" }));
});
aslConfirmButton.addEventListener("click", async () => {
  if (!currentAslCardId || presentationIsGating() || currentState !== "WAITING_FOR_CONFIRMATION") return;
  const activityId = currentAslCardId;
  try {
    render(await lessonRequest("/api/asl/confirm", {
      method: "POST",
      body: JSON.stringify({ activity_id: activityId }),
    }));
  } catch (error) {
    feedback.textContent = error.message;
    feedback.hidden = false;
  }
});
document.querySelector("#answer-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!isScoredActivity() || presentationIsGating()) return;
  const tapped = proposalText !== null && answerInput.value === proposalText;
  const body = tapped
    ? { answer: answerInput.value, confirmation: "tap", transcript: proposalText }
    : { answer: answerInput.value };
  try {
    render(await lessonRequest("/api/answer", {
      method: "POST",
      body: JSON.stringify(body),
    }));
    proposalText = null;
    answerInput.value = "";
  } catch (error) {
    feedback.textContent = error.message;
    feedback.hidden = false;
  }
});

refreshChildConfiguration();
refresh();
setupMicrophone();
window.setInterval(refresh, 1000);
window.setInterval(refreshChildConfiguration, 2000);
window.setInterval(pollFakeTranscript, 1000);
window.setInterval(pollReachyMicrophone, 500);
