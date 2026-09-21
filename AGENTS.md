# Working agreements

- Keep curriculum generation and scoring deterministic and independent from any LLM.
- Lesson code requests named robot behaviors only; raw motion targets belong in robot adapters.
- The default application must run without Reachy hardware, the Reachy SDK, or MuJoCo.
- Preserve the port/adapter boundaries for robot, speech, display, and ASL recognition.
- Keep V0 single-process and SQLite-backed.
- Treat lessons as auditory-first: speak prompts and feedback before mirroring them on child displays.
- Keep spoken and displayed curriculum content sourced from the same deterministic lesson event.
- Keep STT behind `SpeechToTextPort`: `whisper.cpp` is the laptop/Pi CPU baseline and Hailo Whisper `base` targets the original 13 TOPS Hailo-8L Raspberry Pi AI Kit (bundle SKU `RSP-AI-C4-BLK-HFE`). Do not assume Hailo-8, Hailo-10H, or AI HAT+ 2 capabilities.
- Target the child-display emulator and future firmware at the touch-enabled Waveshare `ESP32-S3-Touch-LCD-4`, SKU `28154`, with a 480×480 display, five-point capacitive touch, 16 MB flash, and 8 MB PSRAM. See `docs/hardware-targets.md`.
- Never allow an STT backend to score curriculum answers; it returns a transcript for confirmation and deterministic scoring.
- Add or update tests for deterministic curriculum, state transitions, and progress changes.
