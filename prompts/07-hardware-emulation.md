# Agent prompt: laptop hardware-emulation vertical slice

Work in the private `reachy-learning-buddy` repository. Implement the laptop-testable portion of milestone 7, **Hardware emulation**, as one bounded vertical slice.

Before editing, read `AGENTS.md`, `TODO.md`, `README.md`, `docs/hardware-targets.md`, the display/robot/speech/ASL ports, presentation coordinator and watchdog, child and parent web flows, configuration, and all tests. Preserve existing user changes. Start from the current test baseline and report any pre-existing failure before changing code.

## Outcome

On a laptop with no Reachy, ESP32, camera, or microphone attached, a developer can run a faithful 480×480 emulator for the Waveshare `ESP32-S3-Touch-LCD-4` (SKU `28154`), exercise fake Reachy microphone/speaker and simulated camera/ASL inputs through explicit adapter boundaries, and prove disconnect, timeout, retry, stale-message, and recovery behavior. Existing browser, curriculum, scoring, voice, microphone, parent, MockRobot, and MuJoCo modes continue to work.

## Required scope

1. Turn the existing `DisplayPort` stub into a typed, transport-independent child-display contract. Define a compact versioned frame/envelope derived from the canonical deterministic lesson/presentation event—not from DOM scraping—with at least protocol version, monotonic presentation revision, frame kind, lifecycle, short spoken/display text, named robot behavior, learner-safe activity data, and whitelisted local asset identifiers.
2. Keep protocol payloads appropriate for an ESP32-S3: bounded strings and collection sizes, explicit nullable fields, no HTML, no arbitrary URLs, no filesystem paths, no raw event logs, no audio/video blobs, and no unbounded lesson snapshot. Reject unknown fields, unsupported versions, oversized messages, invalid actions, and malformed revisions.
3. Document the protocol in `docs/device-protocol.md`, including JSON examples, field limits, lifecycle/order rules, touch-action messages, acknowledgement semantics, heartbeat/resync behavior, error responses, and compatibility/versioning policy. Keep it implementable later with an LVGL client; do not assume the board runs a browser.
4. Wire the display contract into the real presentation/lesson flow so every relevant state has one deterministic device frame: idle/lesson choice, question, hint/feedback, ASL reference card, segment transition, break, review, session summary, and interrupted/error state. Preserve the invariant that spoken and displayed curriculum originate from the same lesson event.
5. Add a same-origin, loopback-local device transport suitable for bidirectional emulator traffic. Prefer a small WebSocket transport using the existing FastAPI/Starlette stack unless repository constraints demonstrate a simpler equivalent. Keep device connections and diagnostics in memory; do not add device data to learner history or exports.
6. Separate display delivery acknowledgement from speech lifecycle ownership. A mirrored ESP32 display must never impersonate the browser/fake speaker, complete speech, release microphone gating, or take presentation ownership merely by rendering a frame. Duplicate/stale display acknowledgements and touch actions must be idempotently rejected or ignored without changing lesson state.
7. Add `/emulator/esp32` as a developer-facing browser emulator with a fixed 480×480 logical canvas that can scale down or up without changing its logical layout. It must be a focused LVGL-style device surface, not an iframe or reuse of the full `/child` DOM.
8. Render the device frame using local HTML/CSS/JavaScript only. Cover large readable prompt text, simple number/letter visuals, local ASL asset identifiers, progress/status, offline/reconnecting overlays, and touch-sized controls. Provide both touch-enabled and display-only modes; display-only mode must send no lesson actions.
9. Support only an allowlisted touch-action surface backed by existing engine commands: choose an enabled lesson, repeat, hint, skip, continue after a transition/break, manual **I made the sign** confirmation, and stop. Do not add answer scoring on the display unless it passes through the existing deterministic answer API and confirmation rules. Associate actions with the displayed revision and a unique action ID so retries cannot apply twice.
10. Implement initial full-state synchronization and reconnect recovery. On connection/reconnection the emulator must receive the latest complete frame and current revision, discard older buffered frames, and continue without replaying an action. A display disconnect must not stop or corrupt an active lesson; browser child operation must remain available.
11. Add explicit device lifecycle diagnostics: disconnected, connecting, connected, stale/timed-out, and recovering; connection/client ID; last-seen time; last sent/acknowledged revision; retry count; and last bounded error. Expose them only in the emulator and the parent portal's developer diagnostics, never in learner exports or normal child data.
12. Use monotonic clocks and configurable short test timeouts for heartbeat/staleness and retry logic. Reconnection uses bounded backoff with no busy loop. Provide developer fault controls or deterministic test hooks for disconnect, delayed/dropped acknowledgement, stale revision, duplicate action, transport timeout, and reconnect.
13. Add a fake Reachy speaker adapter behind the existing speech-output/presentation boundary. It records bounded command history and supports deterministic queued, speaking, paused, completed, interrupted, error, and timeout behavior without synthesizing or storing audio. The default application remains browser speech unless emulation is explicitly enabled.
14. Add a fake Reachy microphone adapter with explicit idle/armed/listening/processing/cancelled/error states. It accepts only deterministic test fixtures or injected local transcripts, never records a real device, never stores child audio, and must pass its result through `SpeechToTextPort` and the existing transcript-confirmation path. It must never score an answer directly.
15. Enforce speaker/microphone mutual exclusion in fake-adapter mode: microphone start is rejected while speech is queued/speaking/paused; starting/replacing speech cancels an active fake capture; speech timeout/error releases the gate safely; repeated callbacks cannot create simultaneous active states.
16. Add simulated camera/ASL-recognizer input behind a typed adapter with bounded scripted observations such as unavailable, no hand, candidate letter, and error. Label every observation as simulated. It may appear in developer diagnostics, but it must not automatically confirm **I made the sign**, record practice, produce correctness, update mastery, or claim ASL recognition accuracy.
17. Add explicit configuration for emulation adapters and timeouts with strict validation and safe defaults. A normal `uv run reachy-learning-buddy` startup must still require no hardware, new daemon, camera permission, microphone permission, or network service beyond the existing loopback app.
18. Keep emulator/device state independent of learner persistence. Do not place device IDs, connection events, fake transcripts, simulated camera observations, retry logs, or transport errors in SQLite progress tables or portable learner exports.
19. Update `README.md` with launch instructions, emulator controls, protocol/fault behavior, privacy boundaries, and how browser-speech ownership differs from fake-speaker mode. Update `TODO.md` only after acceptance checks pass. Leave **Record the PCB revision** unchecked until the physical SKU `28154` board is available.
20. Add or update tests for protocol validation/size bounds/version rejection; frame mapping for every lesson state; spoken/display event alignment; action revision and idempotency; display-only mode; full resync; disconnect during a presentation; dropped/delayed acknowledgement; heartbeat timeout; bounded retry/reconnect; fake speaker lifecycle; fake microphone gating and transcript confirmation; simulated ASL non-grading; configuration validation; diagnostics/export exclusion; and all existing regressions.

