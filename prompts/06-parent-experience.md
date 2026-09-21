# Agent prompt: local parent experience vertical slice

Work in the private `reachy-learning-buddy` repository. Implement milestone 6, **Parent experience**, as a complete local laptop/browser vertical slice.

Before editing, read `AGENTS.md`, `TODO.md`, `README.md`, the progress schema and migrations, lesson/session models, math/phonics attempt persistence, ASL practice persistence, mixed-session summaries, presentation lifecycle, child and parent UIs, APIs, and all tests. Preserve existing user changes. Start from the current test baseline and report any pre-existing failure before changing code.

## Outcome

A parent can create and select local learner profiles, see trustworthy progress and session history for one learner at a time, configure that learner's existing lesson defaults, and download a documented portable export. The child view automatically uses the active learner. Everything remains local; no child data is transmitted to a cloud service.

## Required scope

1. Turn the existing `learners` records into a small explicit learner-profile model without collecting unnecessary personal data. A profile needs a stable internal identity, unique stable slug, parent-chosen display nickname, created/updated timestamps, and active/archived status. Do not collect legal name, birth date, email, address, photo, school, medical information, or free-form notes.
2. Add parent flows to list, create, rename, select as active, and archive profiles. Archive must preserve all history and must not be exposed as hard deletion. Prevent duplicate/blank/unsafe names, escape all user-controlled values, and provide a deterministic collision-safe slug policy.
3. Maintain exactly one active non-archived learner for this single-household local installation:
   - upgrade the existing `demo-child` learner into a usable profile without losing data;
   - use the active learner when the child starts a session without an explicit developer override;
   - preserve backward-compatible explicit learner selection for tests/developer API use;
   - reject active-profile changes or archival while a session is active instead of silently reassigning the session;
   - require a replacement before archiving the active profile.
4. Keep all reads and summaries strictly scoped to the selected learner. A profile must never display another learner's attempts, ASL practice, mastery, session summaries, or export records, even if a stale browser request completes after profile selection changes.
5. Add a normalized parent dashboard query/model that combines existing standalone and mixed history without changing their scoring semantics. Each session row/detail must include stable session ID, lesson type, start/end timestamps, completion status, scored attempts/correct attempts by domain, manual ASL practice/skips, and mixed segment/review information when applicable. Clearly label an unfinished or stopped-early session.
6. Show useful progress without presenting ASL as scored:
   - current math/phonics mastery by stable skill and domain;
   - a chronological scored-attempt history with correct/incorrect/skip context where available;
   - a separate chronological ASL manual-practice history;
   - current mastery as an accessible bar/chart plus a table/text equivalent;
   - session-history filters for lesson type and a bounded recent/all range;
   - no combined accuracy denominator containing ASL practice.
7. Keep charting lightweight and offline. Prefer semantic HTML plus local SVG/CSS over adding a large chart dependency. Charts must have labels, keyboard-accessible controls, sufficient contrast, and an equivalent data table so the information is not visual-only.
8. Add per-learner curriculum configuration for knobs the product already supports:
   - enabled lesson choices among math, phonics, ASL, and mixed;
   - default child lesson choice;
   - default mixed math/phonics/ASL/review lengths;
   - scheduled mixed breaks using the existing segment names;
   - use the existing deterministic internal seed rather than exposing randomness as a parent concept.
9. Validate curriculum configuration server-side with the same bounds and ordering rules used by `MixedLessonPlan`. The default lesson must remain enabled, at least one lesson must be enabled, and archived profiles cannot be configured. Do not add new questions, difficulty levels, mastery rules, lesson-generation logic, or ASL grading.
10. Apply curriculum configuration to the child experience:
   - show only enabled lesson choices;
   - clearly identify the active learner by nickname without exposing developer identifiers;
   - use the configured mixed plan when the child starts Mixed;
   - preserve `math` as the API lesson default when neither an active-profile preference nor an explicit request changes it;
   - safely handle a configuration/profile change observed while the child page is open.
11. Add a versioned, documented export for exactly one selected learner. Produce a ZIP using standard-library tooling containing at least:
   - `manifest.json` with schema version, export timestamp, application version, learner profile, and file descriptions;
   - `curriculum.json`;
   - `sessions.csv`;
   - `attempts.csv`;
   - `asl_practice.csv`;
   - `skill_progress.csv`.
12. Make exports deterministic in column order and record ordering, use UTF-8 and ISO-8601 timestamps, represent booleans consistently, and harden text cells against spreadsheet-formula injection. Do not include other learners, raw SQLite files, environment values, filesystem paths, browser client IDs, internal presentation/event logs, audio, or model files. Export generation and download remain local and read-only.
13. Update the parent UI into a coherent responsive portal with:
   - profile selector and profile-management panel;
   - overview/mastery section;
   - session history and session detail;
   - separate ASL practice labeling;
   - curriculum settings with save/error/success states;
   - explicit **Export learner data** action;
   - existing live developer controls retained in a clearly labeled diagnostics section rather than mixed with normal parent tasks.
