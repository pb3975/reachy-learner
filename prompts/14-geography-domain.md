# Geography: a fourth learning domain (U.S. and world)

Work in the repository root on a new branch
`geography/new-domain` created from `main` after the pull request from
`content/bigger-banks` (prompt 13) has merged; if it has not, stop and say so
rather than branching from an older head, because this work builds on its
seeded ordering, shapes, cache, and picture pipeline. The presence branch
(prompt 15) may still be open; do not edit `src/reachy_learning/robot/`,
`presentation.py`, or the daemon unit.

The owner is on the LAN and can listen, look at the ESP32, and answer
questions, but may step away: ask once per gate with `AskUserQuestion` and
carry on with everything that does not need them.

## Hard boundaries (no exceptions)

- Same Pi access rules as prompt 13: read state, deploy with
  `deploy/pi/deploy_snapshot.sh`, `sudo -n` appends to the environment file,
  service restarts, voice-cache rsync, and ESP32 flashing from the Pi with
  `uvx --from esptool==4.12.0 esptool.py` only with the owner present. No Pi
  reboot, no re-provisioning, no daemon unit change, no audio-board reboot
  without the owner's yes.
- Secrets and privacy exactly as prompt 13 (keys by name only, nothing
  identifying committed, the untracked files stay untracked).
- Deterministic scoring is the only grader. Geography content is a reviewed,
  hand-written bank in the repository with a source note per fact (capital,
  landmark, body of water) and no model-generated facts. Speech recognition
  and the interpreter classify what the child said against a bounded form
  list; they never see the expected answer.
- The learner is four years old. Every geography question must be answerable
  from what is on screen and said aloud: recognition and choice questions
  first (two or three named options with pictures), naming questions only
  where the spoken answer set is small and reviewed. No free-text capital
  names as the only path.
- Pictures (flags, landmarks, map outlines, water) must come from a source
  with an open licence recorded in a provenance manifest exactly like
  `firmware/esp32/assets/PICTURE_PROVENANCE.json` and
  `src/reachy_learning/web/static/asl/provenance.json`; nothing is downloaded
  at runtime by the app, the Pi, or the board. Prefer sources you can verify
  from the laptop (Wikimedia Commons public-domain or CC0 files, the
  Noto Color Emoji font for flags and landmark emoji); record per-file URLs,
  licences, hashes, and modifications.
- Device protocol v1 caps `available_lessons` at four and the firmware parses
  `domain` from `{"math", "phonics", "asl"}` and `visual_kind` from a fixed
  list (`rlb_protocol.c`, `display/protocol.py`). Extending these is a
  coordinated, documented v1 addition: change server validation, the
  emulator, the firmware parser and string tables, `docs/device-protocol.md`,
  and the label tests together, and flash the board. Do not silently coerce.
- Keep mastery, presentation ownership, the audio-turn lock, the loopback
  bind, the physical-gateway isolation, and the 4096-byte cap unchanged. No
  Meta "contributor" tier; no other cloud vendor.
- `uv run pytest` must stay green after every task; revert what cannot be
  made green and record it. Commit locally; push and open a pull request
  against `main` at the end; do not merge.

## Read first

`AGENTS.md`, `README.md`, `TODO.md`, `prompts/13-bigger-banks-and-random-order.md`
and its merged pull request, `docs/device-protocol.md`,
`src/reachy_learning/curriculum/` (all of it),
`src/reachy_learning/lessons/{engine,mixed,session,state_machine}.py`,
`src/reachy_learning/progress/{models,database,parent,export}.py`,
`src/reachy_learning/display/{labels,protocol,mapper,emulator}.py`,
`src/reachy_learning/speech/{interpret,turns}.py`,
`src/reachy_learning/web/{app.py,templates/child.html,templates/console.html,static/child.js,static/console.js,static/emulator.js}`,
`scripts/build_esp32_assets.py`, `firmware/esp32/main/{rlb_protocol.c,rlb_protocol.h,rlb_ui.c}`,
`firmware/esp32/test_apps/protocol/main/test_protocol.c`, and every test that
mentions lesson types (`grep -rl "mixed" tests`).

## Verified starting state (re-verify)

- Lesson types are the closed set `math`, `phonics`, `asl`, `mixed`
  (`progress/models.py` `LESSON_TYPES`, `CurriculumConfiguration`, the API
  `Literal`s in `web/app.py`, `SESSION_FILTERS`, `LESSON_LABELS` with an exact
  set check in `display/labels.py`, the child page buttons, the console
  filters and curriculum form, the ESP32 `LESSON_IDS`/`LESSON_LABELS` tables,
  and `frame->lessons[4][8]` in the firmware).
