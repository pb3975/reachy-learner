# Bigger question banks, random order, and green CI

Work in the repository root on a new branch
`content/bigger-banks` created from `main` (head `06d9dcc`, the merge of pull
requests #1 and #2; the Pi runs the same tree as `77b043c`). Another agent is
working in parallel on `presence/emotes-and-tracking` (prompt 15): it owns
`src/reachy_learning/robot/`, `src/reachy_learning/presentation.py`,
`deploy/pi/reachy-mini-daemon.service`, and the robot sections of the docs. Do
not edit those files; if you must touch `presentation.py`, keep the change to
one additive hook and say so in the handoff. Prompt 14 (geography) starts
after this branch merges and will build on the generator and label changes
you make here, so keep them general.

The owner is on the LAN and can listen to Reachy and look at the ESP32, but
may step away: ask once per gate with `AskUserQuestion` and, if there is no
answer, carry on with everything that does not need them.

## Hard boundaries (no exceptions)

- The Pi is `<linux-user>@<private-ipv4>` on the LAN (or `<linux-user>@<tailnet-host>`
  over the tailnet); strict host-key checking, keys pinned. Allowed: read
  state, `deploy/pi/deploy_snapshot.sh`, `sudo -n` appends to
  `/etc/reachy-learning-buddy/environment` (the owner allowed these on
  2026-09-05), restarting `reachy-learning-buddy.service`, rsyncing the voice
  cache under `<USER_HOME>/.local/share/reachy-learning-buddy/voice-cache/`,
  and flashing the ESP32 from the Pi with `uvx --from esptool==4.12.0
  esptool.py` (the board is on the Pi's USB; card `3-1.1` is the audio board,
  `3-1.4` the camera; the only Espressif serial device is the display). Not
  allowed: rebooting the Pi, re-provisioning the ESP32, changing the Reachy
  daemon unit, or rebooting the audio board without the owner's yes (the
  console button and the watchdog exist for that).
- Secrets: `META_API_KEY` and `ELEVEN_LABS_API_KEY` live only in
  the ignored local `.env` file and the Pi
  environment file. Read by variable name, pipe values without printing, never
  commit, log, or echo them. Never commit addresses, MACs, serials, tailnet
  names, learner data, audio, or transcripts. `.env`, `.local/`,
  `data/voice-cache/`, `data/main.kcl`, builds, `managed_components/`, and
  `sdkconfig` stay untracked; never modify or stage `data/main.kcl`.
- Deterministic scoring is the only grader. Every question stays a reviewed,
  hand-written bank entry or a seeded template; no model generates curriculum
  content or grades anything. Keep mastery, presentation ownership, the
  audio-turn lock, the loopback bind, the physical-gateway isolation, the
  4096-byte WebSocket cap, and device protocol v1 unchanged (adding pictures
  is not a protocol change; adding visual kinds is, see task 4).
- Every new spoken line must be enumerated by `curriculum/utterances.py` and
  cached for the Jessica voice; `tests/test_voice_cache.py` must keep proving
  coverage. No Meta "contributor" model tier; no other cloud vendor.
- `uv run pytest` must stay green after every task (324 passed at the start);
  revert what cannot be made green and record it. Commit locally with clear
  messages; push the branch and open a pull request against `main` at the
  end; do not merge.

## Read first

`AGENTS.md`, `README.md` (curriculum, voice cache, voice-first turns, ESP32
sections), `TODO.md`, `prompts/12-voice-first-turns.md`,
`src/reachy_learning/curriculum/{questions,shapes,utterances}.py`,
`src/reachy_learning/curriculum/math/questions.py`,
`src/reachy_learning/curriculum/phonics/questions.py`,
`src/reachy_learning/lessons/{engine,mixed,session}.py`,
`src/reachy_learning/speech/{interpret,turns}.py`,
`src/reachy_learning/progress/{models,database}.py`,
`src/reachy_learning/display/{mapper,protocol,labels}.py`,
`src/reachy_learning/web/app.py`, `src/reachy_learning/web/static/child.js`,
`scripts/{build_voice_cache,build_esp32_assets}.py`,
`firmware/esp32/main/{rlb_ui.c,rlb_protocol.c}`, `firmware/esp32/README.md`,
`.github/workflows/tests.yml`, and
`tests/{test_math,test_phonics,test_session,test_mixed,test_voice_cache,test_answer_interpreter,test_display_labels,test_browser_runtime}.py`.