14. Make async parent UI rendering selection-safe. Use a request generation/profile ID check or cancellation so a slower response for learner A cannot overwrite the screen after the parent selects learner B. Disable duplicate submissions while create/save/archive/export actions are in progress.
15. Add additive SQLite migrations that preserve every database created by the current `main`. Use transactions for profile activation, archive/replacement, curriculum writes, and export snapshot reads where consistency matters. Keep the app single-process and SQLite-backed.
16. Add or update tests for:
   - profile creation, normalization, slug collision, rename, activation, archive safeguards, and persistence after restart;
   - current `demo-child` migration/backward compatibility;
   - active-session profile-switch/archive rejection;
   - strict cross-learner isolation in dashboard queries, session detail, curriculum, and export;
   - normalized standalone math, phonics, ASL, completed mixed, and stopped-early summaries;
   - mastery/attempt history and separate manual ASL history semantics;
   - curriculum defaults, validation, persistence, and child-lesson application;
   - profile/configuration request-race protection in the browser UI;
   - accessible chart/table content and responsive layout at 1280×720 and 390×844;
   - export ZIP filenames, manifest/schema version, columns, ordering, Unicode, CSV-injection hardening, and absence of another learner's data;
   - clean-start and current-main database migration;
   - math, phonics, ASL, mixed, voice, microphone, and presentation regression behavior.
17. Update `README.md` with profile, dashboard, curriculum, privacy, and export behavior. Mark milestone 6 complete in `TODO.md` only after every acceptance check passes.

## Design guidance

- Prefer focused repository/query methods and typed dashboard/export models over building summaries by scraping the current engine snapshot.
- Reuse the existing `learners` identity and historical foreign keys; do not create a parallel learner universe.
- Treat a nickname as child data even though it is minimal. Keep it local, escape it in HTML, and include only the selected learner in exports.
- Preserve exact distinctions among `correct`, `incorrect`, `skipped`, and `self_reported`. Missing data should be `null`/blank with an explicit label, not silently converted to zero or correct.
- Current mastery bars and chronological activity history satisfy this milestone; do not invent predictive analytics or a new historical mastery algorithm.
- Archive is reversible at the data layer. Hard deletion and history erasure require a separately designed workflow and are not authorized here.
- The parent portal has no authentication in this local milestone. Keep the default host on loopback and document that it must not be exposed to an untrusted network.

## Non-goals

- Cloud accounts, login, OAuth, remote sync, analytics, telemetry, email, notifications, or sharing links.
- Hard deletion, right-to-erasure workflow, database import/restore, or editing historical attempts.
- New curriculum content, difficulty/adaptive recommendations, mastery-algorithm changes, or LLM-generated plans/summaries.
- Camera/ASL grading, child photos, video, or biometric data.
- Physical Reachy speaker/microphone changes, Hailo changes, MuJoCo changes, or ESP32 implementation.
- PDF reports, print styling, or third-party chart/dashboard frameworks.
- Multi-household roles, permissions, PIN codes, or production authentication.

## Acceptance checks

- `uv run pytest` passes, including real headless-browser parent-flow and export-download tests.
- `uv run python -m compileall -q src tests` passes.
- A current-main database migrates without losing learners, attempts, mastery, practice completions, or mixed summaries.
- Manual browser review creates two profiles, switches between them, records activity for each, and confirms that dashboard/history/config/export remain isolated.
- Attempting to switch/archive the active learner during a live session fails visibly and leaves the session attached to its original learner.
- Parent views correctly distinguish scored math/phonics results from manual ASL practice and stopped-early sessions.
- Curriculum settings survive restart and drive the active learner's child choices/default mixed plan.
- The downloaded ZIP opens successfully, matches the documented schema, contains only the selected learner, and safely represents a nickname beginning with `=`, `+`, `-`, or `@`.
- Parent controls, charts, tables, dialogs/forms, and diagnostics are usable at 1280×720 and 390×844 with no horizontal overflow or browser-console errors.
- Existing lesson, voice, microphone, presentation, persistence, and child UI flows remain green.
- No generated database, export ZIP, `.env`, child audio, model asset, or scratch file is committed.

## Handoff

Commit the completed bounded scope on your working branch. Return:

- concise implementation summary;
- profile identity/activation/archive decisions;
- dashboard/session-summary and ASL-separation decisions;
- curriculum schema and child-application behavior;
- export schema version, files, and CSV-safety approach;
- migration and cross-learner isolation evidence;
- tests and manual checks run with results;
- known limitations or follow-up risks;
- commit hash;
- files changed.

Do not start milestone 7 or broaden the scope without approval.
