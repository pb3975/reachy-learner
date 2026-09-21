from __future__ import annotations

from abc import ABC, abstractmethod


class ASLRecognizer(ABC):
    @abstractmethod
    def confirmed(self, expected_letter: str) -> bool:
        raise NotImplementedError

