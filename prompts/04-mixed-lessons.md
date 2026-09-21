# Agent prompt: deterministic mixed-lesson vertical slice

Work in the private `reachy-learning-buddy` repository. Implement milestone 4, **Mixed lessons**, as a complete laptop/browser vertical slice.

Before editing, read `AGENTS.md`, `TODO.md`, `README.md`, the existing math, phonics, and ASL curriculum contracts, lesson engine/state machine, speech event contract, progress database, child and parent UIs, robot behavior boundary, and all tests. Preserve existing user changes. Start from the current test baseline and report any pre-existing failure before changing code.

## Outcome

A learner can choose one mixed adventure that progresses deterministically through **math → phonics → ASL → review**, with child-friendly spoken transitions and scheduled breaks. Math and phonics remain deterministically scored; ASL remains manual, self-reported practice. The end screen and parent console show a complete cross-domain summary without treating ASL practice as correctness.

## Required scope

1. Add `mixed` as a lesson type without changing `math` as the API default or regressing standalone math, phonics, or ASL sessions.
2. Introduce a small, explicit mixed-session plan/configuration model. It must support bounded, validated lengths for the math, phonics, ASL, and review segments, plus a deterministic seed and break schedule. Provide child-appropriate defaults and expose the resolved plan in developer snapshots. Reject invalid or excessive values clearly rather than silently coercing them.
3. Execute core segments in exactly this order: `math`, `phonics`, `asl`. Keep the existing domain implementations as the source of question/card generation, scoring, hints, confirmation, persistence, and auditory-first behavior; do not duplicate their business rules in a second mixed-only engine.
4. Make review deterministic and based only on activities already shown in the current session:
   - eligible scored candidates are incorrectly answered, hinted, or skipped math/phonics questions;
   - eligible ASL candidates are skipped cards, never cards marked “incorrect”;
   - preserve first-occurrence order, de-duplicate by stable activity/question identity, and take up to the configured review length;
   - if there are fewer candidates than review slots, review only the available candidates and continue to the summary;
   - a fixed seed, fixed plan, and fixed learner actions must produce the same core sequence and review order.
5. Replaying a review item must retain its domain semantics. Math/phonics review answers create normal scored attempts and mastery updates. ASL review uses the existing **I made the sign** manual-confirmation path and persists only self-reported practice. Do not add aggregate “correct” or “accuracy” values that include ASL.
6. Add explicit segment-transition and break states rather than representing them as fake questions. At each configured break:
   - speak and display one short, child-friendly break message;
   - request only named `RobotBehavior` values through `RobotPort`;
   - wait for an explicit **Ready to continue** action;
   - keep answer, microphone, and ASL-confirmation actions disabled while on the break and while Reachy is speaking;
   - make repeated/double continue requests idempotent so they cannot skip a segment.
7. Add named celebration behavior at core-segment completion and at final session completion. Keep raw motor coordinates, timing curves, and SDK-specific motion outside the lesson engine. Do not expand the robot behavior vocabulary unless a genuinely distinct child-facing behavior is required and every adapter/test is updated.
8. Preserve the auditory-first event contract throughout the mixed session. Prompts, hints, feedback, segment transitions, breaks, review introductions, and the final summary must come from revisioned lesson events sent to speech output and mirrored visually. Polling must not repeat speech, and listening/confirmation must not become available until the corresponding spoken event is finished.
9. Produce one structured mixed-session summary containing at least:
   - planned and completed item counts per segment;
   - math attempts and correct attempts;
   - phonics attempts and correct attempts;
   - ASL manual/self-reported practice count and ASL skip count;
   - review candidates offered and review items completed, separated by scored versus self-reported semantics;
   - whether the session completed normally or stopped early.
