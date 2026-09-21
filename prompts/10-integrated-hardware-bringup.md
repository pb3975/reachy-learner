# Integrated Pi + Reachy Mini Lite + ESP32 bring-up

Work in the repository root and take the user
interactively through the first complete connected-hardware bring-up. The Pi is
reachable as `<linux-user>@<private-ipv4>`; ask for the current private address if it is
not supplied with this prompt. Use strict SSH host-key checking. Operate safe,
read-only checks autonomously, but pause at every install, flash, robot-motion,
audio-playback, network/firewall, service-enable, reboot, or destructive gate
with the exact proposed action and why it is needed.

The desired outcome is a reproducible deployment in which:

- the physical Reachy Mini Lite speaks each question first and performs only
  named, bounded gestures;
- the same event/revision is displayed on the child app and the physical
  Waveshare ESP32 screen;
- the physical Reachy microphone supplies push-to-talk audio to local Hailo-8L
  Whisper, with the transcript shown for confirmation before deterministic
  scoring;
- listening is impossible while speech is queued, speaking, or paused;
- typed answers remain available;
- the learner/parent web app remains on Pi loopback, while only the authenticated
  WSS device gateway is reachable on the trusted home LAN; and
- MuJoCo, browser speech/microphone, fake adapters, and the ESP32 emulator remain
  working fallbacks.

Do not claim success from automated tests alone. The user must confirm the
physical screen, touch, sound, microphone, and each deliberately tiny robot
motion.

## Read first

Read completely before changing anything:

- `AGENTS.md`
- `README.md`
- `TODO.md`
- `docs/hardware-targets.md`
- `docs/device-protocol.md`
- `docs/esp32-physical-acceptance.md`
- `deploy/pi/README.md` and all files under `deploy/pi/`
- `prompts/08-physical-esp32.md` and `prompts/09-pi-tailnet-deployment.md`
- the current robot, speech, presentation, display, configuration, and web
  adapter code and their tests

Use current primary sources, particularly:

- Reachy SDK installation:
  <https://github.com/pollen-robotics/reachy_mini/blob/main/docs/source/SDK/installation.md>
- Reachy quickstart:
  <https://github.com/pollen-robotics/reachy_mini/blob/main/docs/source/SDK/quickstart.md>
- Reachy Python/media API:
  <https://github.com/pollen-robotics/reachy_mini/blob/main/docs/source/SDK/python-sdk.md>
- Reachy troubleshooting:
  <https://github.com/pollen-robotics/reachy_mini/blob/main/docs/source/troubleshooting.md>
- Reachy audio controls:
  <https://github.com/pollen-robotics/reachy_mini/blob/main/docs/source/platforms/reachy_mini/media_advanced_controls.md>
- Waveshare SKU 28154 documentation already cited in the repository
- Raspberry Pi AI Kit/Hailo and Hailo Apps sources already pinned in
  `deploy/pi/README.md`

Pin the Reachy SDK to a reviewed stable version compatible with Python 3.12 and
ARM64. Do not follow an unpinned `main` branch or run remote `curl | sh` without
first inspecting what it installs.

## Verified starting state (re-verify it)

These facts were observed read-only immediately before this prompt was written.
Treat device IDs, addresses, credentials, host keys, and network names as private
runtime data; do not commit or quote them in public logs.

### Repository state

- `main` is two commits ahead of `origin/main` and has a large uncommitted
  physical-ESP32 change set. It includes gateway/transport code, firmware,
  provisioning/flash scripts, tests, and documentation. It also includes recent
  fixes for duplicate JSON fields, reconnect revision epochs, picture fallback,
  replacement-socket disconnect races, and measured refresh cadence.
- `data/main.kcl` is unrelated user work. Never modify, stage, move, delete, or
  deploy it.
- Ignored `.local/`, model files, databases, firmware build products, raw logs,
  factory images, and secrets must remain untracked.
- A separate clean worktree exists at
  a separate clean Pi-deployment worktree, branch
  `pi-tailnet-deployment`, HEAD `3e911e6`. Its six commits after `main` contain
  the actually validated Pi/Tailscale/Hailo deployment. They are not merged into
  the dirty `main` tree.
