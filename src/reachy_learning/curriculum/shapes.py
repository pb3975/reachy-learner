"""Answer shapes: what kind of reply a scored question expects.

A shape names the bounded family of answers a question can take (a number
from 0 to 10 or 0 to 20, a letter, a letter sound, a beginning sound, a
spelled CVC word, a named choice, a place name) together with every accepted
spoken form for that family. Each question uses the tightest shape that still
contains its answer, so the interpreter is offered the smallest candidate list
that can be right; a named-choice question narrows the list further to its
own displayed options through `question_forms`. The voice turn interpreter
receives only the shape and these forms; it never receives the expected
answer, so nothing here can leak or grade an answer. Scoring stays with the
deterministic question objects.
"""
from __future__ import annotations

from string import ascii_uppercase
from typing import Any

from .geography.bank import capital_names, choice_names, spoken_aliases
from .geography.questions import CORE_SKILLS as GEOGRAPHY_CHOICE_SKILLS, NAMING_SKILL as GEOGRAPHY_NAMING_SKILL
from .phonics.questions import LETTER_NAMES, _LETTERS, _WORDS


NUMBER_0_10 = "number_0_10"
NUMBER_0_20 = "number_0_20"
LETTER = "letter"
LETTER_SOUND = "letter_sound"
BEGINNING_SOUND = "beginning_sound"
CVC_WORD = "cvc_word"
CHOICE_NAMED = "choice_named"
PLACE_NAME = "place_name"
SHAPES = (NUMBER_0_10, NUMBER_0_20, LETTER, LETTER_SOUND, BEGINNING_SOUND, CVC_WORD, CHOICE_NAMED, PLACE_NAME)
NAME_SHAPES = (CHOICE_NAMED, PLACE_NAME)
# Reviewed spoken forms and recognizer spellings for every geography name the
# interpreter may propose; the same table the geography scorer accepts.
PLACE_ALIASES: dict[str, tuple[str, ...]] = spoken_aliases()
NUMBER_SHAPES = (NUMBER_0_10, NUMBER_0_20)
NUMBER_SHAPE_LIMITS = {NUMBER_0_10: 10, NUMBER_0_20: 20}

NUMBER_WORDS = (
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
    "eighteen", "nineteen", "twenty",
)
NUMBER_BY_WORD = {word: str(index) for index, word in enumerate(NUMBER_WORDS)}
WORD_BY_NUMBER = {str(index): word for index, word in enumerate(NUMBER_WORDS)}

_SKILL_SHAPES = {
    ("math", "number_identification"): NUMBER_0_20,
    ("math", "counting"): NUMBER_0_20,
    ("math", "larger_number"): NUMBER_0_10,
    ("math", "addition_within_5"): NUMBER_0_10,
    ("math", "subtraction_within_5"): NUMBER_0_10,
    ("math", "visual_quantity"): NUMBER_0_20,
    ("math", "addition_within_10"): NUMBER_0_10,
    ("math", "subtraction_within_10"): NUMBER_0_10,
    ("math", "one_more"): NUMBER_0_20,
    ("math", "one_less"): NUMBER_0_20,
    ("math", "smallest_number"): NUMBER_0_20,
    ("math", "number_pattern"): NUMBER_0_20,
    ("phonics", "letter_recognition"): LETTER,
    ("phonics", "letter_sounds"): LETTER_SOUND,
    ("phonics", "beginning_sounds"): BEGINNING_SOUND,
    ("phonics", "cvc_spelling"): CVC_WORD,
    ("phonics", "vowel_sounds"): LETTER_SOUND,
    ("phonics", "rhyming_words"): CVC_WORD,
    **{("geography", skill): CHOICE_NAMED for skill in GEOGRAPHY_CHOICE_SKILLS},
    ("geography", GEOGRAPHY_NAMING_SKILL): PLACE_NAME,
}


def answer_shape(question: Any) -> str | None:
    """The bounded reply family for a question, or None for an unknown skill."""
    domain = str(getattr(question, "domain", "") or "")
    skill = str(getattr(question, "skill", "") or "")
    return _SKILL_SHAPES.get((domain, skill))


