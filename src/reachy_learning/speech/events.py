"""Normalized streaming-speech events.

Every speech provider (mock today; a cloud or on-device streaming recognizer
later) is reduced to this small, strictly validated union before anything
else in the application sees it. Provider names, raw payloads, model
identifiers, timestamps, and audio never appear here.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import re
from typing import Any, Union


MAX_TRANSCRIPT_CHARS = 320
MAX_SPEAKER_ID_CHARS = 32
MAX_ERROR_CHARS = 160
MAX_SEQUENCE = 1_000_000

_SPEAKER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,31}$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class SpeechEventType(StrEnum):
    PARTIAL_TRANSCRIPT = "partial_transcript"
    FINAL_TRANSCRIPT = "final_transcript"
    SPEECH_STARTED = "speech_started"
    SPEECH_ENDED = "speech_ended"
    ERROR = "error"


def _check_sequence(sequence: int) -> None:
    if isinstance(sequence, bool) or not isinstance(sequence, int) or not 0 <= sequence <= MAX_SEQUENCE:
        raise ValueError("Speech event sequence must be an integer from 0 to 1000000")


def _check_speaker(speaker_id: str | None) -> None:
    if speaker_id is None:
        return
    if not isinstance(speaker_id, str) or _SPEAKER_ID.fullmatch(speaker_id) is None:
        raise ValueError("Speech speaker_id must be a short token")


def _check_text(text: str, *, allow_empty: bool) -> None:
    if not isinstance(text, str):
        raise ValueError("Speech transcript text must be a string")
    if len(text) > MAX_TRANSCRIPT_CHARS:
        raise ValueError(f"Speech transcript exceeds {MAX_TRANSCRIPT_CHARS} characters")
    if text != text.strip():
        raise ValueError("Speech transcript text cannot have surrounding whitespace")
    if not allow_empty and not text:
        raise ValueError("Speech transcript text cannot be empty")
    if _CONTROL.search(text) or "<" in text or ">" in text:
        raise ValueError("Speech transcript text contains unsafe characters")


@dataclass(frozen=True, slots=True)
class PartialTranscript:
    sequence: int
    text: str
    speaker_id: str | None = None
    type: SpeechEventType = SpeechEventType.PARTIAL_TRANSCRIPT

    def __post_init__(self) -> None:
        _check_sequence(self.sequence)
        _check_text(self.text, allow_empty=True)
        _check_speaker(self.speaker_id)
        if self.type is not SpeechEventType.PARTIAL_TRANSCRIPT:
            raise ValueError("Wrong event type")

    def public_dict(self) -> dict[str, Any]:
        return {"type": self.type.value, "sequence": self.sequence, "text": self.text, "speaker_id": self.speaker_id}


@dataclass(frozen=True, slots=True)
class FinalTranscript:
    sequence: int
    text: str
    speaker_id: str | None = None
    type: SpeechEventType = SpeechEventType.FINAL_TRANSCRIPT

    def __post_init__(self) -> None:
        _check_sequence(self.sequence)
        _check_text(self.text, allow_empty=False)
        _check_speaker(self.speaker_id)
        if self.type is not SpeechEventType.FINAL_TRANSCRIPT:
            raise ValueError("Wrong event type")

    def public_dict(self) -> dict[str, Any]:
        return {"type": self.type.value, "sequence": self.sequence, "text": self.text, "speaker_id": self.speaker_id}


@dataclass(frozen=True, slots=True)
class SpeechStarted:
    sequence: int
    speaker_id: str | None = None
    type: SpeechEventType = SpeechEventType.SPEECH_STARTED

    def __post_init__(self) -> None:
        _check_sequence(self.sequence)
        _check_speaker(self.speaker_id)
        if self.type is not SpeechEventType.SPEECH_STARTED:
            raise ValueError("Wrong event type")

    def public_dict(self) -> dict[str, Any]:
        return {"type": self.type.value, "sequence": self.sequence, "speaker_id": self.speaker_id}


@dataclass(frozen=True, slots=True)
class SpeechEnded:
    sequence: int
    speaker_id: str | None = None
    type: SpeechEventType = SpeechEventType.SPEECH_ENDED

    def __post_init__(self) -> None:
        _check_sequence(self.sequence)
        _check_speaker(self.speaker_id)
        if self.type is not SpeechEventType.SPEECH_ENDED:
            raise ValueError("Wrong event type")

    def public_dict(self) -> dict[str, Any]:
        return {"type": self.type.value, "sequence": self.sequence, "speaker_id": self.speaker_id}


@dataclass(frozen=True, slots=True)
class SpeechError:
    sequence: int
    detail: str
    recoverable: bool = False
    type: SpeechEventType = SpeechEventType.ERROR

    def __post_init__(self) -> None:
        _check_sequence(self.sequence)
        if not isinstance(self.detail, str) or not self.detail.strip():
            raise ValueError("Speech error detail cannot be empty")
        if len(self.detail) > MAX_ERROR_CHARS:
            raise ValueError(f"Speech error detail exceeds {MAX_ERROR_CHARS} characters")
        if _CONTROL.search(self.detail) or "<" in self.detail or "://" in self.detail:
            raise ValueError("Speech error detail contains unsafe characters")
        if not isinstance(self.recoverable, bool):
            raise ValueError("Speech error recoverable flag must be a boolean")
        if self.type is not SpeechEventType.ERROR:
            raise ValueError("Wrong event type")

    def public_dict(self) -> dict[str, Any]:
        return {"type": self.type.value, "sequence": self.sequence, "detail": self.detail, "recoverable": self.recoverable}


SpeechEvent = Union[PartialTranscript, FinalTranscript, SpeechStarted, SpeechEnded, SpeechError]
SPEECH_EVENT_TYPES: tuple[type, ...] = (PartialTranscript, FinalTranscript, SpeechStarted, SpeechEnded, SpeechError)


def is_speech_event(value: object) -> bool:
    return isinstance(value, SPEECH_EVENT_TYPES)
