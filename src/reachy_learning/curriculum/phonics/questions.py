from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any

from reachy_learning.curriculum.questions import SkillCycle, draw_distinct, normalize_answer


@dataclass(frozen=True, slots=True)
class PhonicsQuestion:
    question_id: str
    skill: str
    prompt: str
    expected_answer: str
    accepted_answers: tuple[str, ...]
    hints: tuple[str, ...]
    visual: dict[str, Any] | None = None
    domain: str = "phonics"

    def is_correct(self, submitted_answer: str) -> bool:
        submitted = normalize_answer(submitted_answer)
        return submitted in {
            normalize_answer(answer)
            for answer in (self.expected_answer, *self.accepted_answers)
        }

    def public_dict(self, *, include_answer: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": self.question_id,
            "domain": self.domain,
            "skill": self.skill,
            "prompt": self.prompt,
            "visual": self.visual,
        }
        if include_answer:
            result["expected_answer"] = self.expected_answer
            result["accepted_answers"] = list(self.accepted_answers)
        return result


@dataclass(frozen=True, slots=True)
class _Letter:
    letter: str
    name_aliases: tuple[str, ...]
    sound: str
    sound_aliases: tuple[str, ...]
    example: str
    emoji: str


@dataclass(frozen=True, slots=True)
class _Word:
    word: str
    emoji: str
    beginning_sound: str
    beginning_aliases: tuple[str, ...]
    vowel: str


# The full alphabet. `sound` is the reviewed spelling Reachy says and shows;
# `sound_aliases` are the extra spellings a recognizer actually writes for that
# sound and are what the deterministic scorer accepts. Aliases may be shared by
# two letters that make the same sound (C and K, for example): the shape only
# bounds what the interpreter may propose, and each question still decides on
# its own accepted list. Every `example` word has a picture in `PICTURES`
# (scripts/build_esp32_assets.py) so the ESP32 and the child page can show it.
_LETTERS = (
    _Letter("A", ("ay",), "aah", ("a", "ah", "aah", "ay"), "apple", "🍎"),
    _Letter("B", ("bee", "be"), "buh", ("b", "bee", "buh"), "ball", "⚽"),
    _Letter("C", ("see", "sea", "cee"), "kuh", ("c", "see", "kuh", "cuh"), "cat", "🐱"),
    _Letter("D", ("dee", "de"), "duh", ("d", "dee", "duh"), "dog", "🐶"),
    _Letter("E", ("ee",), "eh", ("e", "ee", "eh", "ehh"), "egg", "🥚"),
    _Letter("F", ("ef", "eff"), "fff", ("f", "ef", "eff", "ff", "fff", "fuh"), "fish", "🐟"),
    _Letter("G", ("gee", "jee"), "guh", ("g", "gee", "guh"), "goat", "🐐"),
    _Letter("H", ("aitch", "aich", "haitch"), "huh", ("h", "aitch", "huh", "hh"), "hat", "🎩"),
    _Letter("I", ("eye", "i"), "ih", ("i", "eye", "ih", "ihh"), "insect", "🐜"),
    _Letter("J", ("jay",), "juh", ("j", "jay", "juh"), "juice", "🧃"),
    _Letter("K", ("kay",), "kuh", ("k", "kay", "kuh"), "key", "🔑"),
    _Letter("L", ("el", "ell"), "lll", ("l", "el", "ell", "ll", "lll", "luh"), "leaf", "🍃"),
    _Letter("M", ("em",), "mmm", ("m", "em", "mm", "mmm"), "moon", "🌙"),
    _Letter("N", ("en",), "nnn", ("n", "en", "nn", "nnn", "nuh"), "nose", "👃"),
    _Letter("O", ("oh", "o"), "ohh", ("o", "oh", "ohh"), "octopus", "🐙"),
    _Letter("P", ("pee", "pea"), "puh", ("p", "pee", "puh"), "pig", "🐷"),
    _Letter("Q", ("queue", "cue", "kyu"), "kwuh", ("q", "queue", "kwuh", "kw"), "queen", "👑"),
    _Letter("R", ("ar", "are"), "rrr", ("r", "ar", "are", "rr", "rrr", "ruh"), "ring", "💍"),
    _Letter("S", ("ess", "es"), "sss", ("s", "ess", "ss", "sss"), "sun", "☀️"),
    _Letter("T", ("tee", "tea"), "tuh", ("t", "tee", "tuh"), "turtle", "🐢"),
    _Letter("U", ("you", "yu"), "uh", ("u", "you", "uh", "uhh"), "umbrella", "☂️"),
    _Letter("V", ("vee", "ve"), "vvv", ("v", "vee", "vv", "vvv", "vuh"), "van", "🚐"),
    _Letter("W", ("double you", "double u", "doubleyou"), "wuh", ("w", "wuh", "wu"), "watch", "⌚"),
    _Letter("X", ("ex", "eks"), "ks", ("x", "ex", "eks", "ks", "ksss"), "box", "📦"),
    _Letter("Y", ("why", "wye"), "yuh", ("y", "why", "yuh"), "yarn", "🧶"),
    _Letter("Z", ("zee", "zed"), "zzz", ("z", "zee", "zed", "zz", "zzz", "zuh"), "zebra", "🦓"),
)