- The physical ESP32 checklist records a Waveshare
  `ESP32-S3-Touch-LCD-4`, SKU 28154, PCB Rev 4.0. A byte-verified full 16 MiB
  factory backup exists only in ignored local artifacts. The board was restored
  successfully and then reflashed with the custom application. It last sat in
  stable USB setup/offline mode because the prior laptop guest network isolated
  it from the gateway.
- The remaining ESP32 physical matrix includes all representative display
  states/resources, full lesson touch flow, WSS failure cases, Wi-Fi/reset
  recovery, and a real high-revision to low-revision server-restart test.

### Live Pi and attached hardware

- Raspberry Pi 5, arm64, Debian 13/Trixie, about 8 GB RAM and 95 GB free. At
  discovery it was 43.3 C with no throttling or failed units.
- Ordinary OpenSSH, Tailscale, `hailort.service`, and
  `reachy-learning-buddy.service` are active and enabled. Tailscale is online.
  Preserve ordinary LAN SSH and do not enable Tailscale SSH, Serve, Funnel,
  routing, exit-node features, or public ingress.
- The original 13 TOPS Hailo-8L is healthy: HailoRT 4.23.0 identifies
  architecture `HAILO8L`. The official Hailo Apps 26.03.1 Whisper `base` path
  was previously validated. `/api/stt/status` reports `hailo_whisper` ready.
  Preserve this working stack and its base-only cache.
- `reachy-learning-buddy.service` runs non-root from
  `/opt/reachy-learning-buddy`, binds only `127.0.0.1:8042`, and currently
  reports robot `mock`. `/child`, `/console`, and `/emulator/esp32` respond.
  Port 8443 is not listening.
- The deployed tree has no source-commit marker, so its exact provenance is not
  presently auditable. The app venv uses Python 3.12.12; the system Python is
  3.13.5. A pinned `uv` installation exists for the deployment account but is not on the
  noninteractive SSH PATH. Use its absolute path.
- The Reachy SDK and `reachy-mini-daemon` are not installed in the deployed app
  environment. The repository currently accepts only `mock` or `mujoco` robot
  selection and only `browser` or `fake` speaker/microphone selection. Physical
  Reachy adapters do not exist yet.
- USB enumeration strongly identifies a Reachy Mini Lite:
  - motor/controller serial: USB `1a86:55d3`, currently `/dev/ttyACM0`;
  - Reachy camera: `38fb:1002`, currently `/dev/video0` and `/dev/video1`;
  - `Pollen Robotics Reachy Mini Audio`: `38fb:1001`, currently ALSA card 2,
    with both capture and playback;
  - the camera also exposes a separate capture device, currently ALSA card 3;
  - ESP32 native USB JTAG/serial: `303a:1001`, currently `/dev/ttyACM1`.
- Device numbers are not stable. Select by USB identity or `/dev/serial/by-id`,
  and select audio by card name, never by the observed card/node numbers.
- The selected deployment account is already in `dialout`, `audio`, and `video`; the two serial nodes
  are group-accessible. Do not loosen them to world-writable permissions merely
  because an upstream example uses mode 0666.
- No daemon is listening on port 8000. Reachy's official Lite flow requires the
  local `reachy-mini-daemon`; its docs should then appear at
  `http://127.0.0.1:8000/docs`.

## Safety and privacy rules

1. Keep a clear physical exclusion zone. No child should be within reach during
   setup. Before any motor scan or motion, ask the user to confirm the official
   Reachy power supply is connected, cables look sound, the robot is on a stable
   surface, the area is clear, and they know how to cut power. Begin with a
   minimal antenna-only motion, then return to neutral. Never start with a head
   or body sweep.
2. Start speaker tests at low volume with a brief spoken phrase, not a loud tone
   or noise. Ask the user before playback. Never alter XMOS firmware or DSP/AEC
   parameters during initial bring-up.
3. Do not run a motor scan until the daemon can identify the controller and the
   user authorizes it. Do not change motor IDs, baud rates, limits, firmware, or
   calibration. Use only smooth `goto_target()` behavior; retain raw coordinates
   inside the physical robot adapter.
4. Do not erase or reflash the ESP32 during normal setup. First verify the
   existing custom firmware and factory-backup checksum. Prefer provisioning the
   current image. Flash only if evidence proves it necessary and the user approves
   the exact image and recovery plan. Never touch eFuses or secure-boot settings.
