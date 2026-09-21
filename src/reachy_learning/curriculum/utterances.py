"""Enumerate every deterministic sentence the lesson engine can speak.

The engine composes spoken lines from a bounded set of templates: question
prompts and hints from the reviewed banks, feedback with the expected answer,
segment transitions, breaks, review introductions, ASL instructions, and
summaries with small counts. The voice cache builder synthesizes these once;
the runtime splits live lines with the same sentence splitter, so coverage is
verifiable without running a lesson. Anything outside this set falls back to
the offline engine at lesson time.
"""
from __future__ import annotations

from itertools import permutations
from string import ascii_uppercase

from reachy_learning.audio.cache import split_sentences
from reachy_learning.curriculum.asl.cards import ASL_FINGERSPELLING_CARDS
from reachy_learning.curriculum.geography.questions import every_question as every_geography_question
from reachy_learning.curriculum.math.questions import (
    COUNTING_PICTURES,
    MAX_NUMBER,
    MAX_PICTURE_COUNT,
    NUMBER_PATTERNS,
    SMALLEST_TRIPLES,
    MathQuestionGenerator,
)
from reachy_learning.curriculum.phonics.questions import _LETTERS, _RHYMES, _WORDS, _letter_by_name
from reachy_learning.curriculum.shapes import (
    BEGINNING_SOUND,
    CHOICE_NAMED,
    CVC_WORD,
    LETTER,
    LETTER_SOUND,
    NUMBER_0_10,
    NUMBER_0_20,
    PLACE_NAME,
    echo_candidates,
    spoken_candidate,
)
from reachy_learning.display.labels import ACTION_LABELS
from reachy_learning.display.protocol import DeviceAction
from reachy_learning.lessons.mixed import MAX_CORE_ITEMS_PER_SEGMENT, MAX_REVIEW_ITEMS


# Summary counts for single-domain sessions are unbounded in principle; cache
# the realistic range and let the fallback engine cover anything longer.
MAX_SUMMARY_QUESTIONS = 20
MAX_SUMMARY_LETTERS = 26

PREVIEW_SENTENCES = (
    "Hi! I'm Reachy. Let's learn together.",
    "How many stars are there?",
    "You got it! Great thinking!",
    "Good try! The answer is 4.",
    "This is the letter B. Make your hand look like the picture. Try it!",
    "Great work! Next, letter sounds. Tap Ready.",
)


def _math_lines() -> list[str]:
    lines: list[str] = []
    lines.append("What number is this?")
    for plural, _ in COUNTING_PICTURES:
        lines.append(f"How many {plural} are there?")
    lines.append("How many apples do you see?")
    for left, right in permutations(range(1, 11), 2):
        lines.append(f"Which number is larger: {left} or {right}?")
    # Addition and subtraction within ten; the within-five bank is a subset.
    for left in range(0, 11):
        for right in range(0, 11 - left):
            lines.append(f"What is {left} + {right}?")
        for right in range(0, left + 1):
            lines.append(f"What is {left} - {right}?")
    for number in range(0, MAX_NUMBER):
        lines.append(f"What is one more than {number}?")
    for number in range(1, MAX_NUMBER + 1):
        lines.append(f"What is one less than {number}?")
    for first, second, third in SMALLEST_TRIPLES:
        lines.append(f"Which is the smallest: {first}, {second} or {third}?")
    for (first, second, third), _ in NUMBER_PATTERNS:
        lines.append(f"{first}, {second}, {third}. What comes next?")
    for hints in MathQuestionGenerator._hints.values():
        lines.extend(hints)
    for answer in range(0, MAX_NUMBER + 1):
        lines.append(f"Good try! The answer is {answer}.")
    return lines


def _phonics_lines() -> list[str]:
    lines: list[str] = ["What letter is this?"]
    answers: set[str] = set()
    for item in _LETTERS:
        lines.append(f"This letter starts the word {item.example}.")
        lines.append(f"It is the letter {item.letter}.")
        lines.append(f"What sound does the letter {item.letter} make?")
        lines.append(f"Listen to the start of {item.example}.")
        lines.append(f"{item.example.title()} starts with {item.sound}.")
        lines.append(f"The sound is {item.sound}.")
        lines.append(f"It starts with the letter {item.letter}.")
        lines.append(f"The middle letter is {item.letter}.")
        lines.append(f"The middle sound is {item.sound}.")
        answers.update({item.letter, item.sound})
    for item in _WORDS:
        spoken_sound = item.beginning_aliases[-1]
        lines.append(f"What sound do you hear at the start of {item.word.lower()}?")
        lines.append(f"Say {item.word.lower()} slowly.")
        lines.append(f"The first sound is {spoken_sound}.")
        lines.append(f"{item.word.title()} begins with the letter {item.beginning_sound}.")
        letters = " ".join(item.word)
        lines.append(f"Spell {item.word.lower()}. What letters do you need?")
        lines.append(f"Say {item.word.lower()} slowly and listen for three sounds.")
        lines.append(f"{item.word.title()} starts with {item.word[0]} and ends with {item.word[-1]}.")
        lines.append(f"The letters are {letters}.")
        lines.append(f"What vowel sound is in the middle of {item.word.lower()}?")
        lines.append(f"Say {item.word.lower()} slowly and stretch the middle.")
        lines.append(f"Rhyming words end with the same sound as {item.word.lower()}.")
        answers.update({item.beginning_sound, item.word, _letter_by_name(item.vowel.upper()).sound})
    for first, second in _RHYMES:
        for prompt_word in (first, second):
            lines.append(f"Which word rhymes with {prompt_word.lower()}? Spell it.")
    for answer in sorted(answers):
        lines.append(f"Good try! The answer is {answer}.")
    return lines


