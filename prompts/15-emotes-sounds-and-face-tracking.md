# Presence: emotes, native sounds, dances, then face tracking

Work in the repository root on a new branch
`presence/emotes-and-tracking` created from `main` (head `06d9dcc`; the Pi
runs the same tree as `77b043c`). Another agent is working in parallel on
`content/bigger-banks` (prompt 13): it owns `src/reachy_learning/curriculum/`,
`src/reachy_learning/speech/interpret.py`, the voice cache, the ESP32 picture
assets, and `firmware/esp32/main/rlb_ui.c`. Do not edit those; your files are
`src/reachy_learning/robot/`, `src/reachy_learning/audio/` (playback side),
`src/reachy_learning/presentation.py` (additive hooks only), the web app's
robot and diagnostics wiring, `deploy/pi/`, and the robot sections of the
docs. If both branches need `web/app.py`, keep your edit small and isolated.

The owner is at the robot for the audible and visual checks but may step
away: ask once per gate with `AskUserQuestion` and carry on with everything
that does not need them.

## Hard boundaries (no exceptions)

- Pi access as in prompt 13 (read state, `deploy/pi/deploy_snapshot.sh`,
  `sudo -n` appends to the environment file, service restarts). The Reachy
  daemon user unit (`deploy/pi/reachy-mini-daemon.service`, running with
  `--no-media --no-preload-datasets --dataset-update-interval 0`) may be
  changed only with the owner's explicit yes and only after task 3's
  measurement says it is necessary; never reboot the Pi, never re-provision
  the ESP32, never reboot the audio board without the owner's yes.
- Motion safety: lesson code still requests named behaviors only. Recorded
  moves and tracking are adapter concerns. Every move that can play must be
  on a reviewed allowlist with its measured maximum head lift, roll, pitch,
  yaw, and antenna swing recorded in the docs; the daemon enforces hardware
  limits, but the allowlist is yours. Head tracking must stop within one
  control period when a lesson action asks for a named behavior, when a
  scored answer is being graded, and when the session ends; the head returns
  to neutral on shutdown as today.
- One audio turn: any move sound plays through the existing
  `AudioPlaybackPort` under the speaker side of `AudioTurnLock`, never
  overlapping speech or a microphone turn. The daemon's own media stack
  (camera, audio, WebRTC) stays off unless task 3 proves it is needed and the
  owner agrees, because the learning-buddy service owns Reachy's speaker and
  microphone through PipeWire and the audio board already halts every few
  hours.
- No runtime downloads on the Pi. The emotion and dance datasets and any
  face-detection model are fetched once on the laptop at a pinned revision,
  verified by hash, shipped to the Pi's private data directory, and recorded
  with source, licence, and hashes in a provenance file. The camera is used
  only for tracking; no ASL grading, no recording, no frames stored, no
  frames leaving the Pi, no faces in logs or diagnostics beyond a count and
  a bounded bearing.
- Secrets and privacy exactly as prompt 13. `uv run pytest` must stay green
  after every task (324 at the start); revert what cannot be made green and
  record it. Commit locally; push and open a pull request against `main` at
  the end; do not merge.

## Read first

`AGENTS.md`, `README.md` (Physical Reachy Mini Lite, motion profile, sound
cues, one audio turn, audio board), `TODO.md` section 11, `deploy/pi/README.md`,
`src/reachy_learning/robot/{base,behaviors,motions,reachy,mujoco,mock}.py`,
`src/reachy_learning/presentation.py`, `src/reachy_learning/audio/{ports,cues,gstreamer,board}.py`,
`src/reachy_learning/speech/reachy.py` (speaker side), `src/reachy_learning/web/app.py`,
`tests/{test_physical_reachy,test_sound_cues,test_audio_board,test_voice_presentation}.py`,
and in the installed SDK (`.venv/lib/python3.12/site-packages/reachy_mini/`):
`reachy_mini.py` (`play_move`, `async_play_move`, `cancel_move`,
`start_head_tracking`, `stop_head_tracking`, `get_tracked_face`,
`look_at_image`, `look_at_world`, `enable_wobbling`, `set_automatic_body_yaw`),
`motion/{move,recorded_move,head_wobbler,speech_tapper}.py`,
`vision/{face_detector,face_tracking,look_at}.py`,
`daemon/backend/abstract.py` (head tracking), and
`daemon/app/routers/move.py`.

