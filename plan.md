# Reachy Learning Buddy plan

## Understanding

Build a Python/FastAPI learning coach that works fully in a browser with a mock robot first, while keeping explicit adapters for a future Reachy Mini, speech, display, and ASL recognition. Curriculum correctness and mastery updates are deterministic.

Lessons are auditory-first: Reachy speaks each prompt, hint, and feedback message, while the browser and future ESP32 child display mirror the same content visually. Browser speech synthesis is the hardware-free fallback; a physical Reachy speaker adapter will replace it later.

## Milestone 1

1. Start a math session for a learner.
2. Generate and show a deterministic early-math question.
3. Accept typed simulated speech.
4. Score the answer without an LLM.
5. Request a named success or encourage behavior.
6. persist the attempt and inspectable mastery score in SQLite.
7. Advance to the next math question.
8. Show child and parent/developer browser views.
9. Speak prompts, hints, feedback, and summaries through `SpeechOutputPort`.

## Assumptions

- Develop at the repository root available in the current workspace.
- Target Python 3.12; the current official Reachy Mini SDK supports Python 3.10-3.13.
- Default to `MockRobot`; the optional MuJoCo adapter connects through the official local daemon.
- Use port 8042 because the official Reachy app documentation uses that range for bundled Python web UIs, while the robot daemon owns port 8000.
- Use learner slug `demo-child` until learner management is added.

## Deferred after the vertical slice

- Phonics/spelling is the next bounded scope; see `prompts/02-phonics-spelling.md`.
- ASL and mixed lesson segments follow phonics; see `TODO.md`.
- Physical robot audio and Hailo deployment validation remain deferred.
- Automatic ASL hand-pose grading.
