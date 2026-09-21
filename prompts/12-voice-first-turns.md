# Voice-first turns, richer ESP32 pictures, audio self-recovery

Work in the repository root on a new branch
`voice-first/turn-loop` created from `main` after pull request #1
(`remote/streamed-mic-and-cues`) is merged; if it is not merged yet, branch
from that branch's head instead and say so in the handoff. The owner is on the
LAN and can be at the robot for audible checks and the ESP32 flash, but may
step away: ask once per gate with `AskUserQuestion`, and if there is no answer
carry on with everything that does not need them.

Do the three workstreams in order: A (voice-first turn loop), B (ESP32
pictures), C (audio self-recovery). Commit after each, deploy A and C to the
Pi, build B and flash only with the owner present.

## Hard boundaries (no exceptions)

- The Pi is `<linux-user>@<private-ipv4>` on the LAN (or `<linux-user>@<tailnet-host>`
  over the tailnet); strict host-key checking, keys pinned. Allowed: read
  state, `deploy/pi/deploy_snapshot.sh`, `sudo -n` edits of
  `/etc/reachy-learning-buddy/environment`, restarting
  `reachy-learning-buddy.service`, and flashing the ESP32 from the Pi with
  `uvx --from esptool==4.12.0 esptool.py` (the board is on the Pi's USB, card
  path `3-1.1` is the audio board, `3-1.4` the camera). Not allowed: rebooting
  the Pi, re-provisioning the ESP32, changing the Reachy daemon unit, or
  running the audio-board reboot without the owner's yes.
- Secrets: `META_API_KEY` and `ELEVEN_LABS_API_KEY` live only in
  the ignored local `.env` file and the Pi
  environment file (`REACHY_BUDDY_MUSE_API_KEY` holds the Meta key on the Pi).
  Read by variable name, pipe values without printing, never commit, log, or
  echo them. Never commit addresses, MACs, serials, tailnet names, learner
  data, audio, or transcripts. `.env`, `.local/`, `data/voice-cache/`,
  `data/main.kcl`, builds, `managed_components/`, `sdkconfig` stay untracked;
  never modify or stage `data/main.kcl`.
- Deterministic scoring is the only grader. Speech recognition and the
  language model may extract what the child meant and classify intent; they
  never see the expected answer, never mark anything correct, and their output
  never bypasses the existing `submit_answer` path. Keep curriculum content,
  mastery, presentation ownership, the audio-turn lock semantics, the loopback
  bind, the physical-gateway isolation, the 4096-byte WebSocket cap, and the
  device protocol v1 unchanged. No camera-based ASL grading.
- Do not use any Meta "contributor" model tier (it shares data for training).
  Use `muse-spark-1.3` on the existing key. No other cloud vendor.
- `uv run pytest` must stay green after every task; revert what cannot be
  made green and record it. Commit locally with clear messages; push the
  branch and open a pull request against `main` at the end; do not merge.

## Read first

`AGENTS.md`, `README.md`, `TODO.md`, `prompts/11-remote-followups.md`,
`docs/device-protocol.md`, `docs/esp32-physical-acceptance.md`,
`firmware/esp32/README.md`, `src/reachy_learning/lessons/engine.py`,
`src/reachy_learning/presentation.py`,
`src/reachy_learning/speech/{reachy,provider,muse,spelling,events}.py`,
`src/reachy_learning/curriculum/{questions,math/questions,phonics/questions,utterances}.py`,
`src/reachy_learning/audio/{cues,cache,gstreamer}.py`,
`src/reachy_learning/web/app.py`, `src/reachy_learning/web/static/child.js`,
`src/reachy_learning/display/labels.py`, `firmware/esp32/main/rlb_ui.c`,
`scripts/build_esp32_assets.py`, `scripts/reset_reachy_audio.py`, and
`tests/{test_streamed_microphone,test_speech_gateway,test_muse_provider,test_physical_reachy,test_display_labels,test_sound_cues}.py`.

## Verified starting state (re-verify)

- Pi runs the head of `remote/streamed-mic-and-cues` with
  `REACHY_BUDDY_MICROPHONE=reachy`, `REACHY_BUDDY_MICROPHONE_STT=stream`,
  `REACHY_BUDDY_SPEECH_PROVIDER=muse`, `REACHY_BUDDY_MUSE_MODE=endpointing`,
  `REACHY_BUDDY_SOUND_CUES=on`, Jessica voice cache active, tailnet allowlist
  set. `/api/child/config` reports `microphone_mode: stream`.
