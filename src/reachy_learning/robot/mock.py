from __future__ import annotations

from .base import RobotPort
from .behaviors import RobotBehavior


class MockRobot(RobotPort):
    def __init__(self) -> None:
        self.behavior_log: list[RobotBehavior] = []
        self._current_behavior = RobotBehavior.IDLE

    @property
    def current_behavior(self) -> RobotBehavior:
        return self._current_behavior

    def perform(self, behavior: RobotBehavior) -> None:
        self._current_behavior = behavior
        self.behavior_log.append(behavior)

