# Reachy Learning Buddy milestones

This is the prioritized laptop-development backlog. Complete and verify one milestone before dispatching the next implementation prompt.

Status key: `[x]` complete, `[ ]` pending.

## 1. Microphone answer loop — complete

- [x] Local `whisper.cpp` speech-to-text with a Hailo-8L adapter boundary.
- [x] Push-to-talk recording from the child browser.
- [x] Prevent listening while Reachy is speaking.
- [x] Show the transcript for confirmation before deterministic scoring.
- [x] Preserve typed-answer fallback.
- [x] Reject silent and non-speech Whisper results.
- [x] Bound uploads and recording duration, normalize audio locally, and delete temporary audio.
- [x] Validate the Hailo backend on the Raspberry Pi 5 with the official Hailo-8L Whisper `base` CLI.

## 2. Phonics and spelling — complete

- [x] Introduce a shared deterministic question contract without changing math behavior.
- [x] Add letter recognition and letter-sound questions.
- [x] Add beginning-sound questions.
- [x] Add CVC word questions, including CAT, DOG, and SUN.
- [x] Add question-owned progressive hints.
- [x] Speak prompts, hints, and feedback from the same events shown by the UI.
- [x] Support phonics answers through both confirmed STT transcripts and typing.
- [x] Persist phonics attempts/mastery under stable skill identifiers.
- [x] Add deterministic generator, scoring, state-transition, persistence, and web tests.

## 3. ASL teaching — complete

- [x] Add authoritative A–Z fingerspelling reference cards.
- [x] Speak clear instructions while displaying each reference card.
- [x] Add manual **I made the sign** confirmation through `ASLRecognizer`.
- [x] Record completion separately from automatic correctness claims.
- [x] Do not add automatic camera grading yet.

## 4. Mixed lessons — complete

- [x] Sequence math → phonics → ASL → review.
- [x] Make segment lengths configurable.
- [x] Add scheduled breaks and named celebration behaviors.
- [x] Produce a complete cross-domain session summary.
- [x] Preserve deterministic ordering when a seed/configuration is fixed.

## 5. Voice experience

- [x] Select and configure a friendly default voice.
- [x] Tune speaking speed and phrasing for a four-year-old.
- [x] Coordinate speech, named robot gestures, and display revisions in one event queue.
- [x] Add repeat, pause, resume, and interrupt controls.
- [x] Verify that interruption cannot leave the microphone and speaker active together.

## 6. Parent experience

- [x] Add learner profile management.
- [x] Show skill history and mastery charts.
- [x] Add useful session summaries.
- [x] Add curriculum configuration.
- [x] Export learner data in a documented portable format.

## 7. Hardware emulation

- [x] Record the target Waveshare `ESP32-S3-Touch-LCD-4`, SKU `28154`, and its 480×480 capacitive-touch constraints.
- [ ] Record the PCB revision when the physical board is available.
- [x] Add a browser-based ESP32 display emulator against the display port contract.
- [x] Add fake Reachy microphone and speaker adapters.
- [x] Add simulated camera/ASL-recognizer input.
- [x] Test disconnect, timeout, retry, and recovery paths.

## 8. Physical ESP32-S3 integration

- [ ] Confirm the attached SKU `28154` PCB revision from its physical marking.
- [ ] Back up and document recovery of the factory firmware before flashing.
- [ ] Establish a pinned revision-matched ESP-IDF/LVGL toolchain.
- [ ] Implement and flash the protocol-v1 480×480 touch-display firmware.
- [ ] Provision Wi-Fi and device credentials locally without committing secrets.
- [ ] Add an authenticated device-only network listener while keeping learner and parent routes loopback-only.
- [x] Validate lesson flow, touch actions, reboot, reconnect, and factory restore on the physical board (per-state rendering and measurement rows remain in the acceptance record).

## 9. Raspberry Pi tailnet and deployment