def sound_forms() -> tuple[str, ...]:
    """Every reviewed letter-sound alias in the phonics bank, in bank order."""
    seen: list[str] = []
    for item in _LETTERS:
        for form in (item.sound, *item.sound_aliases):
            if form not in seen:
                seen.append(form)
    return tuple(seen)


def beginning_sound_forms() -> tuple[str, ...]:
    """Every reviewed beginning-sound alias plus the letters themselves."""
    seen: list[str] = []
    for item in _WORDS:
        for form in (item.beginning_sound, *item.beginning_aliases):
            if form not in seen:
                seen.append(form)
    for letter in ascii_uppercase:
        if letter not in seen:
            seen.append(letter)
    return tuple(seen)


def accepted_forms(shape: str) -> tuple[str, ...]:
    """Canonical candidate values for a shape; never one question's answer."""
    if shape in NUMBER_SHAPE_LIMITS:
        return tuple(str(index) for index in range(NUMBER_SHAPE_LIMITS[shape] + 1))
    if shape == LETTER:
        return tuple(ascii_uppercase)
    if shape == LETTER_SOUND:
        return sound_forms()
    if shape == BEGINNING_SOUND:
        return beginning_sound_forms()
    if shape == CVC_WORD:
        return tuple(ascii_uppercase)
    if shape == CHOICE_NAMED:
        return choice_names()
    if shape == PLACE_NAME:
        return capital_names()
    raise ValueError(f"Unknown answer shape: {shape}")


def question_forms(question: Any) -> tuple[str, ...]:
    """The candidate list for one question: its own named choices, else the shape's forms.

    A named-choice question offers exactly the options it displays, in display
    order, so an ordinal ("the second one") can be resolved; the list still
    never says which option is the answer.
    """
    shape = answer_shape(question)
    if shape is None:
        return ()
    if shape == CHOICE_NAMED:
        choices = tuple(str(item) for item in (getattr(question, "choices", None) or ()))
        if choices:
            return choices
    return accepted_forms(shape)


def spoken_candidate(candidate: str, shape: str) -> str:
    """How Reachy says a candidate back ("five", "B", "buh", "C, A, T")."""
    if shape in NUMBER_SHAPES:
        return WORD_BY_NUMBER.get(candidate, candidate)
    if shape == CVC_WORD:
        return ", ".join(candidate.upper())
    if shape in NAME_SHAPES:
        return candidate
    if len(candidate) == 1 and candidate.isalpha():
        return candidate.upper()
    return candidate


def echo_candidates() -> list[tuple[str, str]]:
    """Every (candidate, shape) pair the voice loop can echo, for the voice cache."""
    pairs: list[tuple[str, str]] = []
    for value in accepted_forms(NUMBER_0_10):
        pairs.append((value, NUMBER_0_10))
    for value in accepted_forms(NUMBER_0_20):
        pairs.append((value, NUMBER_0_20))
    for value in accepted_forms(LETTER):
        pairs.append((value, LETTER))
    for value in sound_forms():
        pairs.append((value, LETTER_SOUND))
    for value in beginning_sound_forms():
        if len(value) != 1:
            pairs.append((value, BEGINNING_SOUND))
    for item in _WORDS:
        pairs.append((item.word, CVC_WORD))
    for value in accepted_forms(CHOICE_NAMED):
        pairs.append((value, CHOICE_NAMED))
    for value in accepted_forms(PLACE_NAME):
        if value not in accepted_forms(CHOICE_NAMED):
            pairs.append((value, PLACE_NAME))
    return pairs


__all__ = [
    "SHAPES", "NUMBER_SHAPES", "NAME_SHAPES", "NUMBER_SHAPE_LIMITS",
    "NUMBER_0_10", "NUMBER_0_20", "LETTER", "LETTER_SOUND", "BEGINNING_SOUND", "CVC_WORD", "CHOICE_NAMED", "PLACE_NAME",
    "NUMBER_WORDS", "NUMBER_BY_WORD", "WORD_BY_NUMBER", "LETTER_NAMES", "PLACE_ALIASES",
    "answer_shape", "accepted_forms", "question_forms", "sound_forms", "beginning_sound_forms",
    "spoken_candidate", "echo_candidates",
]