def _geography_lines() -> list[str]:
    """Every geography prompt, hint, and feedback line: one template per reviewed fact."""
    lines: list[str] = []
    answers: list[str] = []
    for _, (prompt, answer, _accepted, hints, _visual) in every_geography_question():
        lines.append(prompt)
        lines.extend(hints)
        if answer not in answers:
            answers.append(answer)
    for answer in answers:
        lines.append(f"Good try! The answer is {answer}.")
    return lines


def _asl_lines() -> list[str]:
    lines: list[str] = []
    for card in ASL_FINGERSPELLING_CARDS:
        lines.append(card.instruction)
        lines.append(f"Nice practicing the letter {card.letter}!")
    lines.append("Let's practice this hand letter again.")
    lines.append("Next letter.")
    return lines


def _flow_lines() -> list[str]:
    ready = ACTION_LABELS[DeviceAction.CONTINUE]
    lines = [
        "You got it! Great thinking!",
        "Next question.",
        "Review time.",
        f"First, number games! Tap {ready} when you are set.",
        f"Wiggle break! Stretch up tall. Then tap {ready}.",
        f"Review time! Let's try a few things again. Tap {ready}.",
        f"You worked carefully! Nothing needs review. Tap {ready} to celebrate.",
        "Amazing adventure! You practiced numbers, sounds, and hand letters. You kept trying!",
        "Amazing adventure! You practiced numbers, sounds, maps, and hand letters. You kept trying!",
        "You did great learning today. We saved where your adventure ended.",
    ]
    for label in ("number games", "letter sounds", "map games", "hand letters"):
        lines.append(f"Great work! Next, {label}. Tap {ready}.")
    for count in range(0, MAX_SUMMARY_LETTERS + 1):
        plural = "s" if count != 1 else ""
        lines.append(f"Nice practice! You practiced {count} letter{plural} today.")
    for attempts in range(0, MAX_SUMMARY_QUESTIONS + 1):
        for correct in range(0, attempts + 1):
            lines.append(f"Nice work! You answered {correct} of {attempts} questions correctly.")
    # Mixed plans never exceed these per-segment sizes, so the summary range above covers them.
    assert MAX_CORE_ITEMS_PER_SEGMENT * 4 + MAX_REVIEW_ITEMS <= MAX_SUMMARY_QUESTIONS * 3
    return lines


# Voice-first turn loop: one nudge per answer shape, the echo/confirmation
# templates for every candidate the interpreter can produce, and the retry line.
VOICE_NUDGES: dict[str, str] = {
    NUMBER_0_10: "I didn't hear you. Say the number.",
    NUMBER_0_20: "I didn't hear you. Say the number.",
    LETTER: "I didn't hear you. Say the letter.",
    LETTER_SOUND: "I didn't hear you. Say the sound.",
    BEGINNING_SOUND: "I didn't hear you. Say the sound.",
    CVC_WORD: "I didn't hear you. Spell the word.",
    CHOICE_NAMED: "I didn't hear you. Say the one you choose.",
    PLACE_NAME: "I didn't hear you. Say the name of the city.",
}
VOICE_RETRY = "Okay. Say it one more time."


def voice_echo_line(candidate: str, shape: str) -> str:
    return f"I heard {spoken_candidate(candidate, shape)}!"


def voice_confirm_line(candidate: str, shape: str) -> str:
    return f"Did you say {spoken_candidate(candidate, shape)}?"


def _voice_lines() -> list[str]:
    lines = [*VOICE_NUDGES.values(), VOICE_RETRY]
    for candidate, shape in echo_candidates():
        lines.append(voice_echo_line(candidate, shape))
        lines.append(voice_confirm_line(candidate, shape))
    return lines


def enumerate_spoken_lines() -> list[str]:
    """Every full spoken line template the engine can emit, de-duplicated."""
    seen: set[str] = set()
    result: list[str] = []
    for line in [*PREVIEW_SENTENCES, *_flow_lines(), *_math_lines(), *_phonics_lines(), *_geography_lines(), *_asl_lines(), *_voice_lines()]:
        if line not in seen:
            seen.add(line)
            result.append(line)
    return result


def enumerate_spoken_sentences() -> list[str]:
    """Every distinct sentence after the shared splitter, in stable order."""
    seen: set[str] = set()
    result: list[str] = []
    for line in enumerate_spoken_lines():
        for sentence in split_sentences(line):
            if sentence not in seen:
                seen.add(sentence)
                result.append(sentence)
    return result


def preview_sentences() -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for line in PREVIEW_SENTENCES:
        for sentence in split_sentences(line):
            if sentence not in seen:
                seen.add(sentence)
                result.append(sentence)
    return result


__all__ = [
    "enumerate_spoken_lines", "enumerate_spoken_sentences", "preview_sentences", "PREVIEW_SENTENCES", "ascii_uppercase",
    "VOICE_NUDGES", "VOICE_RETRY", "voice_echo_line", "voice_confirm_line",
]