- A streamed turn through Muse returns partials, `speech_ended`, and a final
  in about two seconds; the proposal lands in `consume()` /
  `POST /api/microphone/transcript` and waits for a tap on Answer.
- The XMOS audio board halts every few hours: capture becomes digital silence
  and its control reads raise. `device.write("REBOOT", [1])` through
  `reachy_mini.media.audio_control_utils.init_respeaker_usb` fixes it in about
  12 s; `scripts/reset_reachy_audio.py` wraps that behind a typed
  confirmation. Its health probe is not usable non-interactively. The board's
  echo canceller removes Reachy's own speaker output from the microphone, so
  self-played audio never tests the microphone; a human voice does.
- The number-identification prompt no longer speaks the number (fixed on
  `main` at d54b62b).
- Meta Model API: `POST https://api.meta.ai/v1/chat/completions`,
  OpenAI-compatible, `Authorization: Bearer <key>`, structured output via
  `response_format: {"type": "json_schema", "json_schema": {"name": ..., "schema": {...}}}`
  (no recursive schemas), model `muse-spark-1.3` at about $1.25 in / $4.25 out
  per million tokens. Verify the endpoint once with a tiny request before
  building on it and record the observed response shape (keys only).

## Workstream A: voice-first turn loop

Goal: after Reachy asks a scored question it listens by itself, understands a
four-year-old's phrasing, confirms by voice when unsure, and the deterministic
scorer grades. No tap is needed in the normal case; the buttons remain.

1. **`AnswerInterpreterPort`** in `src/reachy_learning/speech/interpret.py`.
   Input: the raw transcript (bounded), the question's answer shape
   (`number_0_10`, `letter`, `letter_sound`, `beginning_sound`, `cvc_word`) and
   the bounded list of accepted forms for that shape (letters, number words,
   the reviewed sound aliases), never the expected answer. Output dataclass:
   `intent` in `answer | repeat | help | unclear`, `candidate` (bounded,
   normalized), `confidence` in 0..1, `source` in `rules | model`.
   - `RuleInterpreter` first: fillers, "I think it's", "um", number words and
     digits, single letters and letter names, sound aliases, "say it again" /
     "what?" as `repeat`, "I don't know" / "help" as `help`, reuse
     `spelling.normalize_for_confirmation`. Deterministic, unit-tested with a
     table of at least 40 child phrasings.
   - `MuseSparkInterpreter` second, only when rules are unsure: one chat
     completion with a frozen system prompt, JSON-schema output matching the
     dataclass, `max_tokens` about 60, a 2 s timeout, no retries in the turn,
     key scrubbed from errors, provider name never in child-facing responses.
     Any failure returns the rules result.
   - A `FakeInterpreter` for tests and a local fake HTTP server test for the
     Muse Spark client (mirror `tests/test_muse_provider.py`).
2. **Auto-listen.** Setting `REACHY_BUDDY_AUTO_LISTEN=off|on` (default off;
   enable on the Pi). When a scored question's presentation completes and the
   microphone is in stream mode, the engine starts a microphone turn itself.
   Respect `input_gated`, the audio-turn lock, and the streamed-microphone
   rules; never start while the microphone reports silence or is degraded;
   never for ASL cards. If the turn yields nothing usable: speak one short
   nudge (a new cached sentence such as "I didn't hear you. Say the number."),
   listen once more, then stop and leave the buttons. Add the nudge and the
   confirmation sentences to `curriculum/utterances.py` and rebuild the
   Jessica cache for the new sentences only (`scripts/build_voice_cache.py`
   skips cached ones).
