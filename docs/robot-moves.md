# Reachy presence: recorded moves, idle life, and face tracking

Branch `presence/emotes-and-tracking` (2026-09-05). Lesson code still asks for
named behaviors only; everything here is an adapter concern behind
`src/reachy_learning/robot/`. All of it is off by default and enabled per
setting on the Pi.

## Sources, revisions, licences

| Source | Revision | Licence | Use |
| --- | --- | --- | --- |
| `pollen-robotics/reachy-mini-emotions-library` (Hugging Face dataset) | `873ae49f0b89114b7e535eff0c1f7560d21d9357` | Apache-2.0 | 23 emotes with native Ogg/Opus sounds |
| `pollen-robotics/reachy-mini-dances-library` (Hugging Face dataset) | `3564295e72d41c1271f46bf5540a3fcad9d5f669` | Apache-2.0 | 9 motion-only dances |
| `pollen-robotics/face_detection_yunet_2026may` (`face_detection_yunet_2026may.onnx`, 229,738 bytes) | `2b8e922362946a0db67e861bae0f77826980effd` | MIT | app-side face detection (the same model and revision the SDK 1.10.0 daemon pins) |

Model SHA-256: `ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0`.
Per-move trajectory, source-sound, and decoded-sound hashes are in
[`robot-moves-provenance.json`](robot-moves-provenance.json), written by
`scripts/build_move_catalog.py`, which fetches both datasets and the model at
the pinned revisions on the laptop. The Pi receives the finished files with
`deploy/pi/sync_presence_assets.sh` (rsync into
`~/.local/share/reachy-learning-buddy/{moves,models}`, mode 0600) and never
downloads anything. The `MoveCatalog` loader verifies every trajectory hash,
re-measures every trajectory, and refuses an entry whose recorded numbers
disagree or exceed the bounds below, so the allowlist is enforced at runtime
and not only in this document.

## Allowlist and measurements

