# Agent prompt: deterministic phonics and spelling vertical slice

Work in the private `reachy-learning-buddy` repository. Implement milestone 2, **Phonics and spelling**, as a complete laptop/browser vertical slice.

Before editing, read `AGENTS.md`, `TODO.md`, `README.md`, and the existing lesson engine, math curriculum, progress database, child UI, and tests. Preserve existing user changes. Start from the current test baseline and report any pre-existing failure before changing code.

## Outcome

A learner can start a phonics lesson, hear and see deterministic age-appropriate questions, answer by confirmed local-STT transcript or typing, request progressively more specific hints, receive deterministic feedback, advance through questions, and have attempts/mastery persisted. Existing math behavior must continue to work.

## Required scope

1. Introduce the smallest useful shared question contract so `LessonSession` and `LessonEngine` are not typed or implemented exclusively around `MathQuestion`. Keep generation and scoring deterministic; do not introduce an LLM.
2. Add a seeded phonics/spelling generator with stable question IDs and these skill families:
   - letter recognition;
   - letter sounds;
   - beginning sounds;
   - CVC word spelling, including at least CAT, DOG, and SUN.
3. Give questions explicit accepted-answer aliases where speech recognition reasonably produces multiple forms. Normalize case and harmless surrounding whitespace/punctuation deterministically. Do not use fuzzy, semantic, or model-based grading.
4. Store progressive hints on or with each question. Repeated hint requests must advance through a finite ordered sequence and stop at the final hint without crashing. Reset hint position for each new question.
5. Extend session start so the API can select `math` or `phonics`, while keeping `math` as the backward-compatible default. Persist the selected lesson type and stable phonics skill identifiers.
6. Update the child experience so a learner can choose a phonics lesson. Render letters, simple words, and any child-friendly visual metadata without breaking existing math visuals. Do not leave the answer input permanently numeric in phonics mode.
7. Preserve the auditory-first contract: the exact deterministic prompt, hint, and feedback event spoken by `SpeechOutputPort` is the event mirrored on screen. The microphone must remain unavailable while Reachy is speaking. Keep transcript confirmation and typed fallback unchanged.
8. Add or update tests for:
   - repeatability with a fixed seed;
   - coverage of every required phonics skill family;
   - accepted and rejected answers for letter sounds, beginning sounds, and CVC words;
   - progressive-hint ordering and reset behavior;
   - phonics session state transitions;
   - SQLite attempt/mastery persistence under phonics skills;
   - API/UI selection of phonics while math remains backward compatible;
   - spoken and displayed content staying sourced from the same lesson event.
9. Update `README.md` with the new learner flow and mark milestone 2 complete in `TODO.md` only after all acceptance criteria pass.

## Design guidance

- Prefer a small protocol/base type implemented by both math and phonics questions over a large curriculum framework.
- Keep curriculum content in `src/reachy_learning/curriculum/phonics/`.
- Use a compact, reviewed content bank rather than generating arbitrary English words.
- Choose prompts and hints understandable by a four-year-old. Keep sentences short and vocal-first.
- Preserve adapter boundaries for robot, speech, STT, display, and ASL.
- Keep the application single-process and SQLite-backed.
- Maintain the rule that STT only returns a transcript; curriculum code alone decides correctness.

## Non-goals

- Mixed-domain sessions or automatic math → phonics sequencing.
- ASL content or camera grading.
- Learner-profile management or parent charts.
- A new TTS engine, automatic turn-taking, or physical Reachy audio.
- ESP32 display implementation.
- LLM-generated questions, hints, feedback, or scoring.

## Acceptance checks

- `uv run pytest` passes, including all newly added tests.
- `uv run python -m compileall -q src tests` passes.
- A manual browser check demonstrates: choose phonics, hear/see a question, request successive hints, submit a typed answer, and confirm the microphone/transcript path remains available.
- Existing math flow still starts and scores correctly.
- No recording, model binary, database, `.env`, or other generated/private artifact is committed.

## Handoff

Commit the completed bounded scope on your working branch. Return:

- concise implementation summary;
- tests and manual checks run with results;
- important design decisions;
- known limitations or follow-up risks;
- commit hash;
- files changed.

Do not start milestone 3 or broaden the scope without approval.