- [x] Enroll the Pi in the intended tailnet while preserving LAN OpenSSH access.
- [x] Remove verified stale application services, environments, and files.
- [x] Deploy the app reproducibly as a non-root boot service bound to loopback.
- [x] Access child and parent views through a tailnet SSH tunnel.
- [x] Validate official Hailo-8L Whisper `base` inference, service adapter availability, and transcript-confirmation boundary.
- [x] Verify service recovery, data backup/restore, and thermal health.
- [x] Reboot once with approval and verify boot recovery.

## 10. Integrated Pi + Reachy Mini Lite + ESP32 bring-up

- [x] Reconcile the ESP32 and Pi deployment workstreams on one traceable integration branch with a deployed-commit marker.
- [x] Pin the official Reachy SDK for hardware without MuJoCo and deploy it to the Pi.
- [x] Run the official daemon in the foreground on loopback with no motion and clean shutdown.
- [x] Add physical Reachy robot, speaker, and microphone adapters behind the existing ports with fake-backed tests.
- [x] Confirm the minimal antenna motion, official wake-up, low-volume speech, and microphone capture with the user.
- [x] Move the physical ESP32 gateway to the Pi and complete the observed physical acceptance rows.
- [x] Run the user-observed auditory-first math → phonics → ASL → review session and bounded recovery checks.
- [x] Make the ESP32 wording match the spoken/child-page wording exactly (for example the display says "Continue" where Reachy says "Tap Ready"), and give the ESP32 screens a polish pass (owner feedback after the first session). Canonical labels live in `src/reachy_learning/display/labels.py`; the parity firmware is built but not flashed.
- [x] Flash the ESP32 with the wording-parity firmware build and deploy the branch to the Pi (done 2026-09-04 with owner approval; the eyes-on screen check and the display-only rows remain open in `docs/esp32-physical-acceptance.md`).
- [x] Make Reachy more expressive: opt-in `expressive` motion profile, ElevenLabs voice through the sentence cache with Piper fallback, parent-console voice preview, and procedural sound cues (`REACHY_BUDDY_SOUND_CUES=on`).
- [x] Reduce answer latency: `REACHY_BUDDY_MICROPHONE_STT=stream` streams Reachy's microphone to the speech provider with endpointing (about 2 s per turn); the Hailo file path remains the offline `file` mode. A resident Hailo worker is still open for offline use.
- [ ] Follow up on the XMOS audio-board DSP halts with Pollen support; keep the keep-alive rule, the console reset, and the watchdog until resolved (recurred 2026-09-04 after about 24 h and twice on 2026-09-05, the second time right after a service restart; both reboots cleared it).
- [ ] Fix the firmware's post-provision setup loop so it restarts into the new configuration.
- [x] Streaming speech provider abstraction, phase 1: provider-independent `SpeechProvider`/`SpeechSession`/`SpeechEvent` boundary, `SpeechGateway`, deterministic mock provider, loopback `WS /api/speech/realtime`, and the confirmation-only transcript path.
- [x] Muse provider: `MuseSpeechProvider` behind the same boundary, browser streaming client on the child page (owner approved 2026-09-04); the Pi needs `REACHY_BUDDY_MUSE_API_KEY` in its environment file before switching the provider from `mock` to `muse`.
- [ ] Parakeet fallback provider: owner decision required (same boundary; local or cloud placement).
- [ ] Muse diarization mode: two trials with a 4.5 s two-speaker clip returned only `speechStart` and cumulative `transcript` events (fields `audioProcessedMs`, `final`, `transcript`, `type`), no `speaker` events and no final within the 5 s close window. Endpointing stays the mode; revisit with longer audio or Meta's diarization docs.
- [ ] Tailnet: `REACHY_BUDDY_TAILNET_ALLOWED_LOGINS` is set to the owner's login on the Pi; add more logins there if another tailnet account should open the pages.
- [x] Audio self-recovery: `audio_board` diagnostics (DSP control reads, silent-capture streak), the console's confirmation-gated **Reset Reachy audio** button (`POST /api/parent/audio/reset`), and the opt-in idle-time watchdog (`REACHY_BUDDY_AUDIO_BOARD_WATCHDOG=on`, owner request 2026-09-05); auto-listen is gated on the DSP responding and resumes after a reset.
- [x] ESP32 pictures: the firmware renders the curriculum emoji (Noto Color Emoji, OFL) as embedded RGB565+alpha pictures with per-`visual_kind` layouts; flashed 2026-09-05 (2,324,976 bytes) and confirmed on screen by the owner.
- [x] Bigger question banks and random order: per-session curriculum seeds
  (stored with the session, shown in the parent session detail, replayable
  through the developer API, never child-facing), a shuffled skill cycle that
  covers every skill before repeating, math to twenty across twelve skills,
  all twenty-six letters and twenty-two CVC words with vowel and rhyme skills,
  43 firmware pictures, and the documented `sequence` visual kind.
