from __future__ import annotations

from typing import Any

from .base import RobotPort
from .behaviors import RobotBehavior
from .motions import DEFAULT_MOTION_PROFILE, MOTION_PROFILES, motion_for


class MuJoCoReachyRobot(RobotPort):
    """Named-behavior adapter for an official Reachy Mini simulation daemon."""

    def __init__(self, *, motion_profile: str = DEFAULT_MOTION_PROFILE) -> None:
        if motion_profile not in MOTION_PROFILES:
            raise ValueError(f"Unknown motion profile: {motion_profile}")
        try:
            from reachy_mini import ReachyMini
        except ImportError as exc:
            raise RuntimeError(
                "Install the optional Reachy dependencies with `uv sync --extra reachy`."
            ) from exc
        self._mini: Any = ReachyMini(media_backend="no_media")
        self._current_behavior = RobotBehavior.IDLE
        self.motion_profile = motion_profile

    @property
    def current_behavior(self) -> RobotBehavior:
        return self._current_behavior

    def perform(self, behavior: RobotBehavior) -> None:
        from reachy_mini.utils import create_head_pose

        # Raw targets are deliberately contained in the shared motion table.
        motion = motion_for(behavior, profile=self.motion_profile)
        head = create_head_pose(
            z=motion.head_z_mm,
            roll=motion.head_roll_degrees,
            pitch=motion.head_pitch_degrees,
            mm=True,
            degrees=True,
        )
        self._mini.goto_target(head=head, antennas=list(motion.antennas_rad), duration=0.6)
        self._current_behavior = behavior

    def close(self) -> None:
        self._mini.__exit__(None, None, None)
