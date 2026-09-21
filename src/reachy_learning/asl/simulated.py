from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
import time
from typing import Callable


class SimulatedASLKind(StrEnum):
    UNAVAILABLE = "unavailable"
    NO_HAND = "no_hand"
    CANDIDATE_LETTER = "candidate_letter"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class SimulatedASLObservation:
    kind: SimulatedASLKind
    candidate_letter: str | None
    detail: str | None
    simulated: bool
    observed_monotonic: float


class SimulatedASLInput:
    """Connectivity-only ASL test input; it deliberately cannot confirm practice."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.latest = SimulatedASLObservation(SimulatedASLKind.UNAVAILABLE, None, None, True, clock())

    def observe(self, kind: SimulatedASLKind | str, *, candidate_letter: str | None = None, detail: str | None = None) -> SimulatedASLObservation:
        resolved = SimulatedASLKind(kind)
        if resolved is SimulatedASLKind.CANDIDATE_LETTER:
            if candidate_letter is None or len(candidate_letter) != 1 or candidate_letter.upper() not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
                raise ValueError("A simulated candidate must be one A-Z letter")
            candidate_letter = candidate_letter.upper()
        elif candidate_letter is not None:
            raise ValueError("Only candidate_letter observations may include a letter")
        if detail is not None and len(detail) > 160:
            raise ValueError("Simulated ASL detail is too long")
        self.latest = SimulatedASLObservation(resolved, candidate_letter, detail, True, self.clock())
        return self.latest

    def snapshot(self) -> dict[str, object]:
        value = asdict(self.latest)
        value["kind"] = self.latest.kind.value
        value.pop("observed_monotonic")
        return value
