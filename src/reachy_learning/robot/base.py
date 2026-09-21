from __future__ import annotations

from abc import ABC, abstractmethod

from .behaviors import RobotBehavior


class RobotPort(ABC):
    @property
    @abstractmethod
    def current_behavior(self) -> RobotBehavior:
        raise NotImplementedError

    @abstractmethod
    def perform(self, behavior: RobotBehavior) -> None:
        """Perform a named behavior; lesson code never supplies coordinates."""
        raise NotImplementedError

    def close(self) -> None:
        """Release adapter resources when present."""
