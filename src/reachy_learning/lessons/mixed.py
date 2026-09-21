from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from reachy_learning.curriculum.asl import ASLReferenceCard
from reachy_learning.curriculum.questions import Question
from reachy_learning.seeds import MAX_SEED


# Geography sits between phonics and ASL and is optional: a length of zero
# (the default) skips the segment, so existing adventures are unchanged.
CORE_SEGMENTS = ("math", "phonics", "geography", "asl")
OPTIONAL_SEGMENTS = ("geography",)
REVIEW_SEGMENT = "review"
SCORED_DOMAINS = ("math", "phonics", "geography")
MAX_CORE_ITEMS_PER_SEGMENT = 10
MAX_REVIEW_ITEMS = 10


def _validated_integer(
    name: str, value: object, *, minimum: int, maximum: int
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


@dataclass(frozen=True, slots=True)
class MixedLessonPlan:
    """A small, fully resolved and validated mixed-adventure plan."""

    math_items: int = 2
    phonics_items: int = 2
    asl_items: int = 2
    review_items: int = 3
    # None means "use the session seed"; an explicit value pins the plan so the
    # same adventure repeats question for question.
    seed: int | None = None
    breaks_after: tuple[str, ...] = ("phonics",)
    geography_items: int = 0

    def __post_init__(self) -> None:
        for name in ("math_items", "phonics_items", "asl_items"):
            _validated_integer(
                name,
                getattr(self, name),
                minimum=1,
                maximum=MAX_CORE_ITEMS_PER_SEGMENT,
            )
        _validated_integer(
            "geography_items", self.geography_items, minimum=0, maximum=MAX_CORE_ITEMS_PER_SEGMENT
        )
        _validated_integer(
            "review_items", self.review_items, minimum=0, maximum=MAX_REVIEW_ITEMS
        )
        if self.seed is not None:
            _validated_integer("seed", self.seed, minimum=0, maximum=MAX_SEED)

        breaks = self.breaks_after
        if isinstance(breaks, list):
            breaks = tuple(breaks)
            object.__setattr__(self, "breaks_after", breaks)
        if not isinstance(breaks, tuple) or any(
            not isinstance(segment, str) for segment in breaks
        ):
            raise ValueError("breaks_after must be a list or tuple of segment names")
        unknown = [segment for segment in breaks if segment not in CORE_SEGMENTS]
        if unknown:
            raise ValueError(
                "breaks_after contains unknown segment(s): " + ", ".join(unknown)
            )
        if len(set(breaks)) != len(breaks):
            raise ValueError("breaks_after cannot contain duplicate segments")
        ordered = tuple(segment for segment in CORE_SEGMENTS if segment in breaks)
        if breaks != ordered:
            raise ValueError("breaks_after must follow math, phonics, geography, ASL order")
        skipped = [segment for segment in breaks if self.length_for(segment) == 0]
        if skipped:
            raise ValueError("breaks_after cannot name a segment with no items: " + ", ".join(skipped))

    @classmethod
    def from_mapping(cls, values: Mapping[str, Any] | None) -> MixedLessonPlan:
        if values is None:
            return cls()
        allowed = {
            "math_items",
            "phonics_items",
            "geography_items",
            "asl_items",
            "review_items",
            "seed",
            "breaks_after",
        }
        unknown = sorted(set(values) - allowed)
        if unknown:
            raise ValueError("Unknown mixed plan field(s): " + ", ".join(unknown))
        return cls(**dict(values))

    def length_for(self, segment: str) -> int:
        lengths = {
            "math": self.math_items,
            "phonics": self.phonics_items,
            "geography": self.geography_items,
            "asl": self.asl_items,
            "review": self.review_items,
        }
        try:
            return lengths[segment]
        except KeyError as exc:
            raise ValueError(f"Unknown mixed segment: {segment}") from exc

    def active_segments(self) -> tuple[str, ...]:
        """The core segments this plan actually runs, in order."""
        return tuple(segment for segment in CORE_SEGMENTS if self.length_for(segment) > 0)

    def segment_after(self, segment: str) -> str:
        """The next core segment with items after `segment`, else the review."""
        active = self.active_segments()
        position = active.index(segment) if segment in active else -1
        remaining = active[position + 1:] if position >= 0 else ()
        return remaining[0] if remaining else REVIEW_SEGMENT

    def public_dict(self) -> dict[str, Any]:
        return {
            "math_items": self.math_items,
            "phonics_items": self.phonics_items,
            "geography_items": self.geography_items,
            "asl_items": self.asl_items,
            "review_items": self.review_items,
            "seed": self.seed,
            "breaks_after": list(self.breaks_after),
            "segment_lengths": {
                segment: self.length_for(segment)
                for segment in (*CORE_SEGMENTS, REVIEW_SEGMENT)
            },
        }


@dataclass(slots=True)
class MixedActivityRecord:
    identity: str
    domain: str
    source_id: str
    item: Question | ASLReferenceCard
    first_occurrence: int
    hinted: bool = False
    incorrect: bool = False
    skipped: bool = False

    @property
    def semantics(self) -> str:
        return "scored_attempt" if self.domain in SCORED_DOMAINS else "self_reported_practice"

    @property
    def eligible_for_review(self) -> bool:
        if self.domain in SCORED_DOMAINS:
            return self.incorrect or self.hinted or self.skipped
        return self.domain == "asl" and self.skipped

    def public_dict(self) -> dict[str, Any]:
        reasons = [
            reason
            for reason, included in (
                ("incorrect", self.incorrect),
                ("hinted", self.hinted),
                ("skipped", self.skipped),
            )
            if included
        ]
        return {
            "identity": self.identity,
            "domain": self.domain,
            "source_id": self.source_id,
            "semantics": self.semantics,
            "reasons": reasons,
        }


@dataclass(slots=True)
class MixedSessionCoordinator:
    plan: MixedLessonPlan
    current_segment: str | None = None
    pending_segment: str | None = "math"
    completed: dict[str, int] = field(
        default_factory=lambda: {segment: 0 for segment in (*CORE_SEGMENTS, REVIEW_SEGMENT)}
    )
    records: list[MixedActivityRecord] = field(default_factory=list)
    review_queue: list[MixedActivityRecord] = field(default_factory=list)
    review_position: int = 0
    math_attempts: int = 0
    math_correct_attempts: int = 0
    phonics_attempts: int = 0
    phonics_correct_attempts: int = 0
    geography_attempts: int = 0
    geography_correct_attempts: int = 0
    asl_practice_count: int = 0
    asl_skip_count: int = 0
    review_scored_completed: int = 0
    review_self_reported_completed: int = 0
    review_scored_skipped: int = 0
    review_asl_skipped: int = 0
    breaks_completed: list[str] = field(default_factory=list)

    @staticmethod
    def identity_for(domain: str, source_id: str) -> str:
        return f"{domain}:{source_id}"

    def record_scored(self, domain: str, correct: bool) -> None:
        if domain not in SCORED_DOMAINS:
            raise ValueError(f"Not a scored domain: {domain}")
        setattr(self, f"{domain}_attempts", getattr(self, f"{domain}_attempts") + 1)
        setattr(self, f"{domain}_correct_attempts", getattr(self, f"{domain}_correct_attempts") + int(correct))

    def scored_counts(self) -> dict[str, dict[str, int]]:
        return {
            domain: {
                "attempts": getattr(self, f"{domain}_attempts"),
                "correct_attempts": getattr(self, f"{domain}_correct_attempts"),
            }
            for domain in SCORED_DOMAINS
        }

    def record_shown(
        self, domain: str, item: Question | ASLReferenceCard
    ) -> MixedActivityRecord:
        source_id = (
            item.activity_id if isinstance(item, ASLReferenceCard) else item.question_id
        )
        identity = self.identity_for(domain, source_id)
        for record in self.records:
            if record.identity == identity:
                return record
        record = MixedActivityRecord(
            identity=identity,
            domain=domain,
            source_id=source_id,
            item=item,
            first_occurrence=len(self.records),
        )
        self.records.append(record)
        return record

    def find_record(self, domain: str, source_id: str) -> MixedActivityRecord:
        identity = self.identity_for(domain, source_id)
        for record in self.records:
            if record.identity == identity:
                return record
        raise RuntimeError(f"Mixed activity was not recorded: {identity}")

    def prepare_review(self) -> None:
        # records is first-occurrence ordered and record_shown de-duplicates identities.
        self.review_queue = [
            record for record in self.records if record.eligible_for_review
        ][: self.plan.review_items]
        self.review_position = 0

    def active_review_record(self) -> MixedActivityRecord | None:
        if self.review_position >= len(self.review_queue):
            return None
        return self.review_queue[self.review_position]

    def planned_counts(self) -> dict[str, int]:
        return {
            segment: self.plan.length_for(segment)
            for segment in (*CORE_SEGMENTS, REVIEW_SEGMENT)
        }

    def public_progress(self) -> dict[str, Any]:
        planned = self.planned_counts()
        return {
            "current_segment": self.current_segment,
            "next_segment": self.pending_segment,
            "planned": planned,
            "completed": dict(self.completed),
            "current": {
                "completed": self.completed.get(self.current_segment or "", 0),
                "planned": (
                    len(self.review_queue)
                    if self.current_segment == REVIEW_SEGMENT
                    else planned.get(self.current_segment or "", 0)
                ),
            },
            "breaks_completed": list(self.breaks_completed),
        }

    def persisted_progress(self) -> dict[str, Any]:
        return {
            **self.public_progress(),
            "shown_activities": [record.public_dict() for record in self.records],
            "review_queue": [record.public_dict() for record in self.review_queue],
            "review_position": self.review_position,
            "domain_counts": {
                **self.scored_counts(),
                "asl": {
                    "self_reported_practice": self.asl_practice_count,
                    "skips": self.asl_skip_count,
                },
            },
        }