- [x] Voice-first turn loop: `REACHY_BUDDY_AUTO_LISTEN`, `REACHY_BUDDY_VOICE_CONFIRMATION=voice`, and the rules-first answer interpreter with `REACHY_BUDDY_ANSWER_INTERPRETER=muse_spark` for the residue; attempts record confirmation, transcript, candidate, confidence, and interpreter source (console and export schema 1.1).

## 11. Presence and personality (owner requests, 2026-09-05)

- [x] Face tracking during lessons: keep Reachy's head oriented toward the child while a session runs (camera on the Pi, named behavior only, bounded motion table), pausing tracking while a scored answer is graded. (`presence/emotes-and-tracking`, app-side YuNet through the head arbiter; see `docs/robot-moves.md`.)
- [x] More animation and emotion: use Reachy's native sounds, emotes, and dances from the official SDK for celebrations, encouragement, breaks, and transitions, layered with the existing cues so lessons feel more fun without overlapping speech. (Reviewed allowlist of 32 moves, sounds in front of the spoken line under the speaker lock, idle life between events.)
- [ ] Spoken sounds in phonics: the recognizer often returns nothing for a bare "buh"; consider a nudge that asks for the sound a few times ("buh buh buh") or accepting the letter name as the spoken form for letter-sound questions.
- [x] Geography, a fourth scored domain (2026-09-05, prompt 14): a reviewed
  bank of fifty states, twelve countries, the continents and oceans with
  recognition and choice questions (landmarks, flags, water or land, capital
  choices, continents), an optional spoken capital-naming skill, pictures on
  the child page and the ESP32 from public-domain Natural Earth data, the Noto
  emoji font, and CC0/public-domain Commons photos, and the `picture_choice`
  and `place_picture` protocol v1 additions. The 120 px curriculum pictures
  became palette images so the firmware fits under half the partition.
- [ ] ESP32 boot loop (2026-09-05, after the geography deploy): the board
  resets every two seconds right after Wi-Fi radio start on both the geography
  and the bigger-banks image, survives a power cycle, and beeps at each
  restart; see `docs/esp32-physical-acceptance.md`. The firmware's new
  reset-reason log reads power-on/EN reset every time, and the Pi 5 detects a
  3 A supply, which caps all USB ports together at 600 mA shared with the
  audio board and the camera. Fix on the owner's side: a 5 A supply or
  `usb_max_current_enable=1` (Pi reboot), or a powered hub for the display.
  Powered from the laptop the board passed the geography eyes-on rows on
  2026-09-06. The recurring XMOS DSP halts share the same USB budget (the
  board refused a software reset until the robot cable was re-plugged).
- [ ] Counting pictures stop at fifteen (`MAX_PICTURE_COUNT`). Sixteen to twenty would need a fourth picture row, a smaller embedded picture size, or a scrolling visual panel; revisit if a learner outgrows fifteen.

## Orchestration checklist

For each milestone:

- [ ] Keep its implementation prompt in `prompts/`.
- [ ] Give the agent one bounded milestone and explicit non-goals.
- [ ] Require tests and manual verification proportional to the change.
- [ ] Require an implementation summary, test evidence, known limitations, and commit hash.
- [ ] Review and merge before dispatching work that depends on it.