## Verified starting state (re-verify, do not assume)

- Math: six seeded skills (number identification, counting, larger number,
  addition and subtraction within 5, visual quantity), numbers 0 to 10,
  pictures star and apple. Phonics: four letters (B, M, S, T) with reviewed
  sound aliases, three CVC words (CAT, DOG, SUN), skills letter recognition,
  letter sounds, beginning sounds, CVC spelling. ASL: 26 cards. Every
  generator takes `seed`; the engine uses `random_seed=7` for standalone
  lessons and the mixed plan's seed (default 7) for mixed ones, so the same
  lesson repeats the same questions every day.
- The answer interpreter (`speech/interpret.py`) receives the question's
  shape and that shape's accepted forms from `curriculum/shapes.py`
  (`number_0_10`, `letter`, `letter_sound`, `beginning_sound`, `cvc_word`).
  The voice loop joins spelled letters across turns and echoes candidates
  with the cached lines enumerated by `utterances.py` (`echo_candidates()`).
- Jessica voice cache: 688 sentence clips on the laptop under
  `data/voice-cache/jessica/` and on the Pi; `scripts/build_voice_cache.py
  --env-file <local-env-file>
  --voice-id <id from the cache's index.json voice_settings> --voice jessica`
  synthesizes only uncached sentences (about $0.30 per 1,000 characters).
- ESP32 pictures: `scripts/build_esp32_assets.py` renders the `PICTURES`
  tuple (star, apple, ball, moon, sun, turtle, cat, dog) from the installed
  Noto Color Emoji font into `firmware/esp32/main/assets/pictures/` with a
  provenance manifest; `rlb_ui.c` lays out every `visual_kind`; the board
  runs the pictures build (2,324,976 bytes). Build with the pinned toolchain
  exactly as `firmware/esp32/README.md` describes.
- Pi environment: streamed microphone, Muse provider, auto-listen on, voice
  confirmation on, Muse Spark interpreter with a 3 s timeout, sound cues on,
  audio-board watchdog on. The XMOS audio board halts every few hours; the
  watchdog reboots it while audio is idle.
- CI (`.github/workflows/tests.yml`) is red on `main`: the seven
  `tests/test_browser_runtime.py` tests raise `httpx.ReadTimeout` on the
  GitHub runner (line 157) instead of skipping; everything else passes.

## Task 1: random order that stays reproducible

1. Give every session its own seed: derive it from the session id and a
   per-learner salt in `LessonEngine.start` unless a seed was passed
   explicitly (developer API, mixed plan, or tests). Persist the seed with the
   session (`session_history` gains a nullable `seed` column with a
   migration) and show it in the parent session detail so a parent can replay
   a session. The mixed plan keeps its explicit `seed` field; when omitted,
   the session seed applies.
2. Shuffle skill order per session instead of the fixed round-robin, while
   guaranteeing every skill appears before any repeats and that two
   consecutive questions never share the same prompt or answer. Keep the
   review queue, hints, and mastery semantics unchanged.
3. Tests: same seed gives the same session twice; different sessions differ;
   every skill appears within one cycle; the existing deterministic tests keep
   passing with their explicit seeds; the seed never reaches child-facing
   responses or the ESP32 frame.

## Task 2: more numbers

Extend the math bank without changing the deterministic contract:

