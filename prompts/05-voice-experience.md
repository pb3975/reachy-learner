# Agent prompt: coordinated child voice experience

Work in the private `reachy-learning-buddy` repository. Implement milestone 5, **Voice experience**, as a complete laptop/browser vertical slice.

Before editing, read `AGENTS.md`, `TODO.md`, `README.md`, the lesson engine/state machine, `SpeechOutputPort`, lesson-event and revision handling, robot behavior boundary, microphone/STT lifecycle, child and parent UIs, mixed-session coordinator, and all tests, including the headless browser-runtime suite. Preserve existing user changes. Start from the current test baseline and report any pre-existing failure before changing code.

Do not install system packages or download voices. The laptop browser speech-synthesis API is the implementation target for this milestone. If no suitable local English voice is installed, preserve a safe browser-default fallback and report the optional dependency rather than installing it.

## Outcome

Reachy uses one friendly, age-appropriate voice profile to speak every learner-facing event first. Speech, the matching display revision, and a named robot behavior are coordinated as one ordered presentation event. The learner can repeat, pause, resume, or stop speech safely, and no transition can leave speech output and microphone recording active together.

## Required scope

1. Introduce one explicit, typed voice profile shared by configuration, API snapshots, and the browser renderer. It must include a stable profile ID, locale, optional preferred browser voice name, rate, pitch, and volume. Validate bounded values and provide a documented child-friendly default. Do not scatter rate/pitch constants through UI code.
2. Resolve the browser voice deterministically after `speechSynthesis.getVoices()` and `voiceschanged`:
   - honor an exact configured voice-name override when available;
   - otherwise prefer a local English voice using a documented stable ranking;
   - otherwise use the browser default without blocking the lesson;
   - expose the requested profile and resolved browser voice in developer diagnostics;
   - never describe a voice with an inferred gender, age, ethnicity, or identity.
3. Tune the default rate, pitch, volume, and child-facing phrasing for clear listening by a four-year-old. Keep sentences short and preserve curriculum meaning, expected answers, ASL accuracy, and deterministic scoring. Do not use an LLM to rewrite content.
4. Replace the current loosely coupled speech/display/behavior updates with one revisioned presentation-event contract. Each event must carry at least a monotonic revision, kind, spoken/display text, named `RobotBehavior`, voice profile ID, and lifecycle state. The same event revision shown on screen must be the one spoken and associated with the robot behavior.
5. Add the smallest presentation coordinator/queue needed to guarantee ordering:
   - enqueue events in lesson-engine order;
   - activate at most one spoken event at a time;
   - do not replay an event because of state polling;
   - execute only named behaviors through `RobotPort`, never raw motion coordinates;
   - make duplicate completion/interruption acknowledgements idempotent;
   - prevent a stale acknowledgement from completing or interrupting a newer revision;
   - recover from missing browser speech callbacks with a bounded watchdog rather than deadlocking learner input forever.
6. Define explicit lifecycle states such as `queued`, `speaking`, `paused`, `completed`, and `interrupted`. Keep lesson-state transitions separate from presentation lifecycle while exposing both clearly in developer snapshots.
7. Add browser-to-server acknowledgement endpoints or an equivalently explicit boundary for speech start, pause, resume, completion, error, and interruption. Validate the current revision and legal transition. Browser speech-synthesis failure or absence must produce a visible diagnostic and safely complete/fallback; it must not strand the lesson.
8. Update the child controls and semantics:
   - **Hear it again** requests a fresh revision of the current learner-facing event and restarts it from the beginning;
   - **Pause voice** pauses only the active utterance and leaves the microphone/input gated;
   - **Resume voice** resumes the paused utterance without creating a duplicate lesson event;
   - **Stop voice** cancels the active utterance, records it as interrupted, and keeps the current visual/activity available;
   - controls are visible/enabled only in valid states, have clear accessible labels, and remain usable at 1280×720 and 390×844;
   - a new question, hint, feedback event, break, transition, or summary cancels/replaces obsolete browser audio safely.
9. Enforce a single audio-turn invariant across browser UI and server APIs:
   - microphone recording cannot start while presentation state is `speaking` or `paused`;
   - starting/replacing speech first stops and discards any active microphone recording and releases its tracks;
   - pausing speech does not permit recording;
   - interruption must finish canceling speech before recording becomes available;
   - stale `MediaRecorder`, `SpeechSynthesisUtterance`, timer, and callback events cannot re-enable the wrong controls;
   - STT upload/transcription must not race an active spoken turn into answer submission.