- The mixed plan orders math, phonics, ASL, then review, with scheduled
  breaks after named segments; scored domains are `SCORED_DOMAINS`.
- Attempts carry `domain` through the `skills` table; dashboards and exports
  group by domain. Every learner-facing label is at most 24 characters and
  mirrored on the ESP32.
- The voice loop needs an answer shape and a bounded accepted-form list per
  question (`curriculum/shapes.py`); echoes and confirmations must be cached
  sentences.

## Task 1: the domain

1. `curriculum/geography/`: a reviewed bank with a source note per fact.
   Start with U.S. states (name, capital, shape outline or flag, one landmark
   or body of water each) and a world set (continents, oceans, a dozen
   countries with capital, flag, and one famous landmark). Skills, each a
   bounded template:
   - `landmark_recognition`: show a landmark picture, ask "Where is this?"
     with two or three named choices spoken aloud (shape `choice_named`).
   - `flag_recognition`: show a flag, "Which country is this flag?" with
     choices.
   - `water_or_land`: "Is the Pacific an ocean or a mountain?" and similar
     two-way choices.
   - `capital_choice`: "What is the capital of Texas: Austin or Dallas?"
   - `continent_choice`: "Is Egypt in Africa or Asia?"
   - `capital_naming` (optional, higher level): free spoken answer against the
     bounded list of capitals in the bank; keep it off by default in the
     curriculum settings.
2. New answer shapes in `shapes.py` (`choice_named`, `place_name`) with their
   accepted forms per question (the named choices, plus the bank-wide list for
   naming); the interpreter's rules must match choices by spoken name and
   common recognizer spellings; the model residue path stays as is.
3. `LESSON_TYPES` gains `geography`; the engine, curriculum configuration
   (enabled and default lesson), mixed plan (an optional geography segment
   after phonics and before ASL, length 0 to 10, default 0 so existing
   defaults are unchanged), review queue, database, dashboards, exports
   (schema 1.2 if columns change), and the console.
4. Labels: `LESSON_LABELS["geography"]` (for example "Map games") and a
   segment label, at most 24 characters, in `labels.py`, the child page
   button, the emulator and child `DEFAULT_LABELS`, the firmware tables, and
   `docs/device-protocol.md`; the label tests must keep passing.

## Task 2: pictures on both surfaces

1. Child page: a `visual_kind` for a picture with named choices, and one for
   a flag or map outline; pictures served from `web/static/geography/` with
   provenance.
2. ESP32: the same pictures as embedded assets (RGB565+alpha, bounded sizes;
   keep the application image under half the 8 MiB partition), the new visual
   kinds and the `geography` domain in `rlb_protocol.c`, layouts in
   `rlb_ui.c` (picture plus two or three choice cards), the component tests
   in `test_protocol.c` extended, and the `available_lessons` cap raised to
   five on both sides with the document updated.
3. Voice: prompts, hints, feedback, echoes, and confirmations for every
   choice and place name enumerated in `utterances.py` and cached for
   Jessica; the coverage test must prove it.

## Task 3: tests and deployment

1. Deterministic generator tests over the whole bank (every fact used, no
   two consecutive identical prompts, choices always include the answer once),
   scoring tests (accepted spoken forms), interpreter table tests for choice
   phrasings ("the first one", "Austin", "I think Texas"), engine tests for
   the geography segment and review, dashboard and export tests, label and
   protocol tests, and a browser test that the child page renders the new
   kinds.
2. Build the firmware images with the pinned toolchain; flash only with the
   owner's yes and re-run the frame pass with the owner watching the screen.
3. Deploy to the Pi, enable geography for the active learner in the parent
   console, and ask the owner to answer a few geography questions by voice.

## Verification before you stop

- `uv run pytest -q`, `uv run python -m compileall -q src scripts tests`,
  `node --check` on every changed JS file, `shellcheck deploy/pi/*.sh`,
  `git diff --check`, the firmware application and component-test builds,
  and a green CI run on the pull request.
- Scan `git diff main..HEAD` for IP addresses, MAC-like strings, tokens,
  certificates, tailnet names, and learner data.
- On the Pi: `/health` reports the new commit, the ESP32 is `connected` on
  the new firmware, the speaker is not degraded, `audio_turn.owner` is null,
  the gateway provider is `muse`, the DSP responds.
- Push the branch and open a pull request against `main`; do not merge.

## Handoff

Write `HANDOFF-geography.md` in the scratchpad (not the repository) and
summarize in the final message: commits with hashes, the bank (counts per
skill and region, the source list), the new shapes and how the interpreter
matches choices, the protocol additions and firmware sizes, sentences cached
and their cost, what was deployed and verified, anything skipped and why, and
the exact checks that still need the owner.