10. Persist enough stable mixed-session plan/progress/summary data for the parent console to reconstruct a completed session after restart. Use an additive migration that keeps an existing database from the current `main` revision usable. Do not overload `attempts`, `correct_attempts`, or mastery with ASL completion data.
11. Update the child UI:
   - add a clear mixed-adventure choice;
   - show the current segment and progress in child-friendly language;
   - render the correct existing controls for the active domain;
   - show spoken transition/break screens and a large **Ready to continue** control;
   - show a final summary that celebrates effort without exposing developer-oriented scores to a four-year-old;
   - keep the layout usable at laptop widths and narrow/mobile widths without hiding the primary action below a large empty region.
12. Update the parent/developer console to start a mixed session with the default plan, inspect the resolved plan/current segment/review queue, continue a break, stop early, and view the structured cross-domain summary. Clearly separate scored math/phonics data from manual ASL practice.
13. Add or update tests for:
   - plan validation, bounds, defaults, and API compatibility;
   - exact segment order and configured lengths;
   - deterministic core and review ordering for a fixed seed and action sequence;
   - review candidate eligibility, stable de-duplication, and short/empty queues;
   - transition and break state validity plus idempotent continue behavior;
   - speech/display revision synchronization and action gating at transitions/breaks;
   - correct UI controls when the active mixed segment changes domain;
   - math/phonics scored persistence and mastery behavior;
   - ASL manual/self-reported persistence with no correctness or mastery claim;
   - complete and early-stop summary calculation/persistence;
   - clean-start and existing-database initialization;
   - standalone math, phonics, and ASL regression behavior.
14. Update `README.md` with the mixed-session learner and parent flow. Mark milestone 4 complete in `TODO.md` only after every acceptance check passes.

## Design guidance

- Prefer a small mixed-session coordinator/plan layered over the existing domain contracts. Avoid one large conditional method that reimplements all three lesson types.
- Give segment, activity, and review entries stable explicit identities. Do not infer identity from display text.
- Define segment and break transitions in the state machine, including invalid-action behavior, before wiring UI controls.
- Keep review within the current session. Do not build spaced repetition, historical recommendation logic, or a new mastery algorithm.
- Preserve single-process operation, SQLite persistence, and offline deterministic curriculum behavior.
- Use explicit categories such as `scored_attempt` and `self_reported_practice` in summaries. A total activity count may combine them, but a correctness rate must not.
- Stopping a mixed session at any point must close it once, persist a truthful partial summary, and leave no pending microphone/confirmation action.

## Non-goals

- New curriculum content, scoring rules, ASL assets, or automatic ASL/camera grading.
- Learner profiles, mastery charts, curriculum editing UI, data export, or multi-child support.
- Voice selection, speech-rate tuning, pause/resume/interrupt redesign, or physical Reachy audio.
- ESP32 display implementation, camera simulation, or hardware disconnect/recovery work.
- LLM-generated lesson plans, questions, review selection, scoring, summaries, or motor control.
- Changes to the Hailo/Whisper backends or Reachy MuJoCo integration beyond preserving their current boundaries.

## Acceptance checks

- `uv run pytest` passes, including all new tests.
- `uv run python -m compileall -q src tests` passes.
- A clean-start database initializes and persists a completed mixed summary correctly.
- An existing database from the current `main` revision remains usable after initialization/migration.
- Manual browser review demonstrates: choose Mixed, finish configured math and phonics items, take a scheduled break, continue once, complete/skip ASL items, enter deterministic review, finish, and inspect the complete parent summary.
- A second manual run stops early from a break or active segment and produces one truthful partial summary.
- Confirmation/answer controls are disabled while Reachy speaks and while a break awaits continuation; no microphone recording overlaps speech.
- Standalone math, phonics, and ASL still start, advance, persist, speak, and summarize correctly.
- Browser console shows no errors at desktop and narrow viewport widths.
- No generated database, downloaded scratch file, `.env`, model binary, or unlicensed asset is committed.

## Handoff

Commit the completed bounded scope on your working branch. Return:

- concise implementation summary;
- resolved default plan and review-selection semantics;
- schema/API/state-machine decisions;
- tests and manual checks run with results;
- known limitations or follow-up risks;
- commit hash;
- files changed.

Do not start milestone 5 or broaden the scope without approval.
