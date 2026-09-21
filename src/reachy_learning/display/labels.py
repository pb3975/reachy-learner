"""Canonical learner-facing labels shared by every visual surface.

The child page, the ESP32 emulator, and the native ESP32 firmware all show the
same short labels for the same protocol concepts. This module is the single
source: the browser surfaces load it at runtime through the local API, the
firmware string tables are checked against it by tests, and the protocol
document lists it. Every button label is at most `MAX_LABEL_LENGTH`
characters so it fits the firmware's fixed-size touch controls, and no label
contains markup, URLs, paths, identifiers, or learner data.
"""
from __future__ import annotations

from typing import Any

from .protocol import DeviceAction, DeviceLifecycle, FrameKind


MAX_LABEL_LENGTH = 24
MAX_DETAIL_LENGTH = 64

# Touch/button labels. `continue` says "Ready" because the spoken transition,
# break, and review prompts all end with "Tap Ready".
ACTION_LABELS: dict[DeviceAction, str] = {
    DeviceAction.CHOOSE_LESSON: "Choose a lesson",
    DeviceAction.REPEAT: "Hear it again",
    DeviceAction.HINT: "Give me a hint",
    DeviceAction.SKIP: "Skip this one",
    DeviceAction.CONTINUE: "Ready",
    DeviceAction.CONFIRM_ASL: "I made the sign",
    DeviceAction.STOP: "Stop",
}

# Lesson choices and the matching mixed-session segment names. The spoken
# transitions say "number games", "letter sounds", "map games", and "hand
# letters". The order is the canonical lesson order (progress.models.LESSON_TYPES).
LESSON_LABELS: dict[str, str] = {
    "math": "Number games",
    "phonics": "Letter sounds",
    "geography": "Map games",
    "asl": "Hand letters",
    "mixed": "Mixed adventure",
}

SEGMENT_LABELS: dict[str, str] = {
    "math": LESSON_LABELS["math"],
    "phonics": LESSON_LABELS["phonics"],
    "geography": LESSON_LABELS["geography"],
    "asl": LESSON_LABELS["asl"],
    "review": "Review time",
}

# Short screen titles per frame kind.
FRAME_KIND_TITLES: dict[FrameKind, str] = {
    FrameKind.LESSON_CHOICE: "Choose a lesson",
    FrameKind.QUESTION: "Your question",
    FrameKind.HINT_FEEDBACK: "A helpful hint",
    FrameKind.ASL_REFERENCE_CARD: "Make this sign",
    FrameKind.SEGMENT_TRANSITION: "Next adventure",
    FrameKind.BREAK: "Wiggle break",
    FrameKind.REVIEW: "Review time",
    FrameKind.SESSION_SUMMARY: "Great work!",
    FrameKind.INTERRUPTED_ERROR: "Let's pause",
}

# One-line status per presentation lifecycle.
LIFECYCLE_STATUS: dict[DeviceLifecycle, str] = {
    DeviceLifecycle.IDLE: "Waiting to start",
    DeviceLifecycle.QUEUED: "Getting ready",
    DeviceLifecycle.SPEAKING: "Reachy is speaking",
    DeviceLifecycle.PAUSED: "Paused",
    DeviceLifecycle.COMPLETED: "Your turn",
    DeviceLifecycle.INTERRUPTED: "Stopped",
    DeviceLifecycle.ERROR: "Needs a grown-up",
}

# Full-screen overlays. Keys are shared by the emulator and the firmware; the
# firmware appends a short diagnostic code to the detail where one exists.
OVERLAY_MESSAGES: dict[str, tuple[str, str]] = {
    "connecting": ("Connecting", "Looking for the lesson."),
    "reconnecting": ("Reconnecting", "The lesson is safe. Please wait."),
    "offline": ("Offline", "The lesson is safe. Please wait."),
    "timed_out": ("Connection timed out", "The lesson is safe. Please wait."),
    "setup": ("USB setup", "Ask a grown-up to finish setup."),
    "needs_attention": ("Let's get help", "Ask a grown-up to check Reachy."),
    "paused": ("Paused", "Reachy will continue soon."),
    "stopped": ("Let's pause", "Reachy stopped talking."),
}


def _check(value: str, limit: int) -> str:
    if not value.strip() or value != value.strip():
        raise ValueError("Labels cannot be empty or padded")
    if len(value) > limit:
        raise ValueError(f"Label exceeds {limit} characters: {value!r}")
    if any(char in value for char in "<>\n\r\t") or "://" in value:
        raise ValueError(f"Label contains unsafe characters: {value!r}")
    return value


def validate_labels() -> None:
    """Fail fast on any label that would not fit or would be unsafe."""
    for table in (ACTION_LABELS, LESSON_LABELS, SEGMENT_LABELS, FRAME_KIND_TITLES, LIFECYCLE_STATUS):
        for value in table.values():
            _check(value, MAX_LABEL_LENGTH)
    for title, detail in OVERLAY_MESSAGES.values():
        _check(title, MAX_LABEL_LENGTH)
        _check(detail, MAX_DETAIL_LENGTH)
    if set(ACTION_LABELS) != set(DeviceAction):
        raise ValueError("Every DeviceAction needs a label")
    if set(FRAME_KIND_TITLES) != set(FrameKind):
        raise ValueError("Every FrameKind needs a title")
    if set(LIFECYCLE_STATUS) != set(DeviceLifecycle):
        raise ValueError("Every DeviceLifecycle needs a status")
    if tuple(LESSON_LABELS) != ("math", "phonics", "geography", "asl", "mixed"):
        raise ValueError("Lesson labels must cover exactly the five lesson IDs in canonical order")


validate_labels()


def label_catalog() -> dict[str, Any]:
    """JSON-safe catalog served to the child page and the emulator."""
    return {
        "max_label_length": MAX_LABEL_LENGTH,
        "actions": {action.value: label for action, label in ACTION_LABELS.items()},
        "lessons": dict(LESSON_LABELS),
        "segments": dict(SEGMENT_LABELS),
        "frame_kinds": {kind.value: title for kind, title in FRAME_KIND_TITLES.items()},
        "lifecycles": {lifecycle.value: status for lifecycle, status in LIFECYCLE_STATUS.items()},
        "overlays": {key: {"title": title, "detail": detail} for key, (title, detail) in OVERLAY_MESSAGES.items()},
    }
