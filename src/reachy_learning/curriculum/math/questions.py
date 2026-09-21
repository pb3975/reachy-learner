from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any

from reachy_learning.curriculum.questions import SkillCycle, draw_distinct, normalize_answer
from reachy_learning.curriculum.shapes import NUMBER_BY_WORD


# Counting and visual-quantity pictures stop at fifteen: the ESP32 visual panel
# and the child page both lay counts above ten out as three rows of five, and a
# fourth row does not fit legibly on the 480x480 panel. Every other number skill
# reaches twenty.
MAX_NUMBER = 20
MAX_PICTURE_COUNT = 15

# Reviewed counting picture sets. The plural noun is spoken, so each set adds
# exactly one prompt sentence to the voice cache.
COUNTING_PICTURES: tuple[tuple[str, str], ...] = (
    ("stars", "⭐"),
    ("fish", "\U0001f41f"),
    ("balloons", "\U0001f388"),
)

# Reviewed "which is the smallest" triples: three distinct numbers, never in
# order, mixing single digits with teens.
SMALLEST_TRIPLES: tuple[tuple[int, int, int], ...] = (
    (3, 8, 5), (2, 9, 6), (4, 1, 7), (10, 6, 8),
    (5, 12, 9), (11, 14, 13), (7, 15, 10), (2, 4, 3),
    (6, 3, 9), (12, 8, 16), (20, 15, 18), (9, 11, 10),
    (1, 5, 2), (14, 7, 11), (4, 13, 6), (17, 12, 19),
    (8, 2, 5), (16, 10, 13), (3, 6, 1), (18, 14, 20),
    (5, 7, 4), (13, 9, 15), (10, 20, 15), (2, 11, 7),
)

# Reviewed number patterns: three shown terms and the reviewed next term.
NUMBER_PATTERNS: tuple[tuple[tuple[int, int, int], int], ...] = (
    ((1, 2, 3), 4), ((2, 4, 6), 8), ((5, 10, 15), 20), ((10, 9, 8), 7),
    ((3, 6, 9), 12), ((2, 3, 4), 5), ((0, 2, 4), 6), ((1, 3, 5), 7),
    ((4, 5, 6), 7), ((6, 8, 10), 12), ((10, 12, 14), 16), ((20, 19, 18), 17),
    ((15, 14, 13), 12), ((5, 6, 7), 8), ((0, 5, 10), 15), ((11, 12, 13), 14),
    ((12, 14, 16), 18), ((16, 17, 18), 19),
)


@dataclass(frozen=True, slots=True)
class MathQuestion:
    question_id: str
    skill: str
    prompt: str
    expected_answer: str
    visual: dict[str, Any] | None = None
    accepted_answers: tuple[str, ...] = ()
    hints: tuple[str, ...] = ()
    domain: str = "math"

    def is_correct(self, submitted_answer: str) -> bool:
        submitted = _normalize_math_answer(submitted_answer)
        return submitted in {
            _normalize_math_answer(answer)
            for answer in (self.expected_answer, *self.accepted_answers)
        }

    def public_dict(self, *, include_answer: bool = False) -> dict[str, Any]:
        result = {
            "id": self.question_id,
            "domain": "math",
            "skill": self.skill,
            "prompt": self.prompt,
            "visual": self.visual,
        }
        if include_answer:
            result["expected_answer"] = self.expected_answer
            result["accepted_answers"] = list(self.accepted_answers)
        return result


def _normalize_math_answer(value: str) -> str:
    cleaned = normalize_answer(value)
    return NUMBER_BY_WORD.get(cleaned, cleaned)