5. Never print, commit, or retain Wi-Fi credentials, device bearer tokens,
   private keys, learner data, raw child audio, transcripts, hardware serials,
   MACs, LAN/tailnet addresses, host keys, or tailnet names. Secret input must be
   hidden and never appear in process arguments. Delete temporary audio after
   transcription even on error.
6. Preserve the working Tailscale, SSH, HailoRT/Hailo Apps, learner database,
   factory backup, and existing deployment rollback data. No broad OS upgrade,
   package purge, recursive deletion, bootloader change, or reboot.
7. Before installing anything, show the user one concise grouped proposal with
   exact package/version/source, disk impact, why each item is required, and how
   to remove it. Wait for approval. Prefer project-local `uv` dependencies and
   the smallest official Debian packages. Do not replace system Python.

## Phase 0 — make the source of truth safe

1. Re-run a redacted repository/worktree/Pi inventory. Capture the exact git
   status and diffs without exposing ignored files. Run `git diff --check`.
2. Inspect every dirty ESP32 change and the six Pi deployment commits. Run the
   relevant laptop tests before integrating them. Do not discard or overwrite
   either line of work.
3. Create a dedicated integration branch from the correct local `main`. Bring in
   the clean `pi-tailnet-deployment` commits and the reviewed ESP32 work with a
   conflict-aware merge/cherry-pick/checkpoint strategy. Preserve the newer facts
   from both `TODO.md`, README, hardware docs, lockfile, and deployment assets.
   Exclude `data/main.kcl`, secrets, logs, model/database files, factory images,
   and generated firmware/build artifacts.
4. Run the full laptop suite and inspect the resulting diff. Commit a local
   traceable checkpoint, but do not push. Do not deploy until there is one exact
   clean commit to archive.
5. Add a non-secret deployment revision marker or equivalent health metadata so
   the Pi can report the exact source commit without exposing repository
   credentials. Back up the learner SQLite database before replacing code.

Report this phase to the user before changing the Pi. If the two workstreams
cannot be reconciled cleanly, stop with the exact conflicting files and choices.

## Phase 1 — read-only connected baseline

1. Verify strict-host-key LAN SSH and tailnet SSH independently; keep the main
   web service loopback-only. Do not report private addresses in committed files.
2. Recheck thermal/throttle/power status, space, failed services, listeners,
   relevant processes, USB topology, udev ownership, audio/video enumeration,
   Hailo identity, STT readiness, app health, and journal errors.
3. Resolve both serial devices using stable identities. Confirm that no serial
   monitor, ModemManager instance, or other process owns them. Do not open a port
   in a way that pulses reset until the script's DTR/RTS behavior is understood.
4. Verify the Reachy audio card's supported sample formats/rates without storing
   audio. Distinguish the `Reachy Mini Audio` microphone from the camera's audio
   capture device.
5. Ask the user to confirm the robot's wall power, status LEDs, physical cable
   state, current ESP screen, and whether the ESP custom setup/offline screen is
   visible. Record only sanitized observations.

## Phase 2 — official Reachy Lite foundation

1. Propose and, after approval, install a pinned stable `reachy-mini` SDK into
   the Python 3.12 project environment. Hardware use must not require the MuJoCo
   dependency; split/rename optional extras if necessary while preserving the
   existing MuJoCo extra and regression coverage. Install only verified missing
   ARM64 GStreamer/runtime packages.
2. Start `reachy-mini-daemon` in the foreground first with redacted debug logs.
   Verify `127.0.0.1:8000/docs`, controller connection, state, and clean shutdown.
   Diagnose before creating a service. Do not let it claim port 8042 or 8443.
3. With the user's motion approval, perform the official motor inventory, check
   expected motors/errors, then make one small slow antenna wiggle and return to
   neutral. Stop immediately on missing motors, blinking red LEDs, overload,
   temperature, voltage, collision, or unexpected motion.
4. With separate approval, test a short low-volume phrase through the named
   Reachy audio output. Then capture a few seconds from the named Reachy audio
   input, inspect duration/level/nonzero statistics without replaying or retaining
   the recording, and delete it. Confirm the camera microphone was not selected.
5. Only after foreground checks pass, create a constrained non-root daemon service
   or explicitly document why the learning-buddy service should own its lifecycle.
   Define startup ordering, restart bounds, device dependencies, clean neutral
   shutdown, and contention behavior.

