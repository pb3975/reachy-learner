from __future__ import annotations

from abc import ABC, abstractmethod


class SpeechInputPort(ABC):
    @abstractmethod
    def read(self) -> str:
        raise NotImplementedError


class TextInput(SpeechInputPort):
    def __init__(self) -> None:
        self._pending = ""

    def submit(self, text: str) -> None:
        self._pending = text

    def read(self) -> str:
        value, self._pending = self._pending, ""
        return value