10. Preserve auditory-first behavior for math, phonics, ASL, mixed-segment transitions, breaks, review, feedback, and summaries. Do not regress manual-only ASL confirmation or expose answer/confirmation controls before the matching event completes or is deliberately interrupted.
11. Update the parent/developer console to show the configured voice profile, resolved browser voice when reported, active presentation revision/lifecycle, pending queue depth, and last interruption/error. Add useful developer controls for repeat, pause, resume, and stop without turning the parent console into the learner-facing voice configuration experience planned for milestone 6.
12. Add configuration and README documentation for the optional exact browser voice-name override and profile parameters. Make clear that browser speech is still the laptop fallback and does not claim to be Reachy's physical speaker.
13. Add or update tests for:
   - voice-profile validation, defaults, environment configuration, and safe serialization;
   - deterministic voice selection with immediate, delayed `voiceschanged`, exact-match, local-English, and browser-default cases;
   - presentation-event shape, monotonic revisions, ordered dequeue, and polling de-duplication;
   - legal lifecycle transitions plus duplicate/stale acknowledgement handling;
   - repeat creating one fresh revision, pause/resume retaining a revision, and stop marking it interrupted;
   - watchdog/error fallback without deadlock;
   - speech/display/behavior revision agreement for every lesson event kind;
   - microphone/speaker mutual exclusion, including pause, interrupt, replacement speech, stale callbacks, and active recording cleanup;
   - child and parent control visibility/enabling at each lifecycle state;
   - real headless-browser runtime behavior at 1280×720 and 390×844 using a controllable speech-synthesis/media-recorder stub;
   - standalone math, phonics, ASL, and mixed-session regression behavior.
14. Update `README.md` with the voice-selection and control flow. Mark milestone 5 complete in `TODO.md` only after every acceptance check passes.

## Design guidance

- Prefer a small `VoiceProfile` plus `PresentationEvent`/`PresentationCoordinator` boundary over adding more timing booleans to `child.js`.
- Treat browser callbacks and polling responses as asynchronous, stale-prone inputs. Compare revisions before mutating lifecycle or audio controls.
- Keep one authoritative presentation revision. If a browser-specific acknowledgement ID is needed, make its relationship to the presentation revision explicit.
- A paused utterance still owns the audio turn. Only `completed`, `interrupted`, or a handled terminal error releases learner input.
- Preserve visual content when speech is paused or stopped. Interrupting narration is not skipping the activity.
- Keep timeouts bounded and injectable so tests do not sleep in real time.
- If multiple child displays are open, fail safely: one client must not acknowledge another client's stale revision. Do not build full multi-display synchronization yet, but do not use a process-global browser boolean with no revision ownership.

## Non-goals

- Cloud TTS, generated voices, voice cloning, recording a child's voice, or downloading voice/model assets.
- Physical Reachy speaker/audio streaming, GStreamer changes, or MuJoCo audio implementation.
- ESP32 audio/display implementation or multi-device leader election.
- Learner profiles, parent curriculum editing, mastery charts, or data export.
- New curriculum, scoring, ASL recognition/camera grading, or changes to Hailo/Whisper inference.
- LLM-generated phrasing, scoring, voice selection, or motor control.
- Background music, sound effects library, or media playlist functionality.

## Acceptance checks

- `uv run pytest` passes, including the runtime browser tests.
- `uv run python -m compileall -q src tests` passes.
- Manual browser review identifies and documents the resolved local voice or browser-default fallback, and confirms the configured profile values.
- For math, phonics, ASL, and mixed lessons, the displayed revision, spoken text, presentation revision, and named robot behavior remain aligned.
- Manual controls demonstrate: start speech, pause, verify input remains gated, resume without duplication, stop, verify speech is quiet, then start microphone input; repeat produces exactly one new revision.
- Starting a new prompt while recording stops/discards the recording and releases all microphone tracks before speech begins.
- Stale completion/interruption callbacks cannot unlock controls for a newer event.
- Speech-synthesis absence/error and a missing end callback recover visibly without deadlocking the activity.
- Child controls fit and remain operable at 1280×720 and 390×844; browser console shows no errors.
- Standalone and mixed lessons retain correct sequencing, scoring, persistence, ASL semantics, summaries, and speech-first gating.
- No generated database, downloaded voice/model asset, `.env`, recorded audio, or scratch file is committed.

## Handoff

Commit the completed bounded scope on your working branch. Return:

- concise implementation summary;
- voice profile defaults and exact voice-resolution ranking;
- presentation-event/lifecycle/API decisions;
- microphone/speaker invariant and stale-callback protections;
- tests and manual checks run with results;
- resolved browser voice on the development machine or fallback used;
- known limitations or follow-up risks;
- commit hash;
- files changed.

Do not start milestone 6 or broaden the scope without approval.