1. Number identification, counting, and visual quantity up to 20 (pictures
   for counts above 10 use two rows of five plus a third row; check the ESP32
   grid and the child page render 11 to 20 legibly, or cap counts at 15 with a
   note).
2. Addition and subtraction within 10; "one more" and "one less"; ordering
   three numbers ("Which is the smallest?"); simple patterns
   ("2, 4, 6, what comes next?") with answers from the number shape only.
3. Two new picture sets for counting (from the same Noto Color Emoji font,
   added to `PICTURES` with provenance): for example fish and balloons.
4. Extend `curriculum/shapes.py` (`number_0_20`, number words to twenty), the
   interpreter rules (teen homophones such as "thirteen" versus "thirty"),
   `utterances.py`, and the hint tables. Every new prompt, hint, feedback
   line, echo, and confirmation sentence must be enumerated and cached.

## Task 3: more letters and words

1. All 26 letters for letter recognition and letter sounds, each with a
   reviewed sound spelling and aliases the recognizer actually writes (see the
   renderings table in `speech/interpret.py`; extend it per letter), an
   example word, and a picture. Choose example words whose pictures exist in
   the emoji font and add them to `PICTURES`.
2. At least twelve CVC words across short vowels (cat, dog, sun, bed, pig,
   cup, hat, bus, fox, jam, web, box...), each with a picture and beginning-
   sound aliases; keep the accepted spelled forms (`C A T`, `C-A-T`).
3. Rhyme and vowel questions as new phonics skills only if their answers fit
   an existing shape or a new bounded shape with a reviewed form list.
4. Update `shapes.py`, the interpreter, `utterances.py`, the voice cache,
   the ESP32 pictures, and the tests (table tests over every letter and word).

## Task 4: surfaces, cache, firmware

1. Rebuild the Jessica cache for the new sentences only, rsync it to the Pi,
   and prove coverage with `tests/test_voice_cache.py` (raise its bounds).
2. Add every new emoji to `scripts/build_esp32_assets.py`, regenerate, and
   keep `tests/test_display_labels.py` proving every curriculum emoji has an
   asset. If a new visual kind is needed (for patterns or ordering), add it
   to `display/protocol.py`, `mapper.py`, the firmware `VISUAL_NAMES`, the
   layouts, and `docs/device-protocol.md` as a documented compatible addition.
3. Build the application and component-test images with the pinned toolchain
   and record sizes against the 8 MiB partition; flash from the Pi only with
   the owner's yes, then confirm the new pictures on screen with them.
4. Child page: make sure counts to 20 and long words fit.

## Task 5: make CI green

Reproduce the `test_browser_runtime.py` timeouts with the workflow's
environment (Ubuntu runner, `uv sync --group dev --frozen`). Either make the
browser tests skip cleanly when a browser cannot drive the page within a
bound, or fix the runtime cause; do not delete the tests. The workflow must
finish green on the pull request.

## Verification before you stop

- `uv run pytest -q`, `uv run python -m compileall -q src scripts tests`,
  `node --check` on every changed JS file, `shellcheck deploy/pi/*.sh`,
  `git diff --check`, the firmware builds, the CI run on the pull request.
- Scan `git diff main..HEAD` for IP addresses, MAC-like strings, tokens,
  certificates, tailnet names, and learner data.
- Deploy to the Pi; `/health` reports the new commit, the ESP32 is
  `connected`, the speaker is not degraded, `audio_turn.owner` is null, the
  gateway provider is `muse`, the audio board's DSP responds. Owner check: one
  math and one phonics session by voice with the new content.
- Push the branch and open a pull request against `main`; do not merge.

## Handoff

Write `HANDOFF-content.md` in the scratchpad (not the repository) and
summarize in the final message: commits with hashes, bank sizes before and
after, how seeds are derived and stored, new sentences cached and their cost,
new pictures and firmware sizes, what was deployed and verified, the CI
result, anything skipped and why, and the exact checks that still need the
owner.