# Reviewed CVC words across the five short vowels, each with its own picture
# and its own reviewed beginning-sound aliases. Words that share an ending form
# the rhyming families below.
_WORDS = (
    _Word("CAT", "🐱", "C", ("see", "kuh", "k", "kay"), "a"),
    _Word("HAT", "🎩", "H", ("aitch", "huh"), "a"),
    _Word("BAT", "🦇", "B", ("bee", "buh"), "a"),
    _Word("VAN", "🚐", "V", ("vee", "vvv"), "a"),
    _Word("CAN", "🥫", "C", ("see", "kuh"), "a"),
    _Word("BED", "🛏️", "B", ("bee", "buh"), "e"),
    _Word("JET", "✈️", "J", ("jay", "juh"), "e"),
    _Word("NET", "🥅", "N", ("en", "nnn"), "e"),
    _Word("PEN", "🖊️", "P", ("pee", "puh"), "e"),
    _Word("HEN", "🐔", "H", ("aitch", "huh"), "e"),
    _Word("PIG", "🐷", "P", ("pee", "puh"), "i"),
    _Word("PIN", "📌", "P", ("pee", "puh"), "i"),
    _Word("BIN", "🗑️", "B", ("bee", "buh"), "i"),
    _Word("DOG", "🐶", "D", ("dee", "duh"), "o"),
    _Word("LOG", "🪵", "L", ("el", "lll"), "o"),
    _Word("FOX", "🦊", "F", ("ef", "fff"), "o"),
    _Word("BOX", "📦", "B", ("bee", "buh"), "o"),
    _Word("SUN", "☀️", "S", ("ess", "sss"), "u"),
    _Word("CUP", "🥤", "C", ("see", "kuh"), "u"),
    _Word("BUS", "🚌", "B", ("bee", "buh"), "u"),
    _Word("BUG", "🐛", "B", ("bee", "buh"), "u"),
    _Word("MUG", "☕", "M", ("em", "mmm"), "u"),
)

# Spoken names of the letters as a recognizer usually writes them. This is the
# same table the answer shapes publish, so what the interpreter may propose and
# what a letter question accepts can never drift apart.
LETTER_NAMES: dict[str, tuple[str, ...]] = {item.letter: item.name_aliases for item in _LETTERS}

VOWEL_SOUNDS: dict[str, str] = {
    "a": "aah",
    "e": "eh",
    "i": "ih",
    "o": "ohh",
    "u": "uh",
}


def _letter_by_name(letter: str) -> _Letter:
    for item in _LETTERS:
        if item.letter == letter:
            return item
    raise KeyError(letter)


# Rhyming families built from the reviewed word bank: every rhyme answer is a
# word already in `_WORDS`, so its picture, aliases, and spelled forms are the
# reviewed ones.
_RHYMES: tuple[tuple[str, str], ...] = tuple(
    (first.word, second.word)
    for index, first in enumerate(_WORDS)
    for second in _WORDS[index + 1:]
    if first.word[1:] == second.word[1:]
)