## Design guidance

- Prefer small typed dataclasses/models and focused adapters over a generic device framework.
- Preserve the presentation coordinator as the authority for auditory-first sequencing. Display delivery is observational; only the configured speech renderer owns speech acknowledgements.
- A reconnect receives current full state rather than a speculative replay of missed incremental actions.
- Use revision plus action ID for at-most-once touch semantics. Never infer correctness from transport acknowledgement.
- The fake microphone may make testing the capture/STT boundary deterministic, but the transcript must still be shown for confirmation before the existing scorer sees it.
- The simulated ASL adapter tests connectivity and state handling only. Manual self-report remains the sole ASL completion mechanism.
- Prefer the standard library and dependencies already present. Do not add MQTT, a broker, a database queue, a large frontend framework, or a hardware SDK for this laptop slice.
- Keep the server loopback-only and treat every emulator/device payload as untrusted input even though the current deployment is local.

## Non-goals

- ESP-IDF/Arduino/PlatformIO firmware, LVGL C/C++ implementation, flashing, USB/JTAG, Wi-Fi provisioning, BLE pairing, or physical-board validation.
- Guessing the PCB revision, touch controller, rotation, GPIO map, usable heap, or production firmware toolchain before the board is available.
- Real Reachy microphone/speaker drivers, GStreamer changes, MuJoCo changes, Hailo changes, or production audio routing.
- Real camera capture, image upload/storage, computer vision, MediaPipe, ASL grading, confidence-based confirmation, or biometrics.
- Cloud relay, MQTT, external brokers, remote telemetry, accounts/authentication, device fleets, or internet exposure.
- New curriculum, scoring/mastery changes, adaptive behavior, or LLM-generated device content.
- Replacing `/child`, changing the parent experience outside diagnostics, or implementing a production ESP32 protocol security/provisioning system.

## Acceptance checks

- `uv run pytest` passes, including real headless-browser tests for the 480×480 emulator, touch/display-only behavior, action idempotency, stale responses, disconnect, timeout, retry, and recovery.
- `uv run python -m compileall -q src tests` and JavaScript syntax checks pass.
- The emulator has a 480×480 logical viewport, no internal overflow at representative states, and remains usable when scaled into a 390×844 or 1280×720 host browser.
- Math, phonics, ASL, mixed transitions/breaks/review, feedback, and summary frames match the canonical lesson/presentation revision and use only documented bounded protocol fields.
- Speech ownership remains unambiguous: a display acknowledgement cannot release answer input, and fake/browser speaker completion can.
- Repeating the same action ID/revision changes lesson state at most once; stale actions cannot affect a newer question or ASL card.
- Disconnecting during an active presentation leaves the lesson intact; reconnect receives the current full frame once and does not replay the previous touch action.
- Heartbeat timeout and dropped acknowledgement produce visible bounded diagnostics and recover without a process restart or tight retry loop.
- Fake speaker and fake microphone are never active together; pause/resume/interrupt/error/watchdog paths release or retain input gating correctly.
- A fake microphone transcript reaches the existing confirmation UI before deterministic scoring, with typed fallback preserved.
- Simulated camera/ASL observations never create scored attempts, mastery, or practice completions without the existing manual confirmation.
- Learner dashboards and exports contain no emulator/device diagnostics, IDs, fake transcripts, or simulated observations.
- Default mock/browser operation and all math, phonics, ASL, mixed, voice, microphone, presentation, parent, persistence, export, and MuJoCo-adapter regressions remain green.
- No generated database, captured audio/image, export ZIP, `.env`, model asset, browser profile, or scratch file is committed.

## Handoff

Commit the completed bounded scope on the working branch. Return:

- concise implementation summary;
- protocol version, frame/action schemas, limits, and resync/idempotency decisions;
- emulator route, logical viewport, display-only/touch behavior, and supported states;
- display versus speech ownership decision;
- fake speaker/microphone lifecycle and mutual-exclusion evidence;
- simulated ASL non-grading evidence;
- disconnect/timeout/retry/recovery matrix and results;
- configuration and dependency changes;
- automated and manual checks with results;
- known limitations and physical-board follow-ups;
- commit hash and files changed.

Do not implement physical firmware, mark the unknown PCB revision complete, or invent a new milestone without approval.
