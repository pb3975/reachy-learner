# Agent prompt: manual-confirmation ASL teaching vertical slice

Work in the private `reachy-learning-buddy` repository. Implement milestone 3, **ASL teaching**, as a complete laptop/browser vertical slice.

Before editing, read `AGENTS.md`, `TODO.md`, `README.md`, the shared question contract, lesson engine/state machine, progress database, child and parent UIs, existing ASL port/adapters, and all tests. Preserve existing user changes. Start from the current test baseline and report any pre-existing failure before changing code.

## Outcome

A learner can choose an ASL lesson, see an accurate A–Z fingerspelling reference card, hear a short instruction, imitate the handshape, and tap **I made the sign** to advance. The app records this only as self-reported practice completion. It must never claim that the sign was correct and must not perform automatic camera grading.

## Required scope

1. Add a reviewed A–Z ASL fingerspelling content manifest with exactly one entry per English letter. Each entry needs a stable ID, display letter, local reference asset, concise child-facing instruction, useful alt text, and any movement metadata.
2. Treat **J** and **Z** explicitly as moving fingerspelled letters. Their cards must include a clear movement cue or motion-aware asset; do not present them as static handshapes equivalent to the other letters.
3. Use accurate, locally bundled reference assets so lessons work offline. Do not invent handshapes. Record the asset source, author, license, source URL, retrieval date, and any modifications in an adjacent provenance document. Only use assets whose license permits repository redistribution. Prefer a Deaf-education or otherwise authoritative reference for correctness, and independently preserve license evidence. Relevant starting references include:
   - NIDCD's explanation that each fingerspelled letter corresponds to a distinct handshape: https://www.nidcd.nih.gov/health/american-sign-language
   - Gallaudet/Clerc Center ASL and fingerspelling standards: https://clerccenter.gallaudet.edu/resources/asl-content-standards/
   - public-domain ASL alphabet artwork may be evaluated from Wikimedia Commons, but its mapping and provenance must be reviewed rather than trusted blindly.
4. Integrate the existing `ASLRecognizer` boundary and `ManualConfirmationRecognizer`. Add the smallest API/engine path needed for the browser's **I made the sign** action. A confirmation must be single-use and must not be accepted when no ASL card is awaiting confirmation.
5. Extend lesson selection to `asl` without changing `math` as the API default or regressing phonics. An ASL session should advance deterministically through the reference-card sequence and expose its current card in a clear snapshot shape.
6. Keep ASL teaching separate from answer scoring:
   - do not call `Question.is_correct` for a manual ASL confirmation;
   - do not create a `correct=true` attempt;
   - do not increase correctness-based mastery;
   - label persisted/UI outcomes as `self_reported`, `practiced`, or `completed`, never `correct`, `verified`, or `recognized`.
7. Add minimal SQLite persistence for ASL practice completion. Store learner, session, stable card/activity ID, letter, confirmation method (`manual`), and timestamp. Make repeated/double confirmation unable to create duplicate completion for the same displayed card.
8. Update the child UI:
   - add an ASL lesson choice;
   - display a large, legible reference card and letter;
   - speak the instruction before enabling **I made the sign**;
   - keep the confirmation disabled while Reachy is speaking;
   - hide or disable the STT/typed-answer controls for ASL cards;
   - retain repeat and skip controls with clear behavior;
   - use language understandable by a four-year-old.
9. Update the parent/developer console to start an ASL session and distinguish manual practice completions from scored attempts/mastery.
10. Add or update tests for:
    - complete, unique A–Z manifest coverage;
    - existence of every local asset and required provenance metadata;
    - explicit movement treatment for J and Z;
    - deterministic card ordering;
    - manual confirmation being single-use;
    - rejection outside an awaiting ASL state;
    - advancement and reset behavior;
    - persisted records being manual/self-reported and never correctness claims;
    - no mastery increase from ASL confirmation;
    - speech/display event synchronization;
    - child UI control visibility/gating;
    - math and phonics regression behavior.
11. Update `README.md` with the ASL learner flow. Mark milestone 3 complete in `TODO.md` only after every acceptance check passes.

## Design guidance

- This is teaching and practice tracking, not recognition. Preserve that distinction in types, database names, API fields, UI copy, tests, and summaries.
- Prefer a small `ASLReferenceCard`/manifest and an explicit ASL confirmation engine method over forcing cards through scored-question semantics.
- Keep content and assets offline and deterministic.
- Use a consistent signer/viewer perspective and document it so cards are not accidentally mirrored.
- Preserve the auditory-first event contract and named robot behaviors.
- Keep the application single-process and SQLite-backed.
- Design the persisted completion shape so mixed-session summaries can consume it later, without implementing mixed lessons now.

## Non-goals

- Camera access, MediaPipe, hand landmarks, pose estimation, or automatic sign grading.
- Claims that the learner's handshape was correct.
- Words, phrases, ASL grammar, or signs beyond A–Z fingerspelling reference cards.
- Mixed-domain sessions or automatic math → phonics → ASL sequencing.
- Learner-profile management, parent charts, or data export.
- New TTS, physical Reachy audio, or ESP32 implementation.
- LLM-generated ASL instructions, content, or evaluation.

## Acceptance checks

- `uv run pytest` passes, including all new tests.
- `uv run python -m compileall -q src tests` passes.
- A clean-start database initializes and records manual ASL practice correctly.
- An existing database from the current `main` revision remains usable after initialization/migration.
- Manual browser review demonstrates: choose ASL, hear and see the first card, observe confirmation disabled during speech, repeat the instruction, tap **I made the sign**, advance exactly once, skip, and inspect the completion in the parent console.
- Math and phonics still start, hint, answer, persist, and speak correctly.
- Browser console shows no errors.
- No camera permission is requested.
- No generated database, downloaded scratch file, `.env`, model binary, or unlicensed asset is committed.

## Handoff

Commit the completed bounded scope on your working branch. Return:

- concise implementation summary;
- tests and manual checks run with results;
- asset sources/licenses and how correctness was reviewed;
- schema/API decisions around self-reported completion;
- known limitations or follow-up risks;
- commit hash;
- files changed.

Do not start milestone 4 or broaden the scope without approval.
