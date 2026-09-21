from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Canonical lesson order: the mixed adventure runs math, phonics, geography, ASL.
LESSON_TYPES = ("math", "phonics", "geography", "asl", "mixed")


@dataclass(frozen=True, slots=True)
class SkillProgress:
    learner_slug: str
    skill: str
    attempts: int
    correct_attempts: int
    mastery_score: float
    last_practiced: str | None


@dataclass(frozen=True, slots=True)
class AttemptResult:
    attempt_id: int
    progress: SkillProgress


@dataclass(frozen=True, slots=True)
class PracticeCompletion:
    completion_id: int
    learner_slug: str
    session_id: int
    activity_id: str
    letter: str
    confirmation_method: str
    outcome: str
    practiced_at: str


@dataclass(frozen=True, slots=True)
class LearnerProfile:
    learner_id: int
    slug: str
    nickname: str
    created_at: str
    updated_at: str
    active: bool
    archived: bool

    def public_dict(self) -> dict[str, Any]:
        return {
            "id": self.learner_id,
            "slug": self.slug,
            "nickname": self.nickname,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "active": self.active,
            "archived": self.archived,
        }


@dataclass(frozen=True, slots=True)
class CurriculumConfiguration:
    enabled_lessons: tuple[str, ...] = LESSON_TYPES
    default_lesson: str = "math"
    math_items: int = 2
    phonics_items: int = 2
    asl_items: int = 2
    review_items: int = 3
    breaks_after: tuple[str, ...] = ("phonics",)
    # Geography: an optional mixed segment (0 keeps existing adventures
    # unchanged) and the spoken capital-naming skill, off by default.
    geography_items: int = 0
    geography_naming: bool = False
    updated_at: str | None = None

    def __post_init__(self) -> None:
        from reachy_learning.lessons.mixed import MixedLessonPlan

        enabled = self.enabled_lessons
        if isinstance(enabled, list):
            enabled = tuple(enabled)
            object.__setattr__(self, "enabled_lessons", enabled)
        if not enabled:
            raise ValueError("At least one lesson must be enabled")
        if len(set(enabled)) != len(enabled):
            raise ValueError("Enabled lessons cannot contain duplicates")
        unknown = [lesson for lesson in enabled if lesson not in LESSON_TYPES]
        if unknown:
            raise ValueError("Unknown enabled lesson(s): " + ", ".join(unknown))
        ordered = tuple(lesson for lesson in LESSON_TYPES if lesson in enabled)
        if enabled != ordered:
            raise ValueError("Enabled lessons must follow math, phonics, geography, ASL, mixed order")
        if self.default_lesson not in enabled:
            raise ValueError("The default lesson must be enabled")
        if isinstance(self.geography_naming, bool) is False:
            raise ValueError("geography_naming must be true or false")
        MixedLessonPlan(
            math_items=self.math_items,
            phonics_items=self.phonics_items,
            geography_items=self.geography_items,
            asl_items=self.asl_items,
            review_items=self.review_items,
            breaks_after=self.breaks_after,
        )

    def mixed_plan(self) -> Any:
        from reachy_learning.lessons.mixed import MixedLessonPlan

        return MixedLessonPlan(
            math_items=self.math_items,
            phonics_items=self.phonics_items,
            geography_items=self.geography_items,
            asl_items=self.asl_items,
            review_items=self.review_items,
            breaks_after=self.breaks_after,
        )

    def public_dict(self, *, include_seed: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "enabled_lessons": list(self.enabled_lessons),
            "default_lesson": self.default_lesson,
            "mixed": {
                "math_items": self.math_items,
                "phonics_items": self.phonics_items,
                "geography_items": self.geography_items,
                "asl_items": self.asl_items,
                "review_items": self.review_items,
                "breaks_after": list(self.breaks_after),
            },
            "geography": {"naming": self.geography_naming},
            "updated_at": self.updated_at,
        }
        if include_seed:
            result["mixed"]["seed"] = self.mixed_plan().seed
        return result