class MathQuestionGenerator:
    """Seeded, deterministic early-math question generator.

    The skill order is a per-session shuffle rather than a fixed round robin:
    every skill is asked once before any of them comes back, and no two
    consecutive questions share a prompt or an answer.
    """

    _skills = (
        "number_identification",
        "counting",
        "larger_number",
        "addition_within_5",
        "subtraction_within_5",
        "visual_quantity",
        "addition_within_10",
        "subtraction_within_10",
        "one_more",
        "one_less",
        "smallest_number",
        "number_pattern",
    )
    _hints = {
        "number_identification": ("Say the name of the big number you see.",),
        "counting": ("Point to each picture once as you count.",),
        "larger_number": ("The larger number comes later when you count.",),
        "addition_within_5": ("Start with the first number, then count on.",),
        "subtraction_within_5": ("Start with the first number and take some away.",),
        "visual_quantity": ("Touch each apple once as you count.",),
        "addition_within_10": ("Start with the first number, then count on.",),
        "subtraction_within_10": ("Start with the first number and take some away.",),
        "one_more": ("One more is the next number when you count up.",),
        "one_less": ("One less is the number just before it.",),
        "smallest_number": ("The smallest number comes first when you count.",),
        "number_pattern": ("Look at how much the numbers jump each time.",),
    }

    def __init__(self, seed: int = 7) -> None:
        self._random = random.Random(seed)
        self._sequence = 0
        self._cycle = SkillCycle(self._skills, self._random)
        self._previous: tuple[str, str] | None = None

    def next_question(self) -> MathQuestion:
        skill = self._cycle.next_skill()
        self._sequence += 1
        builder = getattr(self, f"_{skill}")
        question = draw_distinct(builder, self._previous)
        prompt, answer, visual = question[0], str(question[1]), question[2]
        self._previous = (prompt, answer)
        return MathQuestion(
            question_id=f"math-{self._sequence:04d}",
            skill=skill,
            prompt=prompt,
            expected_answer=answer,
            visual=visual,
            hints=self._hints[skill],
        )

    def _number_identification(self) -> tuple[str, int, dict[str, Any]]:
        number = self._random.randint(1, MAX_NUMBER)
        # The number is shown, never spoken: saying it would give the answer away.
        return "What number is this?", number, {"kind": "number", "value": number}

    def _counting(self) -> tuple[str, int, dict[str, Any]]:
        plural, emoji = self._random.choice(COUNTING_PICTURES)
        count = self._random.randint(1, MAX_PICTURE_COUNT)
        return f"How many {plural} are there?", count, {"kind": "objects", "emoji": emoji, "count": count}

    def _larger_number(self) -> tuple[str, int, dict[str, Any]]:
        left, right = self._random.sample(range(1, 11), 2)
        return f"Which number is larger: {left} or {right}?", max(left, right), {"kind": "choice", "values": [left, right]}

    def _addition_within_5(self) -> tuple[str, int, dict[str, Any]]:
        return self._addition(5)

    def _subtraction_within_5(self) -> tuple[str, int, dict[str, Any]]:
        return self._subtraction(5)

    def _addition_within_10(self) -> tuple[str, int, dict[str, Any]]:
        return self._addition(10)

    def _subtraction_within_10(self) -> tuple[str, int, dict[str, Any]]:
        return self._subtraction(10)

    def _addition(self, limit: int) -> tuple[str, int, dict[str, Any]]:
        left = self._random.randint(0, limit)
        right = self._random.randint(0, limit - left)
        return f"What is {left} + {right}?", left + right, {"kind": "equation", "left": left, "operator": "+", "right": right}

    def _subtraction(self, limit: int) -> tuple[str, int, dict[str, Any]]:
        left = self._random.randint(0, limit)
        right = self._random.randint(0, left)
        return f"What is {left} - {right}?", left - right, {"kind": "equation", "left": left, "operator": "−", "right": right}

    def _visual_quantity(self) -> tuple[str, int, dict[str, Any]]:
        count = self._random.randint(1, MAX_PICTURE_COUNT)
        return "How many apples do you see?", count, {"kind": "objects", "emoji": "\U0001f34e", "count": count}

    def _one_more(self) -> tuple[str, int, dict[str, Any]]:
        number = self._random.randint(0, MAX_NUMBER - 1)
        return f"What is one more than {number}?", number + 1, {"kind": "number", "value": number}

    def _one_less(self) -> tuple[str, int, dict[str, Any]]:
        number = self._random.randint(1, MAX_NUMBER)
        return f"What is one less than {number}?", number - 1, {"kind": "number", "value": number}

    def _smallest_number(self) -> tuple[str, int, dict[str, Any]]:
        first, second, third = self._random.choice(SMALLEST_TRIPLES)
        return (
            f"Which is the smallest: {first}, {second} or {third}?",
            min(first, second, third),
            {"kind": "choice", "values": [first, second, third]},
        )

    def _number_pattern(self) -> tuple[str, int, dict[str, Any]]:
        shown, following = self._random.choice(NUMBER_PATTERNS)
        first, second, third = shown
        return (
            f"{first}, {second}, {third}. What comes next?",
            following,
            {"kind": "sequence", "values": [first, second, third]},
        )