## Verified starting state (re-verify)

- The app talks to the local daemon through `ReachyMiniRobot`
  (`robot/reachy.py`): named behaviors map to one bounded motion table
  (12 mm lift, 9 degrees of tilt, 0.5 rad of antenna swing), an `expressive`
  profile exists, motions run on a worker thread with reconnect backoff, and
  shutdown returns to neutral. The daemon runs `--no-media`, so its own
  camera, audio, and WebRTC are off; the app owns the speaker and microphone
  by PipeWire description ("Reachy Mini Audio").
- Sound cues (`audio/cues.py`) are prepended to the spoken clip for named
  behaviors; `REACHY_BUDDY_SOUND_CUES=on` on the Pi.
- SDK 1.10.0 facts: `RecordedMoves(dataset_name)` loads a Hugging Face
  dataset by `snapshot_download` (defaults
  `pollen-robotics/reachy-mini-emotions-library` and
  `pollen-robotics/reachy-mini-dances-library`); each recorded move may carry
  a sound file (`SOUND_EXTENSIONS`); `play_move(move, sound=True)` plays the
  sound through the daemon's media manager, which is a no-op in `no_media`
  mode, so sounds must be played by the app. `start_head_tracking(weight)`
  is daemon-side and needs the daemon's camera ("Cannot enable head tracking:
  no camera available" otherwise); the daemon's media switch is all-or-nothing
  (`--no-media` disables camera, audio, and WebRTC together).
  `vision/face_detector.py` runs YuNet on ONNX Runtime with the model
  `pollen-robotics/face_detection_yunet_2026may` at a pinned revision
  (downloaded from Hugging Face on first use); `vision/face_tracking.py`
  reads the daemon's camera pipe. `look_at_image(u, v, duration)` and
  `look_at_world(x, y, z, duration)` move the head through the same
  `goto` path the app already uses.
- The Pi has the Reachy Mini Camera on USB (card `3-1.4`; discover the
  `/dev/video*` node by identity, never by number), system OpenCV 4.10 but no
  `cv2` or `mediapipe` in the app venv, ONNX Runtime in the app venv, and
  Hailo models under `/usr/share/hailo-models/` including
  `scrfd_2.5g_h8l.hef` (a face detector for the Hailo-8L). Hailo Whisper
  lives in a separate environment and must keep working.
- The audio board (XMOS) halts every few hours; the app's watchdog reboots it
  while audio is idle. Any change that makes the daemon open audio too must
  be measured against that.

## Task 1: emotes, native sounds, and dances behind named behaviors

1. Fetch the two datasets once on the laptop at a pinned revision, pick a
   reviewed allowlist (for example: happy, curious, proud, surprised, sleepy,
   a short dance for celebrations, a wiggle for breaks), measure each move's
   maximum pose and antenna excursion offline (from the recorded frames, no
   robot needed), and record the allowlist with measurements, dataset
   revision, licence, and hashes in `docs/robot-moves.md` and a provenance
   JSON. Ship the allowlisted moves and sounds to the Pi's private data
   directory (`~/.local/share/reachy-learning-buddy/moves/`) with the same
   rsync pattern as the voice cache. Nothing is downloaded on the Pi.
2. `robot/moves.py`: a `MovePort` with a bounded catalog keyed by named
   behavior plus lesson moments (`question`, `correct`, `incorrect`, `hint`,
   `break`, `celebrate`, `summary`, `idle`), a file-backed implementation that
   plays a recorded move through the SDK's `play_move` with `sound=False`,
   and a fake for tests. Selection is deterministic per session seed with
   variety (no move twice in a row). A move never plays while the robot is
   asked for a named behavior mid-way: the adapter cancels the move
   (`cancel_move`) and the arbiter in task 3 decides who owns the head.
3. Sounds: play the move's sound through the app's `AudioPlaybackPort`
   under the speaker lock, either before the spoken line (like cues) or
   after completion; pick one and document it. Bound clip length (at most
   3 s) and volume; never overlap speech or a microphone turn.