## Phase 3 — physical Reachy application adapters

Implement the smallest maintainable physical integration behind existing ports:

1. Add a clearly named physical Reachy robot adapter; do not reuse `mujoco` as a
   misleading production selector. Share the official SDK connection/resources
   safely and keep lesson code limited to `RobotBehavior` names. Preserve mock
   and MuJoCo behavior.
2. Add an offline physical Reachy speech-output adapter that renders the existing
   `spoken_text` and plays PCM through Reachy's speaker. The official SDK moves
   PCM but is not itself a TTS engine. Before adding a TTS runtime/model, present
   its exact source, version, ARM64 support, voice/license, download size, runtime
   cost, and privacy properties for approval. Do not silently use a cloud TTS
   service. Keep the child-friendly profile and make the actual voice/rate a
   documented, testable configuration.
3. Make the physical speaker—not the browser or ESP32—the presentation lifecycle
   owner in physical mode. A worker/queue must emit revision-checked start,
   completion, pause/resume, interruption, error, and timeout transitions.
   Browser and ESP32 become synchronized visual surfaces and must not also speak
   or release learner input. There must be no doubled speech.
4. Add a physical Reachy microphone adapter and server-driven push-to-talk flow.
   Use the named local Reachy audio device/SDK, bound capture duration and bytes,
   normalize to Hailo's expected 16 kHz mono WAV, transcribe locally, delete the
   temporary file, and place the transcript into the existing confirmation field.
   Do not automatically score it. Preserve browser push-to-talk and typed input as
   fallbacks.
5. Enforce one audio-turn lock across speaker and microphone. New speech cancels
   recording; recording cannot start while speech is queued/speaking/paused; stop,
   errors, disconnects, and service restarts release devices and return to a safe
   state. Retain XMOS AEC defaults, but do not rely on AEC instead of gating.
6. Add deterministic fake-backed tests for adapter selection, exact event text,
   ownership, queueing, pause/resume/interrupt, device contention, cancellation,
   timeout, cleanup, transcript confirmation, typed fallback, and shutdown. Do not
   make CI require real USB hardware, TTS models, a daemon, or Hailo.

“Vocal first” means each learner-facing event is authored once, Reachy's speaker
owns and starts its audio turn before learner controls become available, and the
same revision/text is mirrored visually. Never let the display advance or the
microphone open before speech reaches a terminal lifecycle state.

## Phase 4 — move the physical ESP32 gateway to the Pi

1. Deploy the exact clean integration commit to the existing non-root layout.
   Keep learner state and model caches outside the checkout. Repair documentation
   or paths where the current deployment differs, but preserve restrictive secret
   permissions and use absolute `uv` paths.
2. Review `scripts/setup_device_gateway.py` and `scripts/provision_esp32.py` for
   Pi use. Remove laptop-specific wording/assumptions and support a configurable,
   external secret directory if needed. Never place CA private keys, server keys,
   bearer tokens, or Wi-Fi credentials in `/opt`, Git, the systemd unit, command
   arguments, or logs.
3. Generate a fresh local CA/gateway certificate and device credential for the
   Pi's current trusted-home-LAN address. The certificate SAN must match exactly.
   Store secrets outside the checkout with mode 0700/0600 and configure systemd
   through its protected environment file. Retain a safe credential rotation and
   revocation path.
4. Enable the physical gateway on the Pi's explicit trusted-LAN address and port
   8443 while keeping the learner app at `127.0.0.1:8042`. The gateway may expose
   only minimal `/health` and authenticated `/ws/device`; child, console, API,
   docs, export, static, diagnostics, root, and query-token requests must fail.
   Do not bind either listener to a wildcard. If a firewall change is actually
   required, propose a LAN-interface/source-scoped rule and obtain approval.
5. Re-provision the existing ESP application over the stable Espressif USB
   identity using hidden SSID/password input and the new CA/host/token. Do not
   flash unless the installed firmware cannot be verified or provisioning fails
   for an identified firmware reason.
6. Validate authenticated WSS, full-state synchronization, frame ACKs, touch
   allowlisting/idempotency, Wi-Fi loss/recovery, wrong token, wrong CA/SAN,
   gateway restart, Pi app restart, device reset, and a real high-to-low revision
   epoch. Ensure reconnect never replays a touch action. Complete only physically
   observed rows in `docs/esp32-physical-acceptance.md`.