class PhonicsQuestionGenerator:
    """Seeded generator backed by a reviewed early-phonics bank.

    Skills are drawn in a per-session shuffle: every skill is asked once before
    any of them comes back, and no two consecutive questions share a prompt or
    an answer.
    """

    _skills = (
        "letter_recognition",
        "letter_sounds",
        "beginning_sounds",
        "cvc_spelling",
        "vowel_sounds",
        "rhyming_words",
    )

    def __init__(self, seed: int = 7) -> None:
        self._random = random.Random(seed)
        self._sequence = 0
        self._cvc_sequence = 0
        self._cycle = SkillCycle(self._skills, self._random)
        self._previous: tuple[str, str] | None = None

    def next_question(self) -> PhonicsQuestion:
        skill = self._cycle.next_skill()
        self._sequence += 1
        builder = getattr(self, f"_{skill}")
        question = draw_distinct(builder, self._previous)
        self._previous = (question[0], question[1])
        return PhonicsQuestion(
            question_id=f"phonics-{self._sequence:04d}",
            skill=skill,
            prompt=question[0],
            expected_answer=question[1],
            accepted_answers=question[2],
            hints=question[3],
            visual=question[4],
        )

    def _letter_recognition(
        self,
    ) -> tuple[str, str, tuple[str, ...], tuple[str, ...], dict[str, Any]]:
        item = self._random.choice(_LETTERS)
        return (
            "What letter is this?",
            item.letter,
            item.name_aliases,
            (
                f"This letter starts the word {item.example}.",
                f"It is the letter {item.letter}.",
            ),
            {"kind": "letter", "letter": item.letter},
        )

    def _letter_sounds(
        self,
    ) -> tuple[str, str, tuple[str, ...], tuple[str, ...], dict[str, Any]]:
        item = self._random.choice(_LETTERS)
        return (
            f"What sound does the letter {item.letter} make?",
            item.sound,
            item.sound_aliases,
            (
                f"Listen to the start of {item.example}.",
                f"{item.example.title()} starts with {item.sound}.",
                f"The sound is {item.sound}.",
            ),
            {"kind": "letter_sound", "letter": item.letter, "example": item.example},
        )

    def _beginning_sounds(
        self,
    ) -> tuple[str, str, tuple[str, ...], tuple[str, ...], dict[str, Any]]:
        item = self._random.choice(_WORDS)
        spoken_sound = item.beginning_aliases[-1]
        return (
            f"What sound do you hear at the start of {item.word.lower()}?",
            item.beginning_sound,
            item.beginning_aliases,
            (
                f"Say {item.word.lower()} slowly.",
                f"The first sound is {spoken_sound}.",
                f"{item.word.title()} begins with the letter {item.beginning_sound}.",
            ),
            {
                "kind": "picture_word",
                "emoji": item.emoji,
                "word": item.word.lower(),
            },
        )

    def _cvc_spelling(
        self,
    ) -> tuple[str, str, tuple[str, ...], tuple[str, ...], dict[str, Any]]:
        item = _WORDS[self._cvc_sequence % len(_WORDS)]
        self._cvc_sequence += 1
        letters = " ".join(item.word)
        return (
            f"Spell {item.word.lower()}. What letters do you need?",
            item.word,
            (letters, "-".join(item.word)),
            (
                f"Say {item.word.lower()} slowly and listen for three sounds.",
                f"{item.word.title()} starts with {item.word[0]} and ends with {item.word[-1]}.",
                f"The letters are {letters}.",
            ),
            {
                "kind": "cvc_word",
                "emoji": item.emoji,
                "word": item.word.lower(),
                "blanks": 3,
            },
        )

    def _vowel_sounds(
        self,
    ) -> tuple[str, str, tuple[str, ...], tuple[str, ...], dict[str, Any]]:
        item = self._random.choice(_WORDS)
        letter = _letter_by_name(item.vowel.upper())
        return (
            f"What vowel sound is in the middle of {item.word.lower()}?",
            letter.sound,
            letter.sound_aliases,
            (
                f"Say {item.word.lower()} slowly and stretch the middle.",
                f"The middle letter is {letter.letter}.",
                f"The middle sound is {letter.sound}.",
            ),
            {
                "kind": "picture_word",
                "emoji": item.emoji,
                "word": item.word.lower(),
            },
        )

    def _rhyming_words(
        self,
    ) -> tuple[str, str, tuple[str, ...], tuple[str, ...], dict[str, Any]]:
        prompt_word, answer_word = self._random.choice(_RHYMES)
        if self._random.random() < 0.5:
            prompt_word, answer_word = answer_word, prompt_word
        letters = " ".join(answer_word)
        item = next(word for word in _WORDS if word.word == prompt_word)
        return (
            f"Which word rhymes with {prompt_word.lower()}? Spell it.",
            answer_word,
            (letters, "-".join(answer_word)),
            (
                f"Rhyming words end with the same sound as {prompt_word.lower()}.",
                f"It starts with the letter {answer_word[0]}.",
                f"The letters are {letters}.",
            ),
            {
                "kind": "picture_word",
                "emoji": item.emoji,
                "word": prompt_word.lower(),
            },
        )
