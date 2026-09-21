from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from reachy_learning.curriculum.asl import ASLReferenceCard
from reachy_learning.curriculum.questions import Question

from .mixed import MixedSessionCoordinator


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(slots=True)
class LessonSession:
    session_id: int
    learner_id: int
    learner_slug: str
    lesson_type: str = "math"
    # The curriculum seed this session ran with; developer/parent data only.
    seed: int = 7
    started_at: str = field(default_factory=utc_now)
    question: Question | None = None
    asl_card: ASLReferenceCard | None = None
    asl_position: int = 0
    hint_position: int = 0
    lesson_event: dict[str, Any] | None = None
    submitted_answer: str | None = None
    latest_result: bool | None = None
    feedback: str | None = None
    last_attempt: dict[str, Any] | None = None
    last_practice: dict[str, Any] | None = None
    attempts: int = 0
    correct_attempts: int = 0
    practice_count: int = 0
    mixed: MixedSessionCoordinator | None = None
    mixed_summary: dict[str, Any] | None = None
    event_log: list[dict[str, Any]] = field(default_factory=list)

    def log(self, event: str, **details: Any) -> None:
        self.event_log.append({"at": utc_now(), "event": event, **details})
        self.event_log = self.event_log[-100:]