## Phase 5 — full auditory-first session

Run a short user-observed math → phonics → ASL → review session with:

- physical Reachy named motion;
- physical Reachy speaker as the only audio owner;
- matching child-browser and ESP32 visual text/revision;
- ESP32 repeat, hint, skip, continue, manual ASL confirmation, and stop controls;
- physical Reachy microphone push-to-talk → Hailo-8L Whisper `base` → visible
  transcript confirmation → explicit Answer → deterministic score;
- a typed-answer fallback turn; and
- no microphone availability while Reachy is speaking.

Do not use or retain real child data for bring-up. Use an adult test phrase, then
delete all temporary audio and do not put the transcript in the handoff. Confirm
that ESP32 input cannot enter/score math or phonics and ASL remains manual,
self-reported practice with no camera grading.

Then exercise bounded recovery: stop/restart the learning app, stop/restart the
Reachy daemon, briefly disconnect/reconnect the ESP Wi-Fi or gateway, and unplug
and reconnect only one USB device at a time with user participation. Verify safe
neutral motion, audio-device release, full display resync, no action replay, Hailo
readiness, and service recovery. Reboot only if a remaining boot acceptance check
requires it and the user approves immediately beforehand.

## Troubleshooting order

- Reachy serial missing/permission denied: verify cable, USB identity, group,
  stable path, and port owner before considering udev changes.
- Daemon sees controller but not motors: verify official power/cables/LEDs, then
  run the official scan with approval; do not change motor configuration.
- No/low audio: select `Pollen Robotics Reachy Mini Audio` by name, inspect ALSA
  mixer and supported formats, and follow official PCM/PCM1 guidance. Do not use
  the camera capture card or alter XMOS firmware/AEC.
- Audio busy: identify the owning PID and ensure one media owner; do not kill
  unrelated services or bypass the presentation lock.
- ESP serial/provision failure: verify the Espressif stable path, exclusive owner,
  firmware setup mode, DTR/RTS behavior, and bounded protocol response.
- ESP WSS failure: check Pi/ESP time, client isolation, gateway bind/listener,
  certificate SAN/CA, token digest/client ID, and firewall in that order. Never
  disable TLS or authentication as a workaround.
- Display reconnect/stale frame: test full-state epoch recovery and replacement
  socket ownership; never weaken monotonic in-epoch revision checks.
- Hailo failure: preserve HailoRT 4.23, verify the pinned Hailo Apps environment
  and base-only resources, serialize access if needed, and fall back to typed
  input rather than cloud STT.
- Service failure: inspect redacted journald, exact environment-file access,
  absolute paths, working directory, device groups, dependency ordering, and the
  deployed commit marker before restarting repeatedly.

## Verification and handoff

Run, as applicable:

- full laptop and Pi Python tests;
- Python compilation and JavaScript syntax checks;
- shell/static checks for deployment scripts;
- ESP host tests, component tests, clean firmware build/size checks, and physical
  matrix checks;
- MockRobot and MuJoCo regressions;
- daemon/app start-stop-restart and USB reconnect checks;
- loopback/LAN listener and route-isolation checks;
- Hailo status plus one real local-microphone transcript-confirmation flow; and
- secret/diff scans proving no identifiers, audio, transcript, database, model,
  factory image, firmware build output, or credential entered Git.

Update documentation and `TODO.md` only for evidence actually observed. Commit
the final repository work locally but do not push. Return:

- exact integration and deployed commit hashes;
- files changed and the merge/reconciliation strategy;
- approved packages/models with versions, source, size, and license;
- redacted Pi/Reachy/ESP baseline and before/after service/listener state;
- robot daemon, motor inventory, minimal-motion, speaker, microphone, Hailo, WSS,
  screen/touch, full-session, and recovery evidence;
- automated test results and every user-confirmed physical observation;
- remaining risks/limitations and precise rollback steps; and
- confirmation that temporary audio and provisioning material were handled as
  specified.

At each user-action gate, ask for only the smallest needed action and keep making
safe progress elsewhere when possible. If a hardware result is ambiguous, stop
that hardware path and diagnose; do not mark it complete or compensate by
weakening security/safety boundaries.
