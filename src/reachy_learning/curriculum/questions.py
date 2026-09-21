from __future__ import annotations

import random
import string
from typing import Any, Callable, Protocol, Sequence, TypeVar


_SURROUNDING_PUNCTUATION = string.punctuation + "“”‘’"

_Drawn = TypeVar("_Drawn", bound=tuple)


def normalize_answer(value: str) -> str:
    """Normalize only harmless casing and surrounding whitespace/punctuation."""
    return value.strip().strip(_SURROUNDING_PUNCTUATION).strip().casefold()


class Question(Protocol):
    question_id: str
    domain: str
    skill: str
    prompt: str
    expected_answer: str
    accepted_answers: tuple[str, ...]
    hints: tuple[str, ...]
    visual: dict[str, Any] | None

    def is_correct(self, submitted_answer: str) -> bool: ...

    def public_dict(self, *, include_answer: bool = False) -> dict[str, Any]: ...


class QuestionGenerator(Protocol):
    def next_question(self) -> Question: ...


class SkillCycle:
    """A seeded skill order that covers every skill before any of them repeats.

    Each cycle is a fresh shuffle of the whole skill tuple, so a session never
    repeats a skill until it has practiced all of them, and no two cycles have
    to look alike. When a shuffle would start with the skill the previous cycle
    ended on, the first two entries swap: the cycle still holds every skill
    exactly once, and the learner does not see the same skill twice in a row.
    """

    def __init__(self, skills: Sequence[str], random_source: random.Random) -> None:
        if not skills:
            raise ValueError("A skill cycle needs at least one skill")
        self._skills = tuple(skills)
        self._random = random_source
        self._pending: list[str] = []
        self._last: str | None = None

    def __len__(self) -> int:
        return len(self._skills)

    @property
    def skills(self) -> tuple[str, ...]:
        return self._skills

    def next_skill(self) -> str:
        if not self._pending:
            order = list(self._skills)
            self._random.shuffle(order)
            if len(order) > 1 and order[0] == self._last:
                order[0], order[1] = order[1], order[0]
            self._pending = order
        skill = self._pending.pop(0)
        self._last = skill
        return skill


def draw_distinct(
    build: Callable[[], _Drawn],
    previous: tuple[str, str] | None,
    *,
    attempts: int = 8,
) -> _Drawn:
    """Draw from a seeded builder until prompt and answer both differ from `previous`.

    `build` must return a tuple whose first two members are the prompt and the
    expected answer. Draws stay bounded: a small bank can run out of distinct
    questions, and repeating one is better than looping. The result is still a
    pure function of the generator's seeded random source.
    """
    drawn = build()
    if previous is None:
        return drawn
    for _ in range(max(0, attempts - 1)):
        if str(drawn[0]) != previous[0] and str(drawn[1]) != previous[1]:
            return drawn
        drawn = build()
    return drawn
