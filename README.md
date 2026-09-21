# Reachy Learning Buddy

A digital-first learning coach for a young child, designed to work completely in a browser with `MockRobot` before Reachy Mini hardware is available.

> **Project status:** an experimental, local-first build log and reference implementation. The default setup needs no robot hardware, cloud account, camera, or microphone recording. It is not a hosted service and is not intended to collect or share learner data.

**Start here:** install [`uv`](https://docs.astral.sh/uv/getting-started/installation/), run `uv sync --group dev`, then run `uv run reachy-learning-buddy`. The child view is at <http://127.0.0.1:8042/child>; the local parent/developer console is at <http://127.0.0.1:8042/console>.

Before opening an issue or contributing, read [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). Released source is available under the [MIT License](LICENSE).

Milestones 1 through 7 provide complete math, phonics, ASL, mixed-adventure, laptop voice, local parent-experience, and laptop hardware-emulation vertical slices:

- choose a math, phonics, ASL, or mixed session, with math kept as the API default;
- speak every question, hint, feedback message, and summary before/alongside its visual presentation;
- show deterministic early-math or early-phonics questions in a child view;
- practice letter recognition, letter sounds, beginning sounds, and CVC spelling;
- submit a confirmed local speech transcript or a typed answer;
- request ordered, question-specific hints that stop safely at the final hint;
- score answers without an LLM;
- emit named `listen`, `thinking`, `success`, and `encourage` behaviors;
- persist attempts and mastery in SQLite;
- follow a bounded, deterministic math → phonics → ASL → review plan with scheduled breaks;
- retain normal scored semantics for math/phonics and manual practice semantics for ASL during review;
- persist complete and early-stop cross-domain mixed summaries;
- advance to the next question; and
- inspect everything from a parent/developer console.
- manage local learner profiles, review learner-scoped history, configure existing lesson defaults, and export one learner's data.

ASL is deliberately a teaching and practice-tracking activity, not an answer-scoring activity. The learner sees an offline A–Z fingerspelling reference, hears the matching instruction, imitates it, and taps **I made the sign**. That action records a manual, self-reported practice completion; it does not claim the handshape was correct or recognized.

## Prerequisites

- [`uv`](https://docs.astral.sh/uv/getting-started/installation/)
- No system Python install is required after `uv` is available; `uv` will provision a compatible Python 3.12 interpreter.

## Run locally

Install and launch with:

```bash
uv sync --group dev
uv run reachy-learning-buddy
```

Then open:

- Child view: <http://127.0.0.1:8042/child>
- Parent/developer console: <http://127.0.0.1:8042/console>
- ESP32-S3 emulator: <http://127.0.0.1:8042/emulator/esp32>
- API documentation: <http://127.0.0.1:8042/docs>

Progress is stored in `data/reachy_learning.db`. Configuration options are listed in `.env.example` and can be exported as environment variables.

The known Raspberry Pi, Hailo, and Waveshare ESP32-S3 display targets are recorded in [`docs/hardware-targets.md`](docs/hardware-targets.md).

## Raspberry Pi deployment

The Pi runs the same hardware-optional app as a non-root, loopback-only
service. See [`deploy/pi/README.md`](deploy/pi/README.md) for the exact
snapshot deployment, strict SSH-tunnel access, local-only backup/restore,
health checks, and the validated Hailo-8L Whisper boundary. The deployment
never enables Tailscale SSH, Serve, Funnel, routing, or public ingress.

## Laptop hardware emulation

The milestone-7 laptop slice emulates the 480×480 Waveshare `ESP32-S3-Touch-LCD-4` without Reachy, an ESP32, camera, or microphone. Enable the display transport and optional fake adapters explicitly:

```bash
REACHY_BUDDY_DISPLAY=emulator \
REACHY_BUDDY_SPEECH_OUTPUT=fake \
REACHY_BUDDY_MICROPHONE=fake \
REACHY_BUDDY_ASL_INPUT=simulated \
uv run reachy-learning-buddy
```

Open <http://127.0.0.1:8042/emulator/esp32>. Its device canvas is always logically 480×480 and scales as one surface in a smaller or larger host window. `?mode=display_only` renders and acknowledges frames but sends no lesson actions. Touch mode exposes only enabled lesson choice, repeat, hint, skip, transition/break continue, manual **I made the sign**, and stop. It deliberately has no answer-scoring control.

Every learner-facing label (buttons, lesson names, screen titles, status lines, and offline/reconnect overlays) has one canonical source, `reachy_learning/display/labels.py`. The child page and the emulator load it from `/api/child/config` and `/api/device/config`, the ESP32 firmware string tables mirror it, and `tests/test_display_labels.py` fails if any surface drifts. The transition/break/review control says **Ready** everywhere because the spoken prompts say "Tap Ready"; repeat is **Hear it again**, ASL self-report is **I made the sign**, and lessons are **Number games**, **Letter sounds**, **Hand letters**, and **Mixed adventure**.

The fault panel can disconnect/reconnect, drop or delay display acknowledgements, stop heartbeat traffic, send a stale revision, and repeat the last action ID. Reconnection uses bounded exponential backoff and receives the current full frame; it never replays a touch action. Device delivery ACKs are observational and cannot complete browser/fake speech or release learner input. The complete bounded v1 schema, lifecycle, resync, ACK and compatibility rules are in [`docs/device-protocol.md`](docs/device-protocol.md).

Browser speech remains the default and owns presentation start/completion callbacks. In fake-speaker mode, the bounded fake Reachy speaker owns queued/speaking/paused/completed/interrupted/error/timeout transitions; the browser is only another visual surface. Fake microphone capture accepts deterministic fixtures or a bounded locally injected transcript, never opens a real device or stores audio, and puts the transcript into the existing child confirmation field before the normal deterministic answer API can score it. The parent developer panel provides fake speaker/microphone controls.

Simulated ASL input reports only unavailable, no-hand, candidate-letter, or error observations and always labels them simulated. It cannot confirm **I made the sign**, record practice, update mastery, or claim recognition accuracy. Manual self-report remains the sole ASL completion path.

All device connections, retries, errors, fake transcripts, and simulated observations are in memory only. They appear in emulator/parent developer diagnostics but never in learner history, SQLite progress rows, dashboards, or export ZIPs. The server and device WebSocket remain loopback-only; no broker, daemon, cloud relay, camera permission, microphone permission, or hardware SDK is required.

## Physical ESP32-S3 display

The native firmware under [`firmware/esp32/`](firmware/esp32/) targets the
physically confirmed Waveshare Rev 4.0 board. It uses the official V4 BSP with
ESP-IDF 5.5.5 and LVGL 8.4.0, renders the protocol-v1 states at a fixed 480×480,
bundles all 26 attributed ASL cards, and offers only actions present in the
current frame. It has no browser, remote assets, answer entry, scoring, camera
grading, learner history, telemetry, OTA, BLE provisioning, or cloud service.

Physical access does not widen the learner application. The normal child,
parent, SQLite/export, static and developer routes stay on `127.0.0.1`. An
opt-in second listener binds one explicit private IPv4 address and provides
only a minimal health response plus the authenticated device WebSocket over
CA-pinned WSS. Its per-device bearer token is an upgrade header, never a URL
query, and the server keeps only a mode-600 hash outside Git.

The one-time local flow is:

1. Follow the pinned build commands in
   [`firmware/esp32/README.md`](firmware/esp32/README.md).
2. Run `python scripts/setup_device_gateway.py` to generate the ignored local
   CA, IP certificate, random device identity, token, and token hash.
3. Flash with `python scripts/flash_esp32.py`; both flash and provisioning tools
   refuse ambiguous serial targeting.
4. Run `python scripts/provision_esp32.py --wait-setup`. Wi-Fi SSID/password
   prompts are hidden (or come from a mode-600 `--wifi-file` in the secrets
   directory that is deleted after use), and no secret is an argument, log
   line, URL, or tracked file. The tool opens the port without resetting the
   board and waits for the firmware's own setup-mode confirmation.
5. Enable the physical listener with the placeholder settings documented in
   `.env.example`, using the laptop's current private address rather than a
   wildcard.

If the laptop address changes, regenerate the IP-bound server certificate and
reprovision its CA/host. A later Raspberry Pi move uses the same process with
the Pi's private address; it does not require exposing the main app. Factory
backup and deliberate restore instructions are in the firmware README and
[`docs/hardware-targets.md`](docs/hardware-targets.md). The manual and measured
test matrix is in
[`docs/esp32-physical-acceptance.md`](docs/esp32-physical-acceptance.md). Physical acceptance and
restore/reflash results remain required before milestone 8 is marked complete.

Useful timing overrides for deterministic fault tests are `REACHY_BUDDY_DEVICE_HEARTBEAT_SECONDS`, `REACHY_BUDDY_DEVICE_STALE_SECONDS`, `REACHY_BUDDY_DEVICE_ACK_TIMEOUT_SECONDS`, `REACHY_BUDDY_DEVICE_RETRY_LIMIT`, `REACHY_BUDDY_DEVICE_RECONNECT_BASE_SECONDS`, and `REACHY_BUDDY_DEVICE_RECONNECT_MAX_SECONDS`. Values are strictly validated and use monotonic clocks internally.

## Physical Reachy Mini Lite

Physical hardware is opt-in per port and never required by the default install:

```bash
REACHY_BUDDY_ROBOT=reachy \
REACHY_BUDDY_SPEECH_OUTPUT=reachy \
REACHY_BUDDY_MICROPHONE=reachy \
REACHY_BUDDY_TTS_VOICE=/path/to/en_US-libritts_r-medium.onnx \
uv run reachy-learning-buddy
```

- **Robot.** `REACHY_BUDDY_ROBOT=reachy` selects `ReachyMiniRobot`, which
  connects only to the local official `reachy-mini-daemon` on loopback with
  media disabled. Lesson code still requests named behaviors; the shared
  bounded motion table in `src/reachy_learning/robot/motions.py` (at most
  12 mm of lift, 9° of tilt, and 0.5 rad of antenna swing) is the only place
  raw targets exist, and `REACHY_BUDDY_REACHY_MOTION_SCALE` shrinks every
  amplitude for first bring-up. Motions run on a worker thread with bounded
  reconnect backoff; daemon failures are diagnostics, never lesson errors, and
  shutdown returns the head and antennas to neutral before disconnecting.
- **Speaker.** `REACHY_BUDDY_SPEECH_OUTPUT=reachy` makes `ReachySpeaker` the
  presentation owner. Each event's `spoken_text` is rendered once by the
  offline Piper engine using the child-friendly profile (rate → Piper length
  scale, volume → Piper volume; browser pitch has no Piper equivalent) and
  played through the PipeWire device whose description matches
  `REACHY_BUDDY_AUDIO_DEVICE`. The speaker reports revision-checked start,
  completion, error, and bounded timeout transitions; parent pause/resume/stop
  and a newer revision drive the playback device directly, so speech is never
  doubled. The child browser and ESP32 become visual surfaces only and cannot
  acknowledge speech or release learner input.
- **Microphone.** `REACHY_BUDDY_MICROPHONE=reachy` adds server-driven
  push-to-talk on the same named device: capture is bounded by
  `REACHY_BUDDY_MICROPHONE_MAX_SECONDS`, normalized to 16 kHz mono WAV,
  transcribed by the configured local STT (Hailo-8L Whisper `base` on the Pi),
  deleted whether or not transcription succeeds, and placed in the answer box
  for confirmation. Browser push-to-talk and typed answers remain available.
- **Streamed microphone.** `REACHY_BUDDY_MICROPHONE_STT=stream` (default
  `file`) makes the same push-to-talk button feed Reachy's live capture
  (`pulsesrc → appsink`, 16 kHz mono, 2048-byte chunks) into the streaming
  speech gateway instead of recording a WAV for the local STT. The provider's
  endpointing ends the turn, so a spoken answer is proposed in about two
  seconds instead of the Hailo CLI's sixteen; the child page shows partials as
  "Hearing: …" and the proposal lands in the same confirmation-required path.
  The gateway session owns the microphone side of the audio turn, at most one
  capture (robot microphone or browser stream) runs at a time, Reachy starting
  to speak cancels the turn, digital silence is reported as such, and the
  local STT path is untouched when the setting stays `file`.
- **Degraded audio.** Playback fails fast: a GStreamer pipeline that has not
  reached `PLAYING` within about 2 seconds (`start_timeout_seconds`) is torn
  down with a bounded detail instead of being waited on for the clip length.
  After two consecutive synthesis or playback failures `ReachySpeaker` enters a
  documented `degraded` state: each new event is marked `error` immediately so
  learner input is released, the diagnostics say the speaker is unavailable,
  and one real attempt is retried every 30 seconds; a success clears the state.
  `ReachyMicrophone` reports a capture whose peak sample is exactly zero as
  "microphone delivered silence" (a device fault) rather than the generic
  no-speech message, never sends it to the transcriber, and marks itself
  degraded after two such captures until real signal returns.
- **Voice cache.** `REACHY_BUDDY_VOICE_CACHE_ROOT=<dir>` plus
  `REACHY_BUDDY_VOICE_CACHE_VOICE=<slug>` wrap the Piper engine in
  `CachedTextToSpeech`: every spoken line is split into sentences with one
  shared deterministic splitter, cached sentence clips (raw 22.05 kHz PCM
  under `<dir>/<slug>/`) play back with short pauses, and only an uncached
  sentence is synthesized by Piper. `scripts/build_voice_cache.py` builds a
  cache on the laptop from ElevenLabs (`ELEVEN_LABS_API_KEY`, never committed)
  for the complete deterministic sentence set enumerated by
  `curriculum/utterances.py` (about 1,550 sentences, roughly $12 once at
  $0.30 per 1,000 characters; a re-run only pays for sentences that are not
  cached yet), and a
  test proves that set covers every line a real lesson speaks. The parent
  console's **Voice preview** panel plays the same six sentences from each
  cached voice or any Piper speaker ID; the active voice is chosen by the Pi's
  environment file. No audio leaves the Pi at lesson time.
- **Sound cues.** `REACHY_BUDDY_SOUND_CUES=on` (default off) plays a short
  procedural chime for the `notice`, `success`, `encourage`, `celebrate`, and
  `goodbye` behaviors. The cue is prepended to the spoken clip inside the same
  playback, so it never overlaps speech and needs no extra device turn. Clips
  (at most 1.5 s each) are written by `scripts/build_voice_cache.py --cues`
  under `<voice cache root>/cues/` and can be auditioned from the console's
  Voice preview panel; the default `SoundCuePort` is silent.
- **Audio board health and recovery.** With a Reachy speaker or microphone
  configured, `/api/device/diagnostics` reports `audio_board`: whether the
  XMOS DSP answers control reads (`dsp_responding`, probed at most every
  30 seconds through the official SDK's USB control helper, `null` when the
  SDK or the device is unavailable), the microphone's consecutive silent
  captures (`capture_silent_streak`), and the last reset. The parent console's
  developer panel has **Reset Reachy audio** behind a confirmation dialog; it
  calls `POST /api/parent/audio/reset` (loopback and allowlisted tailnet
  callers only), which cancels any capture, sends the board's own soft-reboot
  command in a worker thread, waits about 12 seconds for the DSP, and reports
  `healthy`, `rebooted`, `still_halted`, or `unavailable`. Auto-listen never
  starts while the DSP is not responding and resumes on the current question
  once a reset brings it back. `REACHY_BUDDY_AUDIO_BOARD_WATCHDOG=on`
  (default `off`; owner request) adds an in-process watchdog that probes the
  DSP every `REACHY_BUDDY_AUDIO_BOARD_WATCHDOG_INTERVAL_SECONDS` (default 60)
  only while Reachy's audio is idle and soft-reboots a halted board by itself,
  at most once every 10 minutes; its checks and outcomes are part of the
  `audio_board.watchdog` diagnostics.
- **One audio turn.** A shared lock lets exactly one of the speaker or the
  microphone own Reachy's audio. New speech cancels an active capture; capture
  cannot start while speech is queued, speaking, or paused; stop, errors,
  disconnects, and shutdown release both devices. XMOS echo-cancellation
  defaults are untouched and are not relied on instead of this gating.

- **Motion profile.** `REACHY_BUDDY_MOTION_PROFILE=expressive` opts the
  `reachy` and `mujoco` adapters into fuller head tilts and antenna swings for
  the same named behaviors. The default profile is unchanged, and both stay
  inside the hard limits of 12 mm head lift, 9 degrees of tilt, and 0.5 rad of
  antenna swing enforced by `motion_for`. No sound cues are added.
  Verified headlessly with `uv run reachy-mini-daemon --sim --scene minimal
  --headless --no-media`: every behavior in both profiles was commanded and the
  observed head pose stayed within −5.9..11.9 mm lift, −6.9..9.0° roll, and
  −3.2..8.8° pitch, with antenna offsets of at most 0.500 rad.

- **Recorded moves (emotes and dances).** `REACHY_BUDDY_MOVES=on` (default
  off) with `REACHY_BUDDY_MOVES_ROOT=<dir>` lets a reviewed allowlist of
  official Pollen Robotics emotes and dances stand in for the named behavior
  at lesson moments (`question`, `correct`, `incorrect`, `hint`, `break`,
  `celebrate`, `summary`; quiet any of them with `REACHY_BUDDY_MOVES_MOMENTS`).
  The catalog is built once on the laptop by `scripts/build_move_catalog.py`
  from the two datasets at pinned revisions, measured offline (head lift,
  roll, pitch, yaw, body yaw, antenna swing), shipped with
  `deploy/pi/sync_presence_assets.sh`, and re-verified by hash and
  re-measured when it loads; nothing is downloaded on the Pi. A move's native
  sound (≤ 3 s, peak-limited) takes the procedural cue's place in front of the
  spoken line, inside the same playback and therefore under the speaker side
  of the audio turn lock. Selection is seeded per session with no repeats in a
  row; a named behavior arriving mid-move cancels it. The console's **Moves**
  panel previews any allowlisted move (loopback and allowlisted tailnet only,
  never during a lesson). See [`docs/robot-moves.md`](docs/robot-moves.md).
- **Idle life.** `REACHY_BUDDY_IDLE_LIFE=on` (default off) plays tiny
  procedural motions (a breath, a slow look-around, an antenna flick, a tilt)
  every 5–11 s between lesson events, only while a session is live, nothing is
  speaking, no microphone turn is open, and nothing else owns the head (or
  tracking holds it but the face has been still for 3 s); each step is at most
  0.6 s and inside the default motion limits.
- **Daemon watchdog.** `REACHY_BUDDY_DAEMON_WATCHDOG=on` (default off) probes
  the Reachy daemon's loopback status and restarts its user unit when it
  reports a motor communication error (the daemon never recovers from one by
  itself), at most once every 5 minutes and never during a recorded move;
  `presence.daemon` in the diagnostics shows the state and every restart.
- **Face tracking.** `REACHY_BUDDY_FACE_TRACKING=on` (default off) keeps the
  head turned toward the child while a session runs. It is app-side: the
  camera is read by USB identity with GStreamer (raw YUYV at 5 fps), faces are
  detected with the pinned YuNet ONNX model shipped to
  `REACHY_BUDDY_FACE_MODEL`, and the head is steered at most 5 times per second
  in 6° steps with a 2.5° dead zone, inside ±20° yaw / ±9° pitch (default
  profile), with no motion after 2 s without a face. The daemon stays
  `--no-media`. Tracking pauses while a scored answer is graded and during
  recorded moves and named behaviors (a head arbiter orders behavior > move >
  tracking > idle); a named behavior is composed on top of the tracking turn,
  so Reachy nods while still facing the child, and tracking stops at session
  end; the camera is used for nothing else, frames are never
  stored, and diagnostics report only on/off, a face count, and a bearing.

`REACHY_BUDDY_TTS_ENGINE=fake` and the injectable fake audio devices back the
deterministic tests, so CI never needs USB hardware, a voice model, a daemon,
or Hailo. Daemon, service, audio-session, and Pi-specific facts are in
[`deploy/pi/README.md`](deploy/pi/README.md).

## Local parent portal

Open <http://127.0.0.1:8042/console> to manage the local household's learner profiles and view progress. A profile contains only a stable internal ID and slug, a parent-chosen nickname, timestamps, and active/archived state. The application does not ask for a legal name, birth date, email, address, photo, school, medical information, or notes. Nicknames are normalized for whitespace, checked for duplicates and unsafe control characters, and rendered as text. Slugs are stable after creation; deterministic `-2`, `-3`, and later suffixes resolve slug collisions without changing historical foreign keys. Explicit developer/test learner slugs remain supported; if their derived nickname collides, the nickname receives a deterministic ` (2)`, ` (3)`, or later suffix so the profile selector stays unambiguous.

Exactly one non-archived profile is active. A new database starts with the existing `demo-child` identity as **Demo Child**, and an older database upgrades that record in place without changing its ID, slug, or history. The child page names the active learner by nickname and does not show the developer slug. Switching the active learner or archiving any profile is rejected while a lesson session is live. Archiving the active profile requires a non-archived replacement and preserves all sessions, attempts, mastery, ASL practice, and curriculum rows; it is not deletion.

The parent portal has no login or production authorization in this local milestone. The default server host remains loopback-only at `127.0.0.1`. Do not bind it to an untrusted network.

### Dashboard and session history

Every dashboard, session-detail, curriculum, and export query is keyed to the selected learner ID. Browser requests also carry a selection generation and are cancelled when possible, so a late response for a previously selected learner cannot replace the current screen.

The dashboard shows:

- current math and phonics mastery by stable domain and skill, with keyboard-focusable progress bars and an equivalent table;
- chronological scored math/phonics attempts with exact correct or incorrect results and submitted/expected answers;
- chronological manual ASL practice in a separate, explicitly unscored table;
- standalone and mixed sessions with stable session ID, timestamps, completion or stopped-early state, math/phonics scored counts, manual ASL practice, and mixed segment/review details; and
- lesson-type and recent-25/all-up-to-500 session filters.

ASL manual confirmations remain `self_reported`. They are never treated as correct attempts, included in mastery, or placed in a combined accuracy denominator. Older standalone sessions did not persist enough information to distinguish normal completion from stopping early, so ended pre-milestone rows are labeled **Legacy session — finish unknown** in the portal and export instead of being called completed. Known mixed completion or stopped-early status is recovered from its persisted mixed data. Older standalone sessions also did not persist individual skip events, so the portal labels that skip count as unavailable instead of converting it to zero. Mixed-session ASL skip and review information is displayed from the existing persisted mixed summary.

### Per-learner curriculum settings

Each non-archived learner can enable any non-empty ordered subset of Math, Phonics, ASL hand letters, and Mixed adventure, and choose an enabled default. Mixed defaults reuse `MixedLessonPlan` validation:

- math, phonics, and ASL lengths: 1–10 each;
- review length: 0–10; and
- unique scheduled breaks in existing math → phonics → ASL order.

The deterministic internal seed remains `7` and is not a parent-facing setting. The child page polls minimal active-profile configuration, shows only enabled lesson choices, marks the default accessibly, and uses the configured mixed plan. An API request that explicitly names a learner remains a developer/test override and retains standalone Math as its omitted lesson default.

### Portable learner export

**Export learner data** downloads a local, read-only ZIP for exactly the selected learner. Export schema version `1.1` contains these UTF-8 files in a stable order:

- `manifest.json`: schema version, ISO-8601 export timestamp, application version, selected learner profile, and file descriptions;
- `curriculum.json`: enabled/default lessons and mixed lengths/breaks;
- `sessions.csv`: normalized standalone and mixed session rows;
- `attempts.csv`: scored math/phonics attempts only, with how each answer was confirmed and what the recognizer heard;
- `asl_practice.csv`: manual self-reported ASL practice only; and
- `skill_progress.csv`: current math/phonics mastery.

CSV columns and records have deterministic ordering, booleans use lowercase `true`/`false`, missing values are blank, and text cells beginning with `=`, `+`, `-`, `@`, tab, or carriage return receive a leading apostrophe to prevent spreadsheet-formula execution. JSON preserves the nickname exactly, including Unicode. The archive excludes other learners, raw SQLite files, environment values, filesystem paths, browser client IDs, presentation/event logs, audio, and model assets. Export is not an import/restore format.

### Auditory-first behavior

The child view speaks new lesson events through the browser's built-in speech synthesis and mirrors the same deterministic content visually. A server-owned presentation event coordinates one monotonic revision, spoken and displayed text, a named robot behavior, the configured voice profile, and a separate presentation lifecycle (`queued`, `speaking`, `paused`, `completed`, or `interrupted`). Polling does not repeat speech. **Hear it again** creates exactly one fresh presentation revision; pause and resume retain the current revision; stop interrupts speech without skipping or hiding the activity.

This fallback plays through the computer speakers. It does not claim to be Reachy's physical speaker. With `REACHY_BUDDY_SPEECH_OUTPUT=reachy` the `ReachySpeaker` adapter renders the same event offline and plays it on the robot while the browser and ESP32 remain synchronized displays.

#### Browser voice profile and selection

The documented child-friendly default is profile `child-friendly-en-v1`: locale `en-US`, rate `0.82`, pitch `1.05`, and volume `1.0`. These values are validated once in configuration and sent through the API; the child renderer does not carry separate speech constants. Rate is intentionally calm for clear listening, while pitch stays close to the browser voice's natural value. The application never infers or labels a voice by gender, age, ethnicity, or identity.

Voice selection waits briefly for both the immediate `speechSynthesis.getVoices()` result and a delayed `voiceschanged` event, then applies this stable order:

1. an exact `REACHY_BUDDY_VOICE_NAME` match, when configured and installed;
2. a local English voice, ranked by exact configured locale, browser-default flag, language tag, then voice name; or
3. the browser default, by leaving the utterance voice unset.

An unavailable override never blocks a lesson. If no suitable local English voice is installed, browser-default fallback is safe and no voice package is downloaded. The parent console reports both the requested profile and the browser's resolved result. To request an installed voice exactly or adjust the bounded profile:

```bash
REACHY_BUDDY_VOICE_NAME="Exact name from the browser" \
REACHY_BUDDY_VOICE_LOCALE=en-US \
REACHY_BUDDY_VOICE_RATE=0.82 \
REACHY_BUDDY_VOICE_PITCH=1.05 \
REACHY_BUDDY_VOICE_VOLUME=1.0 \
uv run reachy-learning-buddy
```

The presentation acknowledgement API accepts revision-checked browser start, pause, resume, completion, error, and interruption events. Duplicate terminal callbacks are harmless; stale callbacks and acknowledgements from another display cannot finish a newer or owned revision. A bounded 20-second watchdog safely releases learner input when a browser omits its callback. Browser speech absence or failure is shown as a diagnostic and completes the presentation fallback without advancing the lesson.

Speech owns the audio turn while queued, speaking, or paused. During that time answer, confirmation, continue, and microphone/STT APIs are gated. Before a new presentation starts, the child runtime cancels old speech, discards any active recording, stops every microphone track, and invalidates old recorder, utterance, timer, and transcription callbacks. Only completion, interruption, or handled error releases learner input.

## Local speech-to-text

The child view includes push-to-talk microphone input. It intentionally does not listen while Reachy is speaking. A recording is limited to 8 MiB and 12 seconds, converted locally to 16 kHz mono WAV, transcribed, and deleted immediately. The transcript is placed in the answer box for confirmation before the deterministic curriculum scorer sees it.

Typed answers always remain available.

### Phonics and spelling flow

Choose **Phonics** on the child screen to practice short, auditory-first questions with child-friendly letters and pictures. The reviewed content bank covers all twenty-six letters (each with a reviewed sound spelling, recognizer aliases, an example word and a picture), twenty-two CVC words across the five short vowels (**cat**, **hat**, **bat**, **van**, **can**, **bed**, **jet**, **net**, **pen**, **hen**, **pig**, **pin**, **bin**, **dog**, **log**, **fox**, **box**, **sun**, **cup**, **bus**, **bug**, **mug**), the middle vowel sound of each word, and rhyming pairs drawn from that same word list. Speech-recognition variants such as a spoken letter name or spaced spelling are accepted only when they are explicitly listed by the curriculum; grading remains deterministic and exact after harmless case and surrounding punctuation normalization.

Two letters that make the same sound (C and K) share the alias, so a child who says "kuh" is right for both; the shared answer shapes only bound what the interpreter may propose, and each question still decides for itself.

### Number games flow

Choose **Number games** for twelve reviewed math skills: number identification and counting to twenty, comparing two numbers, addition and subtraction within five and within ten, counting pictures, one more and one less, picking the smallest of three numbers, and continuing a number pattern. Counting pictures stop at fifteen because a fourth row of pictures does not fit the ESP32 panel legibly; every other number skill reaches twenty. Prompts that would give the answer away are shown rather than spoken. Answers use the tightest bounded shape that can hold them (`number_0_10` or `number_0_20`), so the voice interpreter is offered the shortest candidate list that can be right and teen homophones ("thirty" for thirteen) are only resolved where a teen is possible.

### Map games flow

Choose **Map games** for a fourth scored domain built for a four-year-old:
every question is answerable from what is on screen and said aloud. The
reviewed bank (`src/reachy_learning/curriculum/geography/bank.py`, one source
note per fact) holds the fifty U.S. states (name, capital, a well-known city
that is not the capital, an outline from public-domain Natural Earth data, and
one landmark or body of water), a world set of twelve countries (capital,
flag from the Noto Color Emoji font, and one famous landmark with a CC0 or
public-domain photo from Wikimedia Commons), the seven continents, and the
five oceans. Five skills draw from it:

- `landmark_recognition`: a landmark photo and "Where is this?" with three named countries;
- `flag_recognition`: a flag and "Which country is this flag?" with three named countries;
- `water_or_land`: "Is Lake Erie water or land?", "Is the Pacific an ocean or a mountain?", "Is Africa a continent or an ocean?";
- `capital_choice`: "What is the capital of Texas: Austin or Dallas?";
- `continent_choice`: "Is Egypt in Africa or Asia?" with the country highlighted on a world map.

Each fact fixes its own reviewed choice list, spoken in the prompt and shown
as cards beside the picture, with the answer at a varying position across the
bank. A sixth skill, `capital_naming` (a free spoken answer scored against the
bank-wide capital list), is off by default and switched on per learner in the
parent console's geography settings. Scoring is exact against the canonical
name plus its reviewed spoken aliases ("America" for the United States,
"Kyro" for Cairo). The answer interpreter receives only the displayed choices
(or the capital list) and matches names, aliases, ordinals ("the first one",
"the middle one"), and close recognizer spellings; it never sees the answer.

The mixed adventure gains an optional geography segment between letter sounds
and hand letters (`geography_items`, 0 to 10, default 0 so existing adventures
are unchanged); when it runs, the break scheduler, review queue, dashboards,
and the learner export (schema 1.2) treat geography like math and phonics.
Pictures are served from `src/reachy_learning/web/static/geography/` with
their provenance manifests and embedded in the ESP32 firmware
(`firmware/esp32/assets/GEOGRAPHY_PROVENANCE.json`); nothing is downloaded at
runtime.

### Question order and session seeds

Skill order is a per-session shuffle rather than a fixed round robin: every skill is asked once before any of them comes back, and two consecutive questions never share a prompt or an answer. Each session derives its own curriculum seed from a per-learner salt and the session id, stores it with the session, and shows it in the parent session detail so a parent can replay exactly what a child saw (`POST /api/session/start?developer=true` with `{"seed": <value>}`). The seed is developer and parent data: it never appears in a child-facing response or an ESP32 frame, because knowing it would predict the next question. A mixed plan may still pin its own `seed`, `REACHY_BUDDY_RANDOM_SEED` still pins every session of one process, and the deterministic tests keep passing their explicit seeds.

Use **Give me a hint** more than once to hear progressively more specific help. Each new question starts again at its first hint. The exact lesson event sent to speech output is also exposed to the browser for display, and the microphone stays disabled until that speech event finishes.

### ASL fingerspelling flow

Choose **Hand letters** on the child screen to practice the ASL fingerspelled alphabet in deterministic A–Z order. Each card has a large local reference illustration and a short instruction. **J** and **Z** are labeled as moving letters and include an arrow plus a cue to trace the letter in the air. The published illustration perspective is kept consistent and is never mirrored by the application; left-handed learners can mirror the handshape and the J/Z path.

The **I made the sign** button remains disabled until the browser finishes speaking the card instruction. **Hear it again** speaks the same card event and gates confirmation again. **Skip this one** advances without recording practice. Speech-to-text and typed-answer controls are hidden because ASL cards are not scored questions.

Each confirmation is keyed to the displayed stable activity ID, consumed once, and stored in SQLite as `confirmation_method=manual` and `outcome=self_reported`. ASL practice does not create an answer attempt, a `correct` value, or a mastery change. The parent console lists these completions separately from scored attempts and skill mastery. No camera API, permission, landmark model, or automatic grading is used.

The bundled artwork is the public-domain WPClipart ASL letter series distributed through Wikimedia Commons. Source, author, license evidence, retrieval date, per-file URLs, review references, presentation orientation, and modifications are recorded in [`src/reachy_learning/web/static/asl/provenance.json`](src/reachy_learning/web/static/asl/provenance.json).

### Mixed-adventure flow

Choose **Mixed adventure** for one deterministic session in this order: number games, letter sounds, an optional map-games segment, hand letters, then a current-session review. The resolved default plan is:

- 2 math questions;
- 2 phonics questions;
- 0 geography questions (the segment is skipped until a parent sets `geography_items`);
- 2 ASL reference cards;
- up to 3 review items;
- deterministic seed `7`; and
- one wiggle break after phonics.

Segment transitions, breaks, and the review introduction are real lesson states rather than placeholder questions. Each is spoken and mirrored on screen with its own event revision. **Ready** stays disabled until the browser finishes that narration. During any narration or break, answer, microphone, hint, skip, repeat, and ASL-confirmation actions are gated so recording cannot overlap Reachy's speech. A repeated continue request is harmless and cannot advance past an active item.

The review queue uses only stable activities already shown in that session. In first-occurrence order, it includes math or phonics questions that were answered incorrectly, hinted, or skipped, plus ASL cards that were skipped. Stable identities are de-duplicated, the queue is capped by the configured review length, and empty slots are not filled. Reviewed math/phonics questions create ordinary scored attempts and mastery updates. Reviewed ASL cards still use **I made the sign** and create only manual, self-reported practice.

The child summary celebrates effort without showing score details. The parent console exposes the resolved plan, segment progress, review identities, and persisted mixed-session history. Its summary keeps math and phonics attempts/correct attempts under `scored`, and ASL manual practice/skips under `self_reported_practice`; it never calculates an accuracy that includes ASL.

The parent/developer API can override the default plan when starting a mixed session:

```json
{
  "learner": "demo-child",
  "lesson_type": "mixed",
  "plan": {
    "math_items": 2,
    "phonics_items": 2,
    "geography_items": 0,
    "asl_items": 2,
    "review_items": 3,
    "seed": 7,
    "breaks_after": ["phonics"]
  }
}
```

Core segment lengths must be integers from 1–10 (geography from 0–10), review length from 0–10, seed from 0–2,147,483,647, and break names must be unique, ordered from `math`, `phonics`, `geography`, and `asl`, and name only segments with items. Invalid, unknown, coerced, duplicated, or excessive values are rejected. The API default remains a standalone math session when `lesson_type` is omitted.

### Laptop / CPU backend

On Omarchy, install the offline `whisper.cpp` CLI:

```bash
omarchy pkg add whisper-cpp ggml-cpu
```

Download the English base model (about 142 MiB):

```bash
mkdir -p data/models
curl -L --fail --output data/models/ggml-base.en.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin
```

Start the app with local STT:

```bash
REACHY_BUDDY_STT=whisper_cpp uv run reachy-learning-buddy
```

The browser asks for microphone permission only after **Start talking** is pressed.

### Raspberry Pi 5 + original Raspberry Pi AI Kit

The target hardware is the **Raspberry Pi AI Kit with Extended Turbine Case, Fan and Mega Heat Sink**, SKU `RSP-AI-C4-BLK-HFE`. The accelerator is the original Raspberry Pi AI Kit: an M.2 HAT+ with a 13 TOPS Hailo-8L. It is functionally equivalent to the later 13 TOPS Hailo-8L AI HAT+, but it is not the 26 TOPS Hailo-8 or the Hailo-10H.

Hailo's official standalone speech-recognition app supports Whisper `base` and `tiny` on Hailo-8L through the low-level HailoRT API. This project selects `base` for accuracy with young speech.

On the Pi, the validated deployment uses the official Raspberry Pi `hailo-all`
stack with HailoRT 4.23.0 and the Hailo Apps 26.03.1 `speech-rec` extra. Then
point this app at the Python environment containing `hailo_apps`:

```bash
REACHY_BUDDY_STT=hailo \
REACHY_BUDDY_HAILO_PYTHON=/path/to/hailo-apps/.venv/bin/python \
uv run reachy-learning-buddy
```

The Hailo adapter invokes the official audio-file workflow with `--arch hailo8l --variant base`; the only retained resources are the matching base HEFs and decoder assets. See [`deploy/pi/README.md`](deploy/pi/README.md) for the pinned commit, checksums, provenance, and validation evidence, including a real browser push-to-talk → confirmation → deterministic-score turn. Until the Pi is available, the same API and UI are exercised with `whisper.cpp` on the laptop. Physical Reachy robot selection remains a separate later adapter; STT does not depend on it.

Official references: [Hailo speech recognition for Hailo-8/8L/10H](https://github.com/hailo-ai/hailo-apps/tree/main/hailo_apps/python/standalone_apps/speech_recognition), [Raspberry Pi AI software](https://www.raspberrypi.com/documentation/computers/ai.html), and [whisper.cpp CLI](https://github.com/ggml-org/whisper.cpp/tree/master/examples/cli).

## Streaming speech boundary (phase 1)

Streaming recognition sits behind one provider-independent boundary in `src/reachy_learning/speech/`: `SpeechProvider` (`connect`, `send_audio`, `close`), a gateway-owned `SpeechSession`, and a strictly validated `SpeechEvent` union (`partial_transcript`, `final_transcript`, `speech_started`, `speech_ended`, `error`) with bounded text, speaker IDs, and error details. `SpeechGateway` owns at most one session at a time, holds the microphone side of the audio-turn lock while it is open, refuses to open while a presentation is queued, speaking, or paused, and cancels an open session the moment Reachy starts speaking again. It forwards only normalized events; provider names appear solely in parent developer diagnostics.

Turn-taking is deterministic: a transcript is proposed only after the provider has reported both `speech_ended` and a `final_transcript` for that stretch of speech, and partial transcripts never reach the lesson engine. When two speakers take turns (for example a parent prompting, then the child answering), the last completed segment is proposed. A small deterministic normalizer prepares the confirmation text only: letters spoken with pauses (`C, A, T`) become a spelling (`CAT`), consecutive repeats collapse, "start over" and correction words such as "no wait" discard what came before them, and filler words are dropped. Silence and caption-only results never become a proposal.

The loopback application exposes `WS /api/speech/realtime` when `REACHY_BUDDY_SPEECH_PROVIDER=mock`; it never exists on the physical device gateway. The client sends `start` (optionally naming a mock fixture such as `spelling_cat`, `hesitation`, `self_correction`, or `parent_then_child`), base64 `audio_chunk` messages (at most 2048 audio bytes each, so a message fits the 4096-byte WebSocket cap, and 512 per session), then `end` or `cancel`; the server answers with session state and normalized events. A proposal is collected through `POST /api/speech/transcript`, which has the same confirmation-required contract as `/api/microphone/transcript`: nothing is scored until the learner or parent confirms it through the ordinary answer API. The mock provider is deterministic and audio-free.

### Meta Muse Voice Transcribe (cloud, opt-in)

`REACHY_BUDDY_SPEECH_PROVIDER=muse` selects `MuseSpeechProvider`, a client for the Meta Model API realtime endpoint (`wss://api.meta.ai/v1/asr/realtime`, model `muse-voice-transcribe-1.0`). It sends one handshake frame with the bearer token, raw 16 kHz signed 16-bit mono PCM binary frames at real-time pace, and `endStream`; it maps `speechStart`, `transcript`, `speechEnd`, `speechComplete`, `speaker`, and `error` onto the normalized events, so the gateway, gating, confirmation path, and tests are identical to the mock. The key comes only from `REACHY_BUDDY_MUSE_API_KEY` (or Meta's `MODEL_API_KEY`) in the environment, never from a file in Git; startup fails closed without it, the key is excluded from settings output and scrubbed from error details, and the provider name never reaches learner-facing responses. `REACHY_BUDDY_MUSE_MODE` chooses `endpointing` (default), `diarization` (speaker labels become `speaker_id`s), or `push_to_talk`. This is a cloud service: audio leaves the Pi while a session is open, and Meta bills per audio minute.

When streaming speech is enabled, the child page shows **Talk from this device**: it captures the browser microphone, downsamples to 16 kHz PCM, streams bounded chunks to `WS /api/speech/realtime`, shows partial transcripts as "Hearing: …", and drops the confirmed text into the answer box through `POST /api/speech/transcript`. Reachy's own microphone button keeps its existing capture path.

### Voice-first turns (auto-listen, interpretation, spoken confirmation)

With Reachy's microphone streamed (`REACHY_BUDDY_MICROPHONE_STT=stream`) the
lesson can run without a tap:

- `REACHY_BUDDY_AUTO_LISTEN=on` (default `off`) makes Reachy open a microphone
  turn by itself as soon as a scored question, hint, or its own voice prompt
  has finished playing. It never starts while a presentation is queued,
  speaking, or paused, while the microphone reports silence or is degraded,
  while the audio board's DSP is not responding, or for an ASL card. If a turn
  yields nothing usable Reachy says one short nudge ("I didn't hear you. Say
  the number.") and listens once more; after that it stops and leaves the
  buttons in charge. At most four automatic turns run per question.
- `REACHY_BUDDY_VOICE_CONFIRMATION=voice` (default `tap`) echoes a confident
  candidate ("I heard five!") and submits it through the ordinary answer path
  once the echo has played; below `REACHY_BUDDY_VOICE_CONFIDENCE_THRESHOLD`
  (default `0.8`) Reachy asks "Did you say five?" and listens for yes or no
  (a repeated answer counts as yes; "no" gets "Okay. Say it one more time.").
  "Say it again" and "I don't know" call the existing repeat and hint actions.
  `tap` keeps today's behaviour exactly: the proposal waits in the answer box.
- The answer interpreter (`src/reachy_learning/speech/interpret.py`) receives
  only the transcript, the question's answer shape (`number_0_10`, `letter`,
  `letter_sound`, `beginning_sound`, `cvc_word`) and that shape's accepted
  forms; it never sees the expected answer and never marks anything correct.
  Deterministic rules run first (fillers, "I think it's", number words and
  digits, letter names, reviewed sound aliases, spelled letters, corrections,
  repeat and help phrases). `REACHY_BUDDY_ANSWER_INTERPRETER=muse_spark`
  (default `rules`) sends only the residue the rules are unsure about to the
  Meta Model API chat endpoint (`muse-spark-1.3` on the existing Muse key, a
  frozen system prompt, JSON-schema output, `reasoning_effort=minimal`, one
  attempt, `REACHY_BUDDY_INTERPRETER_TIMEOUT_SECONDS` default `2`); any
  failure returns the rules result. The model tier is never a "contributor"
  tier. Vendor names appear only in developer diagnostics.
- Every scored attempt records `confirmation` (`typed`, `tap`, `voice_echo`,
  `voice_yes`), the transcript it came from, the interpreted candidate and
  confidence, and `interpreter_source` (`rules` or `model`, never a vendor).
  The parent console's attempt table and `attempts.csv` (export schema `1.1`)
  show them. Typed answers always work; the microphone button stays as a
  manual retry, and the child page shows listening, hearing, echo, and
  asking status lines.

## Tailnet access and CI

On the Pi, Tailscale Serve proxies the loopback listener to tailnet devices only (see `deploy/pi/README.md`). `REACHY_BUDDY_TAILNET_ALLOWED_LOGINS` (comma-separated tailnet logins) limits every page and API except `/health` to those accounts by checking the identity header Serve adds to proxied requests; loopback callers carry no such header and are unaffected. GitHub Actions (`.github/workflows/tests.yml`) runs the test suite, byte-compilation, JavaScript syntax checks, and shellcheck on every push to `main` and every pull request; the browser tests skip without Chromium and no secrets or hardware are needed.

## Test

```bash
uv run pytest
```

## Optional Reachy Mini MuJoCo simulation

The default install intentionally excludes the Reachy SDK so hardware-free development stays small and reliable. The adapter follows the official SDK's current `ReachyMini()` / `goto_target()` APIs and connects to the same localhost daemon used by simulation.

Install the optional dependency (the pinned SDK 1.10.0 with MuJoCo; the
`reachy-hardware` extra installs the same SDK without MuJoCo for the Pi):

```bash
uv sync --group dev --extra reachy
```

Run the official simulator in terminal 1:

```bash
uv run reachy-mini-daemon --sim --scene minimal
```

For stable motion-only development without camera/audio plugins or a simulator window:

```bash
uv run reachy-mini-daemon --sim --scene minimal --headless --no-media
```

Run this app against it in terminal 2:

```bash
REACHY_BUDDY_ROBOT=mujoco uv run reachy-learning-buddy
```

If the Reachy/MuJoCo dependency does not install cleanly, leave `REACHY_BUDDY_ROBOT=mock` (the default); all lesson and progress features continue to work.

On this Arch/Omarchy development machine, Reachy Mini 1.10.0 and MuJoCo 3.3.0 install successfully and headless motion control is verified. The visible simulator currently needs additional GStreamer plugins (`rtpvrawpay`, `udpsink`, and `webrtcsink` are missing); see the official GStreamer guide linked below.

## Architecture and safety boundaries

The lesson engine owns state transitions and asks `RobotPort` for named behaviors. It never sends motor coordinates. `MuJoCoReachyRobot` and `ReachyMiniRobot` translate those behavior names into SDK targets through one shared bounded motion table. Mixed lessons layer a validated plan/coordinator over the same domain generators, scorers, hints, ASL manual-confirmation path, and persistence methods used by standalone lessons.

Likewise, curriculum question generation and answer scoring are deterministic. ASL reference cards use a separate manual-confirmation path and `practice_completions` table so self-reported practice cannot be mistaken for scored mastery. A future LLM may phrase prompts or encouragement and choose among predefined lesson actions, but it must not score answers, mutate mastery, invent ASL signs, or control motors.

The V0 mastery algorithm is intentionally visible: a correct response adds `0.12`, an incorrect response subtracts `0.05`, and the result is bounded between `0.0` and `1.0`.

## Current SDK assumptions

Checked against the official Reachy Mini documentation on 2026-08-31:

- The Python SDK supports Python 3.10–3.13, so this project targets Python 3.12.
- Simulation is installed with the `reachy-mini[mujoco]` extra.
- On Linux, simulation runs with `reachy-mini-daemon --sim`; `--scene minimal` is supported.
- The simulation daemon listens on `localhost:8000`; this app uses port 8042 to avoid a conflict.
- Client code connects using `ReachyMini()` and smooth named gestures use `goto_target()`.
- `media_backend="no_media"` avoids claiming camera/audio resources during this milestone.

Official references: [SDK quickstart](https://github.com/pollen-robotics/reachy_mini/blob/main/docs/source/SDK/quickstart.md), [simulation guide](https://github.com/pollen-robotics/reachy_mini/blob/main/docs/source/platforms/simulation/get_started.md), [Python SDK reference](https://github.com/pollen-robotics/reachy_mini/blob/main/docs/source/SDK/python-sdk.md), and [GStreamer installation](https://github.com/pollen-robotics/reachy_mini/blob/main/docs/source/SDK/gstreamer-installation.md).

## Next milestones

The prioritized implementation backlog lives in [`TODO.md`](TODO.md). The laptop-testable portion of milestone 7 is complete. Physical-board validation remains separate: do not record the PCB revision, touch controller, rotation, GPIO map, usable heap, or firmware toolchain until SKU `28154` hardware is available.
