# Remote follow-ups: streamed robot microphone, sound cues, tailnet identity, CI

Work in the repository root on a new branch
`remote/streamed-mic-and-cues` created from `main` (head `784d73a`, already
deployed to the Pi). The owner is away from the robot: nobody can look at the
ESP32 screen, press BOOT/RESET, or listen to Reachy in the room. Everything
below must be verifiable from the laptop plus SSH to the Pi over the tailnet,
or it stays out of scope. Do not block on anything that needs hands or ears;
record it in the handoff and continue.

## Hard boundaries (no exceptions)

- The Pi is `<linux-user>@<tailnet-host>` over the tailnet (MagicDNS short name;
  strict host-key checking, key already pinned). You may read state, deploy
  with `deploy/pi/deploy_snapshot.sh <linux-user>@<tailnet-host>`, edit
  `/etc/reachy-learning-buddy/environment` with `sudo -n`, and restart
  `reachy-learning-buddy.service`. Do not reboot the Pi, touch USB devices,
  flash or re-provision the ESP32 (`scripts/flash_esp32.py`,
  `scripts/provision_esp32.py`, `scripts/restore_factory_esp32.py`), run
  `scripts/reset_reachy_audio.py`, or change the Reachy daemon unit.
- Secrets: `META_API_KEY` and `ELEVEN_LABS_API_KEY` live only in
  the ignored local `.env` file and
  in the Pi environment file. Read them by variable name, pipe values without
  printing them, never commit, log, or echo them, and never put them in a
  URL. Never commit addresses, MACs, serials, tailnet names, learner data,
  audio, or transcripts. The repo `.env`, `.local/`, `data/voice-cache/`,
  `data/main.kcl`, builds, `managed_components/`, and `sdkconfig` stay
  untracked; never modify or stage `data/main.kcl`.
- Do not change curriculum content, deterministic scoring, mastery, the
  presentation-ownership rules, the audio-turn lock semantics
  (`AudioTurnLock`: exactly one of speaker/microphone), the loopback bind, the
  physical-gateway isolation, uvicorn's `ws_max_size=4096`, or the rule that
  no STT result is scored before confirmation. Do not add camera-based ASL
  grading. Do not change robot motion tables or the active voice
  (`REACHY_BUDDY_VOICE_CACHE_VOICE=jessica`) without asking.
- `uv run pytest` must be green after every task. If a change cannot be made
  green, revert it and record why. Commit locally with clear messages; push
  only at the end after the scan in "Verification".
- Use `AskUserQuestion` only for a decision that changes the work materially;
  the owner may not answer for hours, so default to the stated assumptions.

## Read first