4. Settings: `REACHY_BUDDY_MOVES=off|on` (default off; enable on the Pi),
   `REACHY_BUDDY_MOVES_ROOT`, and a per-moment on/off list so the owner can
   quiet a moment. Console: a "Moves" preview panel that plays any
   allowlisted move on the robot (loopback and allowlisted tailnet only) and
   shows the last moves played. Diagnostics: current move, catalog size,
   failures.
5. Tests with the fake robot and fake playback: catalog bounds, allowlist
   enforcement, cancel on a new behavior, sound under the lock, disabled by
   default, no move during a microphone turn or while speech is queued.

## Task 2: idle life

Between questions and while waiting for an answer, small bounded idle
motions (a slow look-around, an antenna flick, a breath) from the same
catalog, paced by a timer, never while a microphone turn is open or speech is
playing, and stopped the moment a lesson action arrives. Keep them within the
default motion bounds; the expressive profile may use the larger ones.

## Task 3: face tracking with a motion arbiter

1. Add `robot/arbiter.py`: one owner of the head at a time among named
   behaviors, recorded moves, idle life, and tracking, with priorities
   (behavior wins, then move, then tracking, then idle) and a blend weight for
   tracking so a behavior still shows through. Every port goes through it.
2. Measure first, decide second. On the Pi, compare two tracking paths for
   at least ten minutes each with the owner in front of the robot:
   - App-side: read the camera by identity with GStreamer, detect faces with
     the pinned YuNet ONNX model in the app venv (shipped, not downloaded) or
     the existing Hailo `scrfd_2.5g_h8l.hef` through HailoRT if it can be
     called without touching the Whisper environment, and steer with
     `look_at_image` at a bounded rate (at most 5 updates per second, small
     steps, dead zone, no motion when no face for 2 s). The daemon stays
     `--no-media`.
   - Daemon-side: `start_head_tracking(weight)` with the daemon's media on,
     which also gives the daemon the audio devices. Measure whether the app's
     speaker and streamed microphone still work, whether the audio board
     halts more, and CPU on the Pi.
   Record the measurements (CPU, detection rate, latency, motion range,
   audio outcomes) in `docs/robot-moves.md`. Choose the path that keeps the
   app's audio ownership unless the owner accepts the trade; ask them with
   the numbers.
3. Behaviour: tracking runs while a session is live and stops during
   grading, during recorded moves, during ASL cards (no camera use for signs;
   tracking may continue, grading never), and at session end. It never turns
   the body faster than the bounded motion table allows, keeps the head
   within the default limits unless the expressive profile is set, and is
   `REACHY_BUDDY_FACE_TRACKING=off|on` (default off; enable on the Pi after
   the owner's check). Diagnostics report only `tracking: on/off`, a face
   count, and a bounded bearing; no images, no identities.
4. Tests with a fake camera and detector: arbiter priorities, stop
   conditions, rate bound, dead zone, no-face timeout, disabled by default.

## Verification before you stop

- `uv run pytest -q`, `uv run python -m compileall -q src scripts tests`,
  `node --check` on every changed JS file, `shellcheck deploy/pi/*.sh`,
  `git diff --check`, and a green CI run if prompt 13's fix has merged.
- Scan `git diff main..HEAD` for IP addresses, MAC-like strings, tokens,
  certificates, tailnet names, and learner data.
- On the Pi: `/health` reports the new commit, the ESP32 is `connected`, the
  speaker is not degraded, `audio_turn.owner` is null, the gateway provider
  is `muse`, the DSP responds, moves and tracking are on. Owner checks: a full
  math session by voice with moves and tracking on, one break with a dance,
  a summary with a celebration, and the head returning to neutral on stop.
- Push the branch and open a pull request against `main`; do not merge.

## Handoff

Write `HANDOFF-presence.md` in the scratchpad (not the repository) and
summarize in the final message: commits with hashes, the move allowlist with
measurements and the dataset revision, how sounds are played and bounded, the
tracking path chosen and the measurements behind it, what was deployed and
verified, anything skipped and why, and the exact checks that still need the
owner.