3. **Voice-first confirmation.** Setting `REACHY_BUDDY_VOICE_CONFIRMATION=tap|voice`
   (default `tap`; enable `voice` on the Pi). In `voice` mode a candidate with
   confidence at or above a threshold (start at 0.8) is echoed ("I heard
   five!") and submitted through the existing `submit_answer`; below the
   threshold Reachy asks "Did you say five?" and listens for yes/no (rules:
   yes/yeah/yep/right vs no/nope/wrong; a repeated answer counts as yes);
   `repeat` and `help` intents call the existing repeat and hint actions.
   `tap` mode keeps today's behaviour exactly. Typed answers always work.
4. **Records and surfaces.** Each attempt keeps `transcript`, `candidate`,
   `confidence`, `interpreter_source` ("rules" or "model", never a vendor),
   and `confirmation` ("typed", "tap", "voice_echo", "voice_yes"); show them
   in the parent console attempt table and include them in exports. Child
   page: status lines for listening, hearing, echo, and asking; the microphone
   button stays as manual retry.
5. **Tests.** Interpreter table, model fallback and scrubbing, auto-listen
   start conditions and nudge limit, both confirmation modes end to end with
   the fake stream and mock provider, lock and gating under auto-listen, that
   no provider field reaches lesson state, dashboards, or exports, and that
   `tap` mode is byte-for-byte the previous behaviour.
6. **Deploy and verify.** Enable the three settings on the Pi. Automated:
   silence path (nudge once, then buttons) and the interpreter's live Muse
   Spark call with a fixed phrase. Owner check: answer a math and a phonics
   question out loud, including one mumbled answer and one "say it again".

## Workstream B: ESP32 pictures

Goal: the board shows the same pictures and layouts the child page shows.

1. Extend `scripts/build_esp32_assets.py` to generate colour images (RGB565
   with alpha, two sizes, about 64 px and 120 px) for the curriculum pictures:
   star, apple, ball, moon, sun, turtle, cat, dog, from a reviewed
   openly-licensed emoji set (Noto or Twemoji; record source, version,
   licence, and hashes in a provenance manifest beside the ASL one). No
   runtime downloads. Map emoji string to asset id in firmware
   (`rlb_picture_asset(const char *emoji)`), no protocol change.
2. `rlb_ui.c` layouts per `visual_kind`: `objects` as a grid of real pictures
   (counts 1 to 10), `choice` as two large number cards, `equation` as big
   glyphs with the operator, `number` as one giant glyph, `letter` and
   `letter_sound` as a letter card plus the example picture, `picture_word`
   as picture plus word, `cvc_word` as picture plus blanks. Keep every control
   at 214x54, the 4096-byte limit, revision handling, and the label tables.
   Extend `tests/test_display_labels.py` with a table test that every emoji
   the curriculum can emit has a firmware asset.
3. Build the application and component-test images with the pinned toolchain
   exactly as `firmware/esp32/README.md` describes; record sizes against the
   8 MiB partition. Flash from the Pi only when the owner says yes, then
   re-run the frame pass from `docs/esp32-physical-acceptance.md` and ask the
   owner to confirm the pictures on screen.

## Workstream C: audio self-recovery

1. Console button "Reset Reachy audio" behind a confirmation dialog, calling
   `POST /api/parent/audio/reset` which runs the soft reboot (the same
   `REBOOT` control write) in a thread, waits for the DSP to answer, and
   reports `rebooted | still_halted | healthy | unavailable`. Loopback and
   allowlisted tailnet callers only. Fake-backed tests.
2. Honest health: `/api/device/diagnostics` gains `audio_board` with
   `dsp_responding` (control reads) and `capture_silent_streak`; the microphone
   snapshot's silence diagnostic already exists. Auto-listen must not start
   while `dsp_responding` is false.
3. Optional if time allows: when the microphone reports two consecutive
   silent captures and `dsp_responding` is false, log a bounded diagnostic and
   offer the reset on the child page as a parent-only hint; do not reboot
   automatically without the console confirmation.

## Verification before you stop

- `uv run pytest -q`, `uv run python -m compileall -q src scripts tests`,
  `node --check` on every changed JS file, `shellcheck deploy/pi/*.sh`,
  `git diff --check`, the firmware builds from B.
- Scan `git diff main..HEAD` for IP addresses, MAC-like strings, tokens,
  certificates, tailnet names, and learner data.
- On the Pi after the final deploy: `/health` reports the new commit, the
  ESP32 is `connected`, the speaker is not degraded, `audio_turn.owner` is
  null, the gateway provider is `muse`, and the three new settings are on.
- Push the branch and open a pull request against `main`; do not merge.

## Handoff

Write `HANDOFF-voice-first.md` in the scratchpad (not the repository) and
summarize in the final message: commits with hashes, what each workstream
delivered, test counts, firmware sizes, the live Muse Spark response shape
(keys only), what was deployed and verified, anything skipped and why, and
the exact checks that still need the owner.