Measured offline from the recorded frames (50 Hz) by `measure_trajectory`:
absolute maxima of head lift (|z|), roll, pitch, yaw (extrinsic xyz Euler,
matching SciPy's `as_euler("xyz")` within 0.01°), body yaw, and antenna joint
angle. Antenna values are absolute joint positions (neutral is ±0.17 rad).
Sounds are the moves' own recordings, decoded on the laptop to 22.05 kHz mono
PCM, trimmed to at most 4.0 s with a 150 ms fade-out, and peak-limited to
30,000 (about −0.8 dBFS); the loader also rejects longer or louder clips.

Hard bounds (`robot/moves.py`): lift ≤ 25 mm, roll ≤ 30°, pitch ≤ 30°,
yaw ≤ 45°, body yaw ≤ 30°, antennas ≤ 3.2 rad, duration 0.2–8 s, sound ≤ 4 s.
They admit the reviewed set below and exclude the sleep/wake recordings
(head 45 mm down), the long (> 8 s) emotes, and the wide body turns
(`helpful1`, `loving1`, `confused1`, `electric1`, `no_excited1`, `reprimand3`,
`dying1`, `impatient2`, `sad2`, `jackson_square`, `side_peekaboo`).

| Move | Set | Length s | Lift mm | Roll ° | Pitch ° | Yaw ° | Body yaw ° | Antennas rad | Sound s | Moments |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `chicken_peck` | dances | 1.84 | 0.0 | 0.0 | 5.7 | 0.0 | 0.0 | 0.52 | — | prompt |
| `dizzy_spin` | dances | 1.84 | 0.0 | 15.0 | 15.0 | 0.0 | 0.0 | 0.79 | — | celebrate |
| `groovy_sway_and_roll` | dances | 1.84 | 0.0 | 15.0 | 0.0 | 0.0 | 0.0 | 0.78 | — | break |
| `head_tilt_roll` | dances | 1.84 | 0.0 | 15.0 | 0.0 | 0.0 | 0.0 | 0.78 | — | break |
| `interwoven_spirals` | dances | 3.96 | 0.0 | 15.0 | 20.0 | 25.0 | 0.0 | 0.79 | — | celebrate |
| `side_to_side_sway` | dances | 1.86 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.79 | — | break |
| `simple_nod` | dances | 1.82 | 0.0 | 0.0 | 20.0 | 0.0 | 0.0 | 0.79 | — | prompt |
| `uh_huh_tilt` | dances | 1.82 | 0.0 | 15.0 | 15.0 | 0.0 | 0.0 | 0.79 | — | prompt |
| `yeah_nod` | dances | 1.86 | 0.0 | 0.0 | 15.0 | 0.0 | 0.0 | 0.35 | — | summary, prompt |
| `amazed1` | emotions | 3.42 | 7.6 | 26.8 | 7.1 | 8.2 | 0.0 | 1.59 | 3.478 | correct |
| `attentive1` | emotions | 4.28 | 8.6 | 3.4 | 21.4 | 3.5 | 1.1 | 0.97 | 4.0 | question, prompt |
| `calming1` | emotions | 6.06 | 11.6 | 2.6 | 13.7 | 4.2 | 0.0 | 2.72 | 4.0 | — |
| `cheerful1` | emotions | 2.80 | 20.0 | 26.8 | 7.2 | 19.3 | 26.3 | 0.53 | 3.788 | correct, celebrate |
| `dance1` | emotions | 3.24 | 16.3 | 6.9 | 5.5 | 6.0 | 0.8 | 0.83 | 4.0 | correct, break, celebrate |
| `displeased2` | emotions | 2.94 | 5.9 | 7.5 | 13.1 | 18.5 | 9.3 | 0.68 | 2.646 | incorrect |
| `downcast1` | emotions | 5.88 | 15.7 | 5.5 | 22.5 | 12.3 | 9.3 | 2.76 | 4.0 | incorrect |
| `enthusiastic1` | emotions | 2.72 | 20.0 | 8.2 | 10.8 | 5.7 | 9.3 | 0.75 | 4.0 | correct, celebrate |
| `grateful1` | emotions | 2.50 | 9.7 | 5.3 | 5.7 | 5.0 | 23.1 | 0.0 | 2.906 | summary |
| `inquiring1` | emotions | 2.14 | 11.4 | 5.7 | 22.5 | 6.4 | 6.9 | 0.99 | 3.268 | question |
| `inquiring2` | emotions | 2.58 | 12.6 | 5.1 | 16.4 | 5.1 | 6.9 | 0.24 | 4.0 | question, hint, prompt |
| `laughing1` | emotions | 4.64 | 13.6 | 15.1 | 22.5 | 17.3 | 8.5 | 0.36 | 4.0 | correct |
| `laughing2` | emotions | 2.92 | 12.2 | 10.3 | 13.0 | 11.8 | 8.5 | 0.22 | 2.971 | — |
| `no_sad1` | emotions | 7.04 | 18.2 | 9.8 | 22.5 | 11.0 | 28.1 | 2.47 | 4.0 | incorrect |
| `oops1` | emotions | 2.46 | 20.2 | 5.1 | 5.8 | 14.6 | 18.0 | 0.83 | 3.229 | incorrect |
| `oops2` | emotions | 2.70 | 20.0 | 5.3 | 4.4 | 14.9 | 18.0 | 0.7 | 4.0 | incorrect |
| `proud1` | emotions | 3.76 | 2.3 | 8.6 | 5.6 | 18.7 | 18.0 | 0.75 | 4.0 | summary |
| `proud2` | emotions | 3.18 | 8.7 | 13.0 | 22.5 | 20.9 | 18.0 | 0.8 | 3.509 | correct, celebrate |
| `resigned1` | emotions | 4.74 | 7.3 | 6.1 | 16.6 | 11.4 | 3.2 | 2.1 | 4.0 | incorrect |
| `serenity1` | emotions | 4.58 | 3.9 | 0.2 | 0.2 | 0.1 | 1.2 | 1.65 | 4.0 | break |
| `success1` | emotions | 2.26 | 19.9 | 3.6 | 10.3 | 4.7 | 8.4 | 1.5 | 2.846 | correct |
| `success2` | emotions | 2.42 | 18.0 | 20.4 | 8.3 | 10.2 | 8.4 | 0.33 | 2.928 | correct |
| `surprised1` | emotions | 2.48 | 16.4 | 1.8 | 4.6 | 15.2 | 8.4 | 2.08 | 3.098 | celebrate |
| `thoughtful2` | emotions | 5.46 | 9.3 | 8.8 | 22.5 | 3.1 | 0.0 | 0.21 | 4.0 | hint |
| `understanding1` | emotions | 3.94 | 20.0 | 11.1 | 14.9 | 5.1 | 1.0 | 0.73 | 4.0 | hint |
| `understanding2` | emotions | 2.62 | 17.3 | 8.7 | 21.1 | 3.4 | 0.0 | 0.22 | 2.91 | — |
| `welcoming1` | emotions | 3.46 | 11.1 | 18.4 | 6.1 | 3.2 | 0.0 | 1.18 | 4.0 | summary |
| `yes1` | emotions | 3.40 | 20.0 | 5.3 | 22.5 | 8.2 | 0.0 | 0.51 | 3.946 | correct |
| `yes_sad1` | emotions | 5.08 | 20.0 | 6.1 | 22.5 | 16.2 | 0.0 | 2.19 | 4.0 | incorrect |

The `prompt` moment (voice-turn lines: `voice_nudge`, `voice_echo`,
`voice_confirm`) uses `attentive1`, `inquiring2`, `yeah_nod`, `simple_nod`,
`uh_huh_tilt`, and `chicken_peck`, motion only: no sound is ever prepended to
a confirmation line, so the voice loop is not slowed down.

## How moves are chosen and played

- **Moments.** Presentation event kinds map to lesson moments in
  `robot/presence.py`: `question`/`review_question`/`asl_reference_card` →
  `question`; a question spoken with `SUCCESS` (feedback plus the next item in
  one line) → `correct`, with `ENCOURAGE` → `incorrect`, with `CELEBRATE` →
  `celebrate`; `hint` → `hint`; `break` → `break`; `segment_transition` and
  `review_introduction` → `celebrate`; `session_summary` and
  `mixed_session_summary` → `summary`. Voice prompts (`voice_nudge`,
  `voice_echo`, `voice_confirm`) keep the plain behavior.
- **Selection.** `MoveSelector` draws from the moment's list with
  `random.Random` seeded from the base seed and the session id, so a session
  replays the same sequence, and never the same move twice in a row.
  `REACHY_BUDDY_MOVES_MOMENTS` lists the moments allowed to play (default: all
  but `idle`), so the owner can quiet a moment.
- **Sound policy (chosen: before the spoken line).** A move's sound replaces
  the procedural cue for that event: it is prepended to the spoken clip inside
  the same playback, so it plays under the speaker side of `AudioTurnLock`,
  never overlaps speech, never overlaps a microphone turn (the speaker cannot
  take the turn while a capture owns it), and needs no second device turn.
  The motion starts as the event activates, so sound and motion line up as
  recorded and the spoken line follows the sound. Clip length ≤ 3 s, peak ≤
  30,000 (bound raised from 3 s to 4 s on 2026-09-06 so celebrations and disappointment are heard in full). The SDK's own sound path (`play_move(sound=True)`) is never used;
  moves play with `sound=False` and `initial_goto_duration=0.3`.
- **Cancel rule.** A move stands in for exactly the behavior it was armed
  for. Any other `perform()` (for example `THINKING` at grading) releases the
  previous behavior hold, claims the head for the behavior, and the adapter
  calls the SDK's `cancel_move()`; the move stops at its next 10 ms playback
  iteration and the head settles on the new behavior's pose. A newer moment
  arriving while a move is still playing cancels it the same way; only the
  newest move is kept.
- **Console.** The parent console's **Moves** panel lists the allowlist with
  measurements and plays any move on the robot (`POST
  /api/parent/moves/play?name=`, loopback and allowlisted tailnet callers
  only, refused while a lesson is live or audio is busy) and shows the last
  moves played. Diagnostics (`presence` in `/api/device/diagnostics`): the
  head owner, current move, catalog size, played/failure counts, recent
  moves, idle life, and tracking.

## Idle life

Between lesson events (`REACHY_BUDDY_IDLE_LIFE=on`), `IdleLife` plays one of
five procedural motions from `motions.py` (`breath` +3 mm, `look_left`/
`look_right` ±8° yaw, `antenna_flick` 0.2 rad, `tilt` 5° roll) every 5–11 s
(seeded), only while a session is live, nothing is speaking, no microphone
turn is open, no grading is in progress, and nobody owns the head. Every step
is ≤ 0.6 s and every target is inside the default behavior limits (12 mm,
9°, 0.5 rad; yaw ≤ 10°), so a lesson action interrupts an idle motion within
one step. Idle life is the lowest arbiter priority.

## Livelier motion (2026-09-06)

After the first owner session the robot looked too still, so:

- A plain behavior (nod, tilt, lift) now composes on the tracking turn: the
  adapter keeps the yaw/pitch offset face tracking reached and applies the
  behavior on top, so Reachy nods while still facing the child instead of
  snapping back to centre on every spoken line. Only a recorded move (which
  turns the head freely) or a lost face clears the turn.
- The behavior hold shrank from 1.0 s to 0.4 s after the goto, the tracking
  step grew from 4° to 6° per update (still at most 5 updates/s) and the dead
  zone from 3° to 2.5°.
- Voice-turn lines get motion-only moves (`prompt` moment above).
- Right answers draw from the biggest happy emotes (`cheerful1`, `enthusiastic1`,
  `success1`/`2`, `dance1`, `laughing1`, `amazed1`, `yes1`, `proud2`) and wrong
  answers from clearly disappointed but gentle ones (`downcast1`, `no_sad1`,
  `oops1`/`2`, `resigned1`, `yes_sad1`, `displeased2`), each with its own sound
  (owner request, 2026-09-06).
- Idle life may borrow the head from tracking while the face has been centred
  and still for 3 s (`borrowed_from_tracking` in the diagnostics): a breath, a
  glance, an antenna flick composed on the tracking turn. The other idle rules
  are unchanged (session live, nothing speaking, no microphone turn open).

## Reachy daemon watchdog (2026-09-06)

The official daemon keeps its unit `active` after a motor communication error
("No response from the robot for the last second") and never reconnects; on
2026-09-05 that state lasted from 13:01 until the next morning, so every move,
aim, and behavior failed with "daemon unavailable" while the lessons went on.
`robot/daemon.py` probes `/api/daemon/status` on loopback (at most every
30 s; `presence.daemon` in the diagnostics reports `running`, `error`,
`unreachable`, or `unknown` plus the daemon's own error text) and, with
`REACHY_BUDDY_DAEMON_WATCHDOG=on`, restarts the user unit with
`systemctl --user restart reachy-mini-daemon.service` when the daemon reports
`error`: at most once per 5 minutes, never while a recorded move is playing,
every check and outcome visible in the diagnostics. The unit file itself is
untouched; the restart performs the daemon's usual wake-up motion.

## Head arbiter

`robot/arbiter.py`: one owner at a time among `behavior` > `move` >
`tracking` > `idle`. A stronger claim preempts a weaker owner (which is told
to cancel); a weaker claim is refused. A behavior holds the head for its
goto duration plus 0.4 s so tracking does not immediately undo a nod; a move
holds for its duration plus 1.5 s; holds expire by themselves. Tracking
applies a blend weight (`REACHY_BUDDY_FACE_TRACKING_WEIGHT`, default 1.0) to
its yaw/pitch offset and always composes it on top of the current behavior's
pose (lift, roll, pitch, antennas), so a behavior shows through even while
tracking is on.

## Face tracking

**Path chosen: app-side.** The daemon stays `--no-media`, the app keeps the
speaker and the microphone, and the camera is used only for tracking (no
frames stored, no frames leaving the Pi, no ASL grading; diagnostics carry
only on/off, a face count, and a bounded bearing).

Pipeline (`robot/camera.py`, `robot/tracking.py`): the camera node is found
by USB identity (`/dev/v4l/by-id/*Reachy_Mini_Camera*-video-index0`), read
with GStreamer `v4l2src` in the camera's raw YUYV 1920x1080 mode at 5 fps,
scaled to 320x180 BGR, detected by the pinned YuNet ONNX model on ONNX
Runtime (one CPU thread, the SDK's own decoder), and steered by
`FaceTrackingController`: bearing from the Lite camera intrinsics scaled to
the frame (fx 186, fy 155, cx 159, cy 92), largest face wins, dead zone 2.5°,
at most one update per 200 ms (`REACHY_BUDDY_FACE_TRACKING_RATE_HZ` ≤ 5),
steps of at most 6° per update, yaw clamped to ±20° and pitch to ±9° in the
default profile (±30°/±12° in `expressive`; `TRACKING_LIMITS` in
`motions.py`), body yaw untouched, and no motion at all after 2 s without a
face. Each step is a 0.2 s `goto_target` on the adapter's worker thread
composed on the current behavior's pose. Tracking runs only while a session
is live and not while a scored answer is graded; behaviors and moves pause it
through the arbiter, ASL cards keep it on (never grading), session end and
shutdown release it and the head returns to neutral as before.

### Measurements (Pi 5, 2026-09-05, service idle, daemon running)

Detection-only runs of `scripts/measure_face_tracking.py` (no owner in front
of the robot, so the detection rate here is the empty-room baseline):

| Camera mode | Frames/s delivered | Process CPU (of one core) | Detector mean | Tick p95 | Outcome |
| --- | ---: | ---: | ---: | ---: | --- |
| MJPEG 1920x1080@60 → drop to 5 fps → `jpegdec` | 18 frames then stall | 9.2 % | 7.3 ms | 8.4 ms | `v4l2src` "Could not read from resource" after ~5 s; rejected |
| **YUYV 1920x1080@5 (chosen)** | **4.47** | **6.1 %** | **10.6 ms** | **11.0 ms** | 90 s without an error, exactly the tracking rate |

Audio outcome: the app-side path leaves the daemon media-free, so the speaker
and the streamed microphone are unchanged and the audio board sees no new
client. The daemon-side path (`start_head_tracking`) requires the daemon's
media stack, which is all-or-nothing in SDK 1.10.0 and would hand the daemon
the audio devices the app owns; with the app-side path at 6 % of one core and
about 11 ms of latency per frame, the measurement does not make that change
necessary, so the daemon user unit was left untouched and the daemon-side
ten-minute comparison was not run (it would have needed the owner's yes to
change the unit and a fresh audio-board watch).

### Live session with the owner in front of the robot (2026-09-05, 12:17–12:27)

Sampled every 30 s from `/api/device/diagnostics` while the owner ran a math
session by voice with moves, idle life, and tracking on (app-side path,
service process only):

| Measure | Value |
| --- | ---: |
| Frames read while a session was live | 884 |
| Frames with a face | 851 (96 %) |
| Detector mean | 10.7 ms |
| Head updates issued (aims) / refused | 345 / 0 |
| Largest commanded offset | yaw 20.0° (the default limit), pitch −8.8° |
| Recorded moves played during the session | 9 (question, correct, incorrect moments) |
| Learning-buddy python process CPU (20 s window, tracking on) | 4.5 % of one core |
| Audio turn owner during the run | alternated `speaker` / `microphone` / free; never both, no overlap |
| Audio board / speaker | DSP responding, speaker not degraded, no new audio client |

Tracking released the head every time a move or a behavior took it and
re-centred afterwards; with no face for 2 s (session over) the head stayed
still and the arbiter owner returned to `None`. Idle life played nothing in
this run: with auto-listen the microphone turn is open between spoken lines
and tracking owns the head whenever a face is visible, so idle motions only
appear when nobody is in front of the robot and audio is idle (by design;
tracking > idle).

One defect was found and fixed in the same session (`23dca50`): the feedback
move right after grading was refused by the adapter because `THINKING` was
still pending behind a 0.2 s tracking goto; a move armed for a newer behavior
now supersedes the pending one.
