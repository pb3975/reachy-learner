"""Interpret what a young child meant by a spoken reply; never grade it.

`AnswerInterpreterPort` turns a bounded transcript plus the question's answer
shape (and the shape's accepted forms) into an intent (`answer`, `repeat`,
`help`, `unclear`), a normalized candidate, and a confidence. It is given
neither the expected answer nor any lesson state, and its output is only ever
handed to the existing `submit_answer` path after voice or tap confirmation,
where the deterministic scorer decides.

`RuleInterpreter` is deterministic and covers the way a four-year-old talks to
a recognizer ("um I think it's five", "say it again", "I don't know"). For the
named-choice and place-name shapes it matches the displayed names, their
reviewed spoken aliases and recognizer spellings, ordinals ("the first one"),
and a bounded similarity fallback; a candidate is always one of the offered
forms.
`MuseSparkInterpreter` asks the Meta Model API chat endpoint only when the
rules are unsure, with a frozen system prompt, a JSON schema, a small token
budget, a short timeout, and no retries; any failure yields the rules result.
Provider names appear only in developer diagnostics.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from difflib import SequenceMatcher
import json
import re
import time
from typing import Any, Callable, Sequence
import urllib.error
import urllib.request

from reachy_learning.curriculum.geography.bank import normalize_place
from reachy_learning.curriculum.shapes import (
    BEGINNING_SOUND,
    CHOICE_NAMED,
    CVC_WORD,
    LETTER,
    LETTER_NAMES,
    LETTER_SOUND,
    NAME_SHAPES,
    NUMBER_0_10,
    NUMBER_0_20,
    NUMBER_BY_WORD,
    NUMBER_SHAPES,
    PLACE_ALIASES,
    PLACE_NAME,
    SHAPES,
)

from .spelling import _CORRECTIONS, _FILLERS, _RESTART, _SPLIT, _TOKEN, _apply_markers


INTENTS = ("answer", "repeat", "help", "unclear")
SOURCES = ("rules", "model")
MAX_TRANSCRIPT = 320
MAX_CANDIDATE = 32
DEFAULT_MODEL_URL = "https://api.meta.ai/v1/chat/completions"
DEFAULT_MODEL = "muse-spark-1.3"
# Muse Spark always reasons before it answers (about 120 reasoning tokens for
# this task), so the budget covers the reasoning plus the ~25-token JSON reply.
DEFAULT_MAX_TOKENS = 400
DEFAULT_TIMEOUT_SECONDS = 2.0
_CONTROL = re.compile(r"[\x00-\x1f\x7f<>]")

_LETTER_BY_NAME = {name: letter for letter, names in LETTER_NAMES.items() for name in names}
# How a recognizer tends to write a child's isolated letter sound; mapped only
# when the target alias is one of the shape's accepted forms.
# Every reviewed letter sound gets the "<consonant>ah/a/u" spellings a
# recognizer writes for an isolated sound, plus the handful of whole words it
# substitutes. A rendering only applies when its target is one of the shape's
# accepted forms, so it can never invent an answer the bank does not know.
_SOUND_RENDERINGS = {
    "bah": "buh", "ba": "buh", "bu": "buh", "buh": "buh", "book": "buh",
    "mah": "mmm", "hmm": "mmm", "hm": "mmm", "mmmm": "mmm", "um": "mmm",
    "sah": "sss", "ssss": "sss", "shh": "sss", "hiss": "sss",
    "tah": "tuh", "ta": "tuh", "tu": "tuh", "tuh": "tuh", "tut": "tuh",
    "dah": "duh", "da": "duh", "du": "duh", "duh": "duh",
    "kah": "kuh", "ka": "kuh", "ku": "kuh", "cuh": "kuh", "cah": "kuh", "kuh": "kuh",
    "fah": "fuh", "fa": "fuh", "fu": "fuh", "ffff": "fff", "fff": "fff",
    "gah": "guh", "ga": "guh", "gu": "guh", "gut": "guh",
    "hah": "huh", "ha": "huh", "hu": "huh",
    "jah": "juh", "ja": "juh", "ju": "juh",
    "lah": "luh", "la": "luh", "lu": "luh", "llll": "lll",
    "nah": "nuh", "na": "nuh", "nu": "nuh", "nnnn": "nnn",
    "pah": "puh", "pa": "puh", "pu": "puh",
    "quah": "kwuh", "kwa": "kwuh", "kwu": "kwuh", "qu": "kwuh",
    "rah": "ruh", "ra": "ruh", "ru": "ruh", "rrrr": "rrr", "err": "rrr",
    "vah": "vuh", "va": "vuh", "vu": "vuh", "vvvv": "vvv",
    "wah": "wuh", "wa": "wuh", "wu": "wuh",
    "yah": "yuh", "ya": "yuh", "yu": "yuh",
    "zah": "zuh", "za": "zuh", "zu": "zuh", "zzzz": "zzz", "buzz": "zzz",
    "aa": "aah", "ahh": "aah", "aaa": "aah",
    "ehh": "eh", "eee": "eh",
    "ihh": "ih", "iii": "ih", "it": "ih",
    "ooh": "ohh", "aww": "ohh", "ooo": "ohh",
    "uhh": "uh", "uhm": "uh", "ugh": "uh",
    "ks": "ks", "ex": "ks", "kss": "ks", "sk": "ks",
}
# Teen numbers are the ones a recognizer gets wrong most: "thirteen" comes back
# as "thirty", "fourteen" as "forty", and so on. The mapping is only applied
# when the target is one of the shape's accepted forms, so a `number_0_10`
# question can never be answered with a teen.
_NUMBER_HOMOPHONES = {
    "for": "4", "fore": "4", "to": "2", "too": "2", "won": "1", "ate": "8",
    "tree": "3", "free": "3", "fife": "5", "sicks": "6", "nein": "9",
    "thirty": "13", "forty": "14", "fourty": "14", "fifty": "15", "sixty": "16",
    "seventy": "17", "eighty": "18", "ninety": "19", "twenteen": "20",
    "tin": "10", "elephant": "11", "twelfth": "12",
}
_EXTRA_FILLERS = frozenset({"well", "please", "reachy", "hey", "okay", "ok", "mmm"} - {"mmm"})
_PREFIXES: tuple[tuple[str, ...], ...] = (
    ("i", "think", "it's"), ("i", "think", "its"), ("i", "think", "it", "is"), ("i", "think"),
    ("the", "answer", "is"), ("the", "number", "is"), ("the", "letter", "is"), ("the", "sound", "is"),
    ("my", "answer", "is"), ("it's", "a"), ("it's", "an"), ("its", "a"), ("it", "is", "a"),
    ("it's",), ("its",), ("it", "is"), ("that's",), ("that", "is"), ("is", "it"), ("maybe",), ("probably",),
    ("i", "know"), ("i", "say"), ("i", "said"), ("the",), ("a",), ("an",), ("number",), ("letter",), ("sound",),
    ("hey", "reachy"), ("reachy",),
)
_SUFFIXES: tuple[tuple[str, ...], ...] = (
    ("i", "think"), ("maybe",), ("right",), ("reachy",), ("please",), ("question", "mark"), ("yeah",), ("i", "guess"),
)
_REPEAT_PHRASES: tuple[tuple[str, ...], ...] = (
    ("say", "it", "again"), ("say", "that", "again"), ("say", "again"), ("one", "more", "time"),
    ("i", "didn't", "hear"), ("i", "did", "not", "hear"), ("didn't", "hear"), ("what", "did", "you", "say"),
    ("hear", "it", "again"), ("say", "it", "one", "more", "time"), ("again",), ("repeat",), ("pardon",), ("huh",),
    ("what", "was", "that"), ("can", "you", "say", "it", "again"), ("tell", "me", "again"), ("what", "did", "you", "say"),
)
_HELP_PHRASES: tuple[tuple[str, ...], ...] = (
    ("i", "don't", "know"), ("i", "dont", "know"), ("i", "do", "not", "know"), ("don't", "know"), ("dunno",),
    ("help",), ("help", "me"), ("i", "need", "help"), ("i", "forget"), ("i", "forgot"), ("no", "idea"), ("hint",),
    ("give", "me", "a", "hint"), ("i", "can't"), ("i", "cant"), ("too", "hard"), ("i", "don't", "remember"),
    ("not", "sure"), ("i'm", "not", "sure"), ("i", "give", "up"), ("what", "is", "it"), ("tell", "me"),
)
# Ordinals a child uses to pick a displayed choice card; only whole utterances
# match, and only when the named-choice question offers that position.
_ORDINALS: tuple[tuple[tuple[str, ...], int], ...] = (
    (("first",), 0), (("first", "one"), 0), (("number", "one"), 0), (("one",), 0), (("1",), 0), (("first", "choice"), 0),
    (("second",), 1), (("second", "one"), 1), (("number", "two"), 1), (("two",), 1), (("2",), 1), (("second", "choice"), 1),
    (("middle",), 1), (("middle", "one"), 1),
    (("third",), 2), (("third", "one"), 2), (("number", "three"), 2), (("three",), 2), (("3",), 2), (("third", "choice"), 2),
    (("last",), -1), (("last", "one"), -1),
)
_NAME_SIMILARITY = 0.8
_NAME_MIN_LENGTH = 4
_YES = frozenset({"yes", "yeah", "yep", "yup", "yah", "ya", "right", "correct", "uh-huh", "uhhuh", "mhm", "mm-hmm", "mmhmm", "sure", "okay", "ok", "yes!", "yea", "true"})
_NO = frozenset({"no", "nope", "nah", "wrong", "not", "nuh-uh", "nuhuh", "uh-uh", "uhuh", "incorrect", "false", "didn't"})


class InterpreterError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Interpretation:
    intent: str
    candidate: str = ""
    confidence: float = 0.0
    source: str = "rules"

    def __post_init__(self) -> None:
        if self.intent not in INTENTS:
            raise ValueError("Interpretation intent must be answer, repeat, help, or unclear")
        if self.source not in SOURCES:
            raise ValueError("Interpretation source must be rules or model")
        if not isinstance(self.candidate, str) or len(self.candidate) > MAX_CANDIDATE or _CONTROL.search(self.candidate):
            raise ValueError("Interpretation candidate must be a short plain string")
        if isinstance(self.confidence, bool) or not isinstance(self.confidence, (int, float)) or not 0.0 <= float(self.confidence) <= 1.0:
            raise ValueError("Interpretation confidence must be between 0 and 1")
        if self.intent == "answer" and not self.candidate:
            raise ValueError("An answer interpretation needs a candidate")

    def public_dict(self) -> dict[str, Any]:
        return {"intent": self.intent, "candidate": self.candidate, "confidence": round(float(self.confidence), 3), "source": self.source}


class AnswerInterpreterPort(ABC):
    @abstractmethod
    def interpret(self, transcript: str, shape: str, accepted: Sequence[str]) -> Interpretation:
        """Classify one bounded transcript for one answer shape; never sees the expected answer."""
        raise NotImplementedError

    def describe(self) -> dict[str, Any]:
        return {"interpreter": "rules"}


def _check_inputs(transcript: str, shape: str) -> None:
    if not isinstance(transcript, str) or len(transcript) > MAX_TRANSCRIPT:
        raise ValueError(f"Transcript must be a string of at most {MAX_TRANSCRIPT} characters")
    if shape not in SHAPES:
        raise ValueError(f"Unknown answer shape: {shape}")


def tokens_of(text: str) -> list[str]:
    return [token for token in _SPLIT.split(text.casefold().replace("’", "'")) if token and _TOKEN.fullmatch(token)]


def _strip_phrases(tokens: list[str], phrases: tuple[tuple[str, ...], ...], *, leading: bool) -> list[str]:
    changed = True
    while changed and tokens:
        changed = False
        for phrase in sorted(phrases, key=len, reverse=True):
            size = len(phrase)
            if leading and tuple(tokens[:size]) == phrase and len(tokens) > size:
                tokens = tokens[size:]
                changed = True
                break
            if not leading and tuple(tokens[-size:]) == phrase and len(tokens) > size:
                tokens = tokens[:-size]
                changed = True
                break
    return tokens


def _contains_phrase(tokens: list[str], phrases: tuple[tuple[str, ...], ...]) -> bool:
    for phrase in phrases:
        size = len(phrase)
        for index in range(len(tokens) - size + 1):
            if tuple(tokens[index:index + size]) == phrase:
                return True
    return False


def canonical_candidate(token: str, shape: str, accepted: Sequence[str]) -> str | None:
    """Map one spoken token onto a canonical accepted form for the shape, or None."""
    word = token.casefold().strip()
    if not word:
        return None
    accepted_by_fold = {form.casefold(): form for form in accepted}
    if shape in NUMBER_SHAPES:
        if word.isdigit() and word in accepted_by_fold:
            return accepted_by_fold[word]
        if word in NUMBER_BY_WORD and NUMBER_BY_WORD[word] in accepted_by_fold:
            return NUMBER_BY_WORD[word]
        return None
    if shape in {LETTER, CVC_WORD}:
        if len(word) == 1 and word.isalpha() and word.upper() in accepted:
            return word.upper()
        letter = _LETTER_BY_NAME.get(word)
        return letter if letter in accepted else None
    if shape in {LETTER_SOUND, BEGINNING_SOUND}:
        if word in accepted_by_fold:
            return accepted_by_fold[word]
        rendered = _SOUND_RENDERINGS.get(word)
        if rendered is not None and rendered in accepted_by_fold:
            return accepted_by_fold[rendered]
        if len(word) >= 2 and len(set(word)) == 1 and word.isalpha():
            # "mmmm" collapses onto the longest reviewed alias made of that letter.
            matches = sorted((form for form in accepted if set(form.casefold()) == {word[0]}), key=len, reverse=True)
            if matches:
                return matches[0]
        if shape == BEGINNING_SOUND:
            letter = _LETTER_BY_NAME.get(word)
            if letter in accepted:
                return letter
        return None
    return None


def _name_phrases(form: str) -> list[tuple[str, ...]]:
    """The normalized word tuples that mean `form`: the name itself and its reviewed aliases."""
    phrases: list[tuple[str, ...]] = []
    for text in (form, *PLACE_ALIASES.get(form, ())):
        words = tuple(normalize_place(text).split())
        if words and words not in phrases:
            phrases.append(words)
    return phrases


def match_names(words: Sequence[str], accepted: Sequence[str]) -> tuple[list[str], int]:
    """Canonical forms named in `words` (in order of mention) and how many words were left over.

    Longest phrase wins at each position, so "New York City" is not read as
    "New York"; the same form mentioned twice counts once.
    """
    remaining = list(words)
    found: list[tuple[int, str]] = []
    covered = [False] * len(remaining)
    # Longest phrases first, so "Great Britain" is one match rather than
    # "Britain" plus a leftover word, and "New York City" beats "New York".
    phrases = sorted(
        ((phrase, form) for form in accepted for phrase in _name_phrases(form)),
        key=lambda item: len(item[0]), reverse=True,
    )
    for phrase, form in phrases:
        size = len(phrase)
        for start in range(len(remaining) - size + 1):
            if tuple(remaining[start:start + size]) == phrase and not any(covered[start:start + size]):
                for index in range(start, start + size):
                    covered[index] = True
                found.append((start, form))
    found.sort(key=lambda item: item[0])
    ordered: list[str] = []
    for _, form in found:
        if form not in ordered:
            ordered.append(form)
    leftovers = sum(1 for flag in covered if not flag)
    return ordered, leftovers


def _similar_name(words: Sequence[str], accepted: Sequence[str]) -> str | None:
    """A unique accepted form whose spelling is close to what was heard, or None."""
    heard = " ".join(words)
    if len(heard) < _NAME_MIN_LENGTH:
        return None
    best: tuple[float, str | None] = (0.0, None)
    tie = False
    for form in accepted:
        for phrase in _name_phrases(form):
            target = " ".join(phrase)
            if len(target) < _NAME_MIN_LENGTH:
                continue
            for size in range(1, len(words) + 1):
                for start in range(len(words) - size + 1):
                    window = " ".join(words[start:start + size])
                    ratio = SequenceMatcher(None, window, target).ratio()
                    if ratio > best[0]:
                        best = (ratio, form)
                        tie = False
                    elif ratio == best[0] and best[1] not in (None, form):
                        tie = True
    if best[0] >= _NAME_SIMILARITY and not tie:
        return best[1]
    return None


def _ordinal_choice(words: Sequence[str], accepted: Sequence[str]) -> str | None:
    for phrase, index in _ORDINALS:
        if tuple(words) != phrase:
            continue
        if "middle" in phrase and len(accepted) != 3:
            return None
        if index == -1:
            return accepted[-1] if accepted else None
        return accepted[index] if index < len(accepted) else None
    return None


class RuleInterpreter(AnswerInterpreterPort):
    """Deterministic child-phrasing rules; the first and usually only interpreter."""

    def interpret(self, transcript: str, shape: str, accepted: Sequence[str]) -> Interpretation:
        _check_inputs(transcript, shape)
        tokens = tokens_of(transcript)
        tokens = [token for token in tokens if token not in _EXTRA_FILLERS]
        content = [token for token in tokens if token not in _FILLERS]
        if not content and shape in {LETTER_SOUND, BEGINNING_SOUND} and tokens:
            # A lone "hmm" or "um" is the M sound when a sound is what was asked for.
            sounds = [canonical_candidate(token, shape, accepted) for token in tokens]
            if sounds and all(sounds) and len(set(sounds)) == 1:
                return Interpretation("answer", sounds[0], 0.85)
        if not content:
            return Interpretation("unclear")
        if _contains_phrase(content, _HELP_PHRASES):
            return Interpretation("help", confidence=0.95)
        if _contains_phrase(content, _REPEAT_PHRASES) or content == ["what"]:
            return Interpretation("repeat", confidence=0.95)
        stripped = _strip_phrases(content, _PREFIXES, leading=True)
        stripped = _strip_phrases(stripped, _SUFFIXES, leading=False)
        stripped = _apply_markers(stripped, _RESTART)
        stripped = _apply_markers(stripped, _CORRECTIONS)
        stripped = _strip_phrases(stripped, _PREFIXES, leading=True)
        if not stripped:
            return Interpretation("unclear")
        if shape == CVC_WORD:
            return self._interpret_spelling(stripped, accepted)
        if shape in NAME_SHAPES:
            return self._interpret_name(stripped, shape, accepted)
        candidates: list[str] = []
        leftovers = 0
        for token in stripped:
            candidate = canonical_candidate(token, shape, accepted)
            if candidate is None:
                leftovers += 1
            else:
                candidates.append(candidate)
        if not candidates and len(stripped) == 1 and shape in NUMBER_SHAPES:
            homophone = _NUMBER_HOMOPHONES.get(stripped[0])
            if homophone in accepted:
                return Interpretation("answer", homophone, 0.85)
        if not candidates:
            return Interpretation("unclear")
        distinct = []
        for candidate in candidates:
            if candidate not in distinct:
                distinct.append(candidate)
        if len(distinct) > 1:
            return Interpretation("answer", distinct[-1], 0.5)
        return Interpretation("answer", distinct[0], 0.95 if leftovers == 0 else 0.7)

    @staticmethod
    def _interpret_name(tokens: list[str], shape: str, accepted: Sequence[str]) -> Interpretation:
        """Named choices and place names: exact names, aliases, ordinals, then a close spelling."""
        words = normalize_place(" ".join(tokens)).split()
        if not words:
            return Interpretation("unclear")
        if shape == CHOICE_NAMED:
            ordinal = _ordinal_choice(words, accepted)
            if ordinal is not None:
                return Interpretation("answer", ordinal[:MAX_CANDIDATE], 0.9)
        named, leftovers = match_names(words, accepted)
        if len(named) > 1:
            return Interpretation("answer", named[-1][:MAX_CANDIDATE], 0.5)
        if len(named) == 1:
            return Interpretation("answer", named[0][:MAX_CANDIDATE], 0.95 if leftovers == 0 else 0.7)
        similar = _similar_name(words, accepted)
        if similar is not None:
            return Interpretation("answer", similar[:MAX_CANDIDATE], 0.7)
        return Interpretation("unclear")

    @staticmethod
    def _interpret_spelling(tokens: list[str], accepted: Sequence[str]) -> Interpretation:
        letters: list[str] = []
        for token in tokens:
            letter = canonical_candidate(token, CVC_WORD, accepted)
            if letter is None:
                letters = []
                break
            letters.append(letter)
        collapsed: list[str] = []
        for letter in letters:
            if not collapsed or collapsed[-1] != letter:
                collapsed.append(letter)
        if len(collapsed) >= 2:
            return Interpretation("answer", "".join(collapsed)[:MAX_CANDIDATE], 0.95 if len(collapsed) == len(letters) else 0.85)
        if len(collapsed) == 1:
            # One letter of a word spelled across several turns; the turn loop joins them.
            return Interpretation("answer", collapsed[0], 0.85)
        if len(tokens) == 1 and tokens[0].isalpha() and 2 <= len(tokens[0]) <= 8 and (tokens[0],) not in _PREFIXES:
            # The child said the whole word instead of spelling it; the scorer decides.
            return Interpretation("answer", tokens[0].upper(), 0.7)
        return Interpretation("unclear")


def interpret_yes_no(transcript: str) -> str:
    """`yes`, `no`, or `unclear` for a short confirmation reply; deterministic."""
    if not isinstance(transcript, str) or len(transcript) > MAX_TRANSCRIPT:
        raise ValueError("Transcript must be a bounded string")
    tokens = [token for token in tokens_of(transcript) if token not in _FILLERS]
    if not tokens:
        return "unclear"
    said_yes = any(token in _YES for token in tokens) or tuple(tokens[:2]) in {("that's", "right"), ("i", "did")}
    said_no = any(token in _NO for token in tokens) or _contains_phrase(tokens, (("i", "didn't"), ("i", "did", "not")))
    if said_yes and not said_no:
        return "yes"
    if said_no and not said_yes:
        return "no"
    return "unclear"


class FakeInterpreter(AnswerInterpreterPort):
    """Scripted results for tests; records what it was asked without any expected answer."""

    def __init__(self, results: Sequence[Interpretation] | None = None, *, fallback: AnswerInterpreterPort | None = None) -> None:
        self.results = list(results or [])
        self.fallback = fallback or RuleInterpreter()
        self.calls: list[tuple[str, str, tuple[str, ...]]] = []

    def interpret(self, transcript: str, shape: str, accepted: Sequence[str]) -> Interpretation:
        _check_inputs(transcript, shape)
        self.calls.append((transcript, shape, tuple(accepted)))
        if self.results:
            return self.results.pop(0)
        return self.fallback.interpret(transcript, shape, accepted)

    def describe(self) -> dict[str, Any]:
        return {"interpreter": "fake", "calls": len(self.calls)}


SYSTEM_PROMPT = (
    "You help a learning robot understand what a four-year-old said. You receive a speech "
    "transcript of the child's reply, the kind of answer the question expects, and the list of "
    "acceptable answer values. Decide the child's intent: 'answer' when they gave an answer, "
    "'repeat' when they asked to hear the question again, 'help' when they asked for help or "
    "said they do not know, or 'unclear'. For 'answer', copy exactly one value from the "
    "acceptable list into 'candidate' (empty otherwise). Never guess which value is correct; "
    "choose only what the child most likely said. 'confidence' is your certainty from 0 to 1. "
    "Reply with JSON only."
)
RESPONSE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "intent": {"type": "string", "enum": list(INTENTS)},
        "candidate": {"type": "string"},
        "confidence": {"type": "number"},
    },
    "required": ["intent", "candidate", "confidence"],
}
Opener = Callable[[urllib.request.Request, float], bytes]


def _default_opener(request: urllib.request.Request, timeout: float) -> bytes:
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


class MuseSparkInterpreter(AnswerInterpreterPort):
    """One chat completion per unsure transcript against the Meta Model API."""

    def __init__(
        self,
        *,
        api_key: str,
        url: str = DEFAULT_MODEL_URL,
        model: str = DEFAULT_MODEL,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        reasoning_effort: str = "minimal",
        opener: Opener | None = None,
    ) -> None:
        if not isinstance(api_key, str) or not api_key.strip() or any(char.isspace() for char in api_key):
            raise ValueError("Model API key is required and cannot contain whitespace")
        if not (url.startswith("https://") or url.startswith("http://127.0.0.1") or url.startswith("http://localhost")):
            raise ValueError("Model URL must be https:// (or a loopback http:// test server)")
        if not 0.5 <= float(timeout_seconds) <= 10.0:
            raise ValueError("Model timeout must be between 0.5 and 10 seconds")
        if isinstance(max_tokens, bool) or not 16 <= int(max_tokens) <= 2000:
            raise ValueError("Model max_tokens must be between 16 and 2000")
        if "contributor" in model.casefold():
            raise ValueError("Contributor model tiers are not allowed")
        self._api_key = api_key
        self.url = url
        self.model = model
        self.timeout_seconds = float(timeout_seconds)
        self.max_tokens = int(max_tokens)
        self.reasoning_effort = reasoning_effort
        self._opener = opener or _default_opener
        self.calls = 0
        self.failures = 0
        self.last_error: str | None = None
        self.last_latency_seconds: float | None = None
        self.response_shape: dict[str, Any] | None = None

    def interpret(self, transcript: str, shape: str, accepted: Sequence[str]) -> Interpretation:
        _check_inputs(transcript, shape)
        cleaned = _CONTROL.sub("", transcript).strip()[:MAX_TRANSCRIPT]
        body = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "temperature": 0,
            "reasoning_effort": self.reasoning_effort,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps({"transcript": cleaned, "answer_shape": shape, "acceptable_values": list(accepted)}, ensure_ascii=False)},
            ],
            "response_format": {"type": "json_schema", "json_schema": {"name": "answer_interpretation", "schema": RESPONSE_SCHEMA}},
        }
        request = urllib.request.Request(
            self.url,
            data=json.dumps(body).encode("utf-8"),
            method="POST",
            headers={"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"},
        )
        self.calls += 1
        started = time.monotonic()
        try:
            raw = self._opener(request, self.timeout_seconds)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:120] if exc.fp else ""
            raise self._fail(f"Model request failed ({exc.code}): {detail}") from None
        except Exception as exc:  # noqa: BLE001 - timeouts, connection errors, anything
            raise self._fail(f"Model request failed: {exc}") from None
        finally:
            self.last_latency_seconds = round(time.monotonic() - started, 3)
        try:
            payload = json.loads(raw)
            self.response_shape = _shape_of(payload)
            choice = payload["choices"][0]
            content = choice["message"]["content"]
            if content is None:
                raise ValueError(f"no content (finish_reason={choice.get('finish_reason')})")
            parsed = json.loads(content)
            intent = str(parsed.get("intent", "unclear"))
            candidate_text = str(parsed.get("candidate", ""))[:MAX_CANDIDATE]
            confidence = float(parsed.get("confidence", 0.0))
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise self._fail(f"Model reply was not usable: {exc}") from None
        confidence = max(0.0, min(1.0, confidence)) if confidence == confidence else 0.0
        if intent not in INTENTS:
            intent = "unclear"
        candidate = ""
        if intent == "answer":
            candidate = _canonical_model_candidate(candidate_text, shape, accepted) or ""
            if not candidate:
                intent = "unclear"
                confidence = 0.0
        self.last_error = None
        return Interpretation(intent, candidate, confidence if intent != "unclear" else 0.0, "model")

    def describe(self) -> dict[str, Any]:
        return {
            "interpreter": "model",
            "provider": "muse_spark",
            "model": self.model,
            "timeout_seconds": self.timeout_seconds,
            "max_tokens": self.max_tokens,
            "calls": self.calls,
            "failures": self.failures,
            "last_error": self.last_error,
            "last_latency_seconds": self.last_latency_seconds,
            "response_shape": self.response_shape,
        }

    def _fail(self, detail: str) -> InterpreterError:
        self.failures += 1
        self.last_error = self._scrub(detail)[:160]
        return InterpreterError(self.last_error)

    def _scrub(self, detail: str) -> str:
        cleaned = detail.replace(self._api_key, "[redacted]")
        cleaned = re.sub(r"Bearer\s+\S+", "Bearer [redacted]", cleaned)
        cleaned = re.sub(r"https?://\S+", "[url]", cleaned)
        return _CONTROL.sub("", cleaned).strip()


def _canonical_model_candidate(text: str, shape: str, accepted: Sequence[str]) -> str | None:
    if shape in NAME_SHAPES:
        words = normalize_place(text).split()
        named, _ = match_names(words, accepted)
        if len(named) == 1:
            return named[0][:MAX_CANDIDATE]
        return None
    if shape == CVC_WORD:
        letters = [canonical_candidate(token, shape, accepted) for token in tokens_of(text)]
        if letters and all(letters):
            return "".join(letter for letter in letters if letter)[:MAX_CANDIDATE]
        word = text.strip()
        return word.upper()[:MAX_CANDIDATE] if word.isalpha() else None
    for token in tokens_of(text) or [text.strip()]:
        candidate = canonical_candidate(token, shape, accepted)
        if candidate is not None:
            return candidate
    return None


def _shape_of(value: Any) -> Any:
    """Field names only (never values) so an unexpected reply can be diagnosed."""
    if isinstance(value, dict):
        return {str(key)[:32]: _shape_of(item) for key, item in list(value.items())[:16]}
    if isinstance(value, list):
        return [_shape_of(value[0])] if value else []
    return type(value).__name__


class RulesFirstInterpreter(AnswerInterpreterPort):
    """Rules decide when they are sure; the model only sees the residue."""

    def __init__(self, rules: AnswerInterpreterPort, model: AnswerInterpreterPort | None, *, sure_threshold: float = 0.8) -> None:
        if not 0.0 <= float(sure_threshold) <= 1.0:
            raise ValueError("sure_threshold must be between 0 and 1")
        self.rules = rules
        self.model = model
        self.sure_threshold = float(sure_threshold)
        self.model_calls = 0
        self.model_used = 0

    def interpret(self, transcript: str, shape: str, accepted: Sequence[str]) -> Interpretation:
        result = self.rules.interpret(transcript, shape, accepted)
        if self.model is None or (result.intent != "unclear" and result.confidence >= self.sure_threshold):
            return result
        self.model_calls += 1
        try:
            modelled = self.model.interpret(transcript, shape, accepted)
        except Exception:  # noqa: BLE001 - any model failure falls back to the rules result
            return result
        if modelled.intent == "unclear":
            return result
        self.model_used += 1
        return modelled

    def describe(self) -> dict[str, Any]:
        return {
            "interpreter": "rules_first",
            "sure_threshold": self.sure_threshold,
            "model": self.model.describe() if self.model is not None else None,
            "model_calls": self.model_calls,
            "model_used": self.model_used,
        }


__all__ = [
    "INTENTS", "SOURCES", "Interpretation", "AnswerInterpreterPort", "RuleInterpreter", "FakeInterpreter",
    "MuseSparkInterpreter", "RulesFirstInterpreter", "InterpreterError", "interpret_yes_no", "canonical_candidate",
    "match_names", "tokens_of", "SYSTEM_PROMPT", "RESPONSE_SCHEMA", "DEFAULT_MODEL", "DEFAULT_MODEL_URL",
]
