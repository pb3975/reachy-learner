"""Deterministic normalizer that prepares a transcript for confirmation.

This never scores anything. It turns the way a young child actually talks to a
recognizer ("C... A... T", "C, C, A, T", "B, A, start over, C, A, T",
"four, um, no, five") into the text shown in the confirmation field. The
learner or parent still confirms it, and the existing deterministic answer
path still scores it.

Rules, applied in order:

1. Lower-case, split on pauses (commas, periods, ellipses, dashes, semicolons,
   question/exclamation marks, whitespace) and drop filler words.
2. "start over" / "start again" / "restart" discards everything before it.
3. A correction marker ("no", "wait", "sorry", "actually", "i mean") discards
   everything before it.
4. Consecutive repeats of the same token collapse to one.
5. If every remaining token is a single letter, they are joined as an
   upper-case spelling ("CAT"); otherwise the tokens are joined with spaces.
"""
from __future__ import annotations

import re


MAX_INPUT_CHARS = 320
MAX_OUTPUT_CHARS = 100

_FILLERS = frozenset({"um", "umm", "uh", "uhh", "uhm", "hmm", "hm", "er", "erm", "ah", "eh", "like", "so"})
_RESTART = (("start", "over"), ("start", "again"), ("restart",), ("begin", "again"))
_CORRECTIONS = (("i", "mean"), ("no",), ("nope",), ("wait",), ("sorry",), ("actually",), ("oops",))
_SPLIT = re.compile(r"[\s,.;:!?…\-–—]+")
_TOKEN = re.compile(r"^[a-z0-9']+$")


def _tokens(text: str) -> list[str]:
    return [token for token in _SPLIT.split(text.casefold()) if token and _TOKEN.fullmatch(token)]


def _apply_markers(tokens: list[str], markers: tuple[tuple[str, ...], ...]) -> list[str]:
    """Drop everything up to and including the last occurrence of any marker."""
    cut = 0
    index = 0
    while index < len(tokens):
        for marker in markers:
            size = len(marker)
            if tuple(tokens[index:index + size]) == marker:
                cut = index + size
                index += size - 1
                break
        index += 1
    return tokens[cut:]


_NEGATIONS = frozenset({"no", "nope", "nah", "not", "wrong"})


def negation_only(text: str) -> str:
    """The child's plain "no" (or "nope"), or an empty string.

    The correction rules above treat "no" as a marker that discards what came
    before it, so a reply that is only a negation would otherwise vanish. A
    yes/no confirmation needs it, so the gateway proposes it verbatim.
    """
    if not isinstance(text, str) or len(text) > MAX_INPUT_CHARS:
        return ""
    tokens = [token for token in _tokens(text) if token not in _FILLERS]
    if tokens and all(token in _NEGATIONS for token in tokens):
        return tokens[0]
    return ""


def normalize_for_confirmation(text: str) -> str:
    if not isinstance(text, str):
        raise ValueError("Transcript text must be a string")
    if len(text) > MAX_INPUT_CHARS:
        raise ValueError(f"Transcript exceeds {MAX_INPUT_CHARS} characters")
    tokens = _tokens(text)
    tokens = _apply_markers(tokens, _RESTART)
    tokens = _apply_markers(tokens, _CORRECTIONS)
    tokens = [token for token in tokens if token not in _FILLERS]
    collapsed: list[str] = []
    for token in tokens:
        if not collapsed or collapsed[-1] != token:
            collapsed.append(token)
    if not collapsed:
        return ""
    if all(len(token) == 1 and token.isalpha() for token in collapsed):
        result = "".join(collapsed).upper()
    else:
        result = " ".join(collapsed)
    return result[:MAX_OUTPUT_CHARS]