`AGENTS.md`, `README.md` (sections "Physical Reachy Mini Lite", "Streaming
speech boundary", "Meta Muse", "Voice cache"), `TODO.md`,
`deploy/pi/README.md`, `docs/device-protocol.md`,
`src/reachy_learning/audio/{ports,gstreamer,cache,fakes}.py`,
`src/reachy_learning/speech/{provider,events,realtime,muse,mock_provider,reachy,stt}.py`,
`src/reachy_learning/presentation.py`, `src/reachy_learning/web/app.py`,
`src/reachy_learning/web/static/{child.js,console.js}`,
`scripts/build_voice_cache.py`, `src/reachy_learning/curriculum/utterances.py`,
and `tests/{test_speech_gateway,test_muse_provider,test_audio_resilience,test_voice_cache,test_physical_reachy}.py`.

## Verified starting state (re-verify, do not assume)

- Pi runs commit `784d73a`: `curl http://127.0.0.1:8042/health` on the Pi
  reports it. Environment: `REACHY_BUDDY_SPEECH_OUTPUT=reachy`,
  `REACHY_BUDDY_MICROPHONE=reachy`, `REACHY_BUDDY_STT=hailo`,
  `REACHY_BUDDY_TTS_ENGINE=piper`, `REACHY_BUDDY_SPEECH_PROVIDER=muse`,
  `REACHY_BUDDY_VOICE_CACHE_ROOT=<USER_HOME>/.local/share/reachy-learning-buddy/voice-cache`,
  `REACHY_BUDDY_VOICE_CACHE_VOICE=jessica`, physical gateway enabled on the LAN
  address:8443, display adapter disabled (the ESP32 uses the gateway).
- Tailscale Serve proxies `https://reachy-mini.<tailnet>.ts.net/` to loopback
  8042 (tailnet only; `tailscale funnel status` must keep saying tailnet only).
  uvicorn runs with `proxy_headers=False`; the WebSocket check requires a
  same-origin page (Host or X-Forwarded-Host).
- Muse works end to end: a Piper-spoken phrase streamed through
  `WS /api/speech/realtime` in 2048-byte chunks produced partials,
  `speech_ended`, `final_transcript`, and a proposal consumed by
  `POST /api/speech/transcript` (`tests/test_muse_provider.py` has the fake
  server; the live check script pattern is in the session handoff: synthesize
  with Piper on the Pi, resample to 16 kHz, stream at real-time pace).
- The Jessica voice cache (571 sentences) is active; `/api/parent/voices`
  reports `engine: cached`, and lesson lines play with zero fallback misses.
  Bella, Alice, and Sarah exist as 14-sentence previews.
- ESP32 is connected to the Pi's gateway in touch mode on the wording-parity
  firmware; it acknowledges frames. Its serial console is on the Pi
  (`/dev/serial/by-id/usb-Espressif_*`); open it reset-free only (see
  `open_link` in `scripts/provision_esp32.py`) and only for reading.
- Piper on the Pi synthesizes at RTF about 0.14; Hailo Whisper takes about
  16 s per turn, dominated by CLI start-up.
- Test suite: 192 passing, including 7 headless-browser tests.

## Task 1: stream Reachy's own microphone through the speech gateway

Goal: when `REACHY_BUDDY_MICROPHONE=reachy` and a streaming provider is
configured, `POST /api/microphone/start` captures from the Reachy device and
streams it live into the existing `SpeechGateway` (Muse today, mock in tests)
instead of recording a WAV for Hailo, so a turn ends by endpointing in about
two seconds rather than sixteen.

1. Add a streaming capture port beside `AudioCapturePort` (for example
   `AudioStreamPort.stream(on_chunk, *, stop_event, cancel_event, chunk_bytes=2048, max_seconds)`)
   with a GStreamer `pulsesrc → appsink` implementation delivering 16 kHz mono
   S16LE chunks and a fake implementation that replays a WAV or a silent/tone
   fixture at real-time pace. Reuse `find_pulse_device`; keep device selection
   by description.
2. Add a `ReachyMicrophone` mode (setting `REACHY_BUDDY_MICROPHONE_STT=file|stream`,
   default `file` so nothing changes until enabled) that opens one gateway
   session, feeds chunks, stops on `speech_ended`, endpointing, `max_seconds`,
   an explicit stop, or presentation gating, and leaves the proposal in the
   same `consume()`/`/api/microphone/transcript` confirmation path. It must
   hold the microphone side of the audio-turn lock exactly once (the gateway
   already acquires it; do not double-acquire), release on every exit, cancel
   when Reachy starts speaking, and report the silence diagnostic when the
   stream's peak is zero. Digital silence must never be sent for transcription
   for more than `max_seconds`.
3. Child page: when the server reports stream mode, the Reachy microphone
   button reads "Talk to Reachy", shows partials as "Hearing: …", and stops
   automatically when the proposal arrives; keep the manual stop. Provider
   names must not appear in child-facing responses.
4. Tests (fake stream + mock provider + fake Muse server): happy path, gating
   before and during capture, lock contention with the speaker and with the
   browser streaming session (at most one capture at a time), silence, timeout,
   provider error, cancel, and that no provider field reaches lesson state,
   dashboards, or exports. Keep the existing file-mode tests unchanged.
5. Deploy with `REACHY_BUDDY_MICROPHONE_STT=stream` and verify on the Pi with
   a loopback script that does not need a human: play nothing, call
   `/api/microphone/start` during a scored question, confirm the session opens
   against Muse, that silence produces the silence diagnostic within
   `max_seconds`, and that the lock is released. The spoken-answer check waits
   for the owner; say so in the handoff. If anything about the live device is
   uncertain, leave `REACHY_BUDDY_MICROPHONE_STT=file` on the Pi and report.

## Task 2: small friendly sound cues

1. Add `robot/sounds.py` (or `audio/cues.py`): a `SoundCuePort` with
   `play_cue(name)` for `notice`, `success`, `encourage`, `celebrate`,
   `goodbye`; a silent default; and a cached implementation that plays a short
   PCM clip from a cue directory through the existing `AudioPlaybackPort`
   under the speaker side of the audio-turn lock, never overlapping speech
   (cue first, then the spoken line, or after completion; pick one and
   document it). Cues are optional and bounded (at most 1.5 s each).
2. Generate the clips once on the laptop: procedural tones by default (no
   downloads), optionally ElevenLabs sound effects via
   `scripts/build_voice_cache.py --cues` using the same key handling. Store
   them under `data/voice-cache/cues/` (ignored) and ship to the Pi's cache
   root like the voices.
3. Wire cues to named `RobotBehavior`s in the presentation coordinator behind
   `REACHY_BUDDY_SOUND_CUES=off|on` (default off). Add a console preview entry
   so the owner can audition each cue over the tailnet.
4. Tests with fakes: ordering relative to speech, lock release, disabled by
   default, bounded durations.

## Task 3: restrict the tailnet page to the owner's account

1. Tailscale Serve adds identity headers to proxied requests (verify the exact
   names on the Pi by logging one request's header names, never values, then
   remove the logging). Add `REACHY_BUDDY_TAILNET_ALLOWED_LOGINS` (comma list,
   default empty = no check). When set, a request that carries a Serve identity
   header whose login is not listed gets 403 on every route except `/health`;
   requests with no identity header (plain loopback) are unaffected.
2. Tests via `TestClient` headers. Deploy with the owner's login taken from
   `tailscale status --self --json` on the Pi (do not commit it) and verify a
   tailnet request from this laptop still succeeds.

## Task 4: GitHub Actions CI

Add `.github/workflows/tests.yml`: Ubuntu, `uv sync --group dev --frozen`,
`uv run pytest -q`, `uv run python -m compileall -q src scripts tests`,
`node --check` on every file in `src/reachy_learning/web/static/`, and
`shellcheck deploy/pi/*.sh`. Browser tests must skip cleanly without Chromium.
No secrets, no hardware extras, no network beyond package installs.

## Task 5: diarization check (only if tasks 1 to 4 are green)

Add a fake-server test that Muse `diarization` mode with a parent segment
(speaker A) followed by a child segment (speaker B) proposes the child's
final only. Then, on the Pi, synthesize two different Piper speakers back to
back, stream them through the loopback WebSocket with
`REACHY_BUDDY_MUSE_MODE=diarization` set temporarily, and record whether Meta
labelled two speakers. Restore `endpointing` afterwards and report either way.

## Task 6: housekeeping

Archive the `acceptance-parity` learner through the parent API (it holds only
automated sessions). Update `README.md`, `deploy/pi/README.md`,
`deploy/pi/.env.example`, and `TODO.md` only for what changed.

## Verification before you stop

- `uv run pytest -q`, `uv run python -m compileall -q src scripts tests`,
  `node --check` on every changed JS file, `shellcheck deploy/pi/*.sh`,
  `git diff --check`.
- Scan `git diff main..HEAD` for IP addresses, MAC-like strings, tokens,
  certificates, tailnet names, and learner data; fix before committing.
- On the Pi after the final deploy: `/health` reports the new commit,
  `/api/device/diagnostics` shows the ESP32 still `connected`, the speaker not
  degraded, `audio_turn.owner` null, and the speech gateway provider `muse`.
- Push the branch and open a pull request against `main`; do not merge.

## Handoff

Write `HANDOFF-remote.md` in the scratchpad (not the repository) and summarize
in the final message: commits with hashes, what each task delivered, test
counts, what was deployed and the verified Pi state, anything skipped and why,
and the exact checks that need the owner in the room: speaking an answer to
Reachy in stream mode, listening to the cues, the ESP32 eyes-on rows, and the
display-only rows.
