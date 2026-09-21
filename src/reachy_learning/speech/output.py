from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from reachy_learning.robot.behaviors import RobotBehavior


class SpeechOutputPort(ABC):
    @abstractmethod
    def speak(self, text: str, *, revision: int | None = None, behavior: RobotBehavior | None = None) -> None:
        """Render one presentation event; owners that report lifecycle need its revision.

        `behavior` is the event's named robot behavior so an adapter may play a
        short sound cue around the speech; adapters without cues ignore it.
        """
        raise NotImplementedError

    @abstractmethod
    def snapshot(self) -> dict[str, Any]:
        raise NotImplementedError

    def presentation_transition(self, action: str, detail: str | None = None) -> bool:
        """Synchronize an adapter with its owning presentation lifecycle."""
        return True


class BrowserTextOrAudio(SpeechOutputPort):
    def __init__(self) -> None:
        self.latest_text = ""
        self.revision = 0

    def speak(self, text: str, *, revision: int | None = None, behavior: RobotBehavior | None = None) -> None:
        self.latest_text = text
        self.revision += 1

    def snapshot(self) -> dict[str, str | int]:
        return {"text": self.latest_text, "revision": self.revision}
