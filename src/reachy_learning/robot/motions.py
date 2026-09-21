from __future__ import annotations

from dataclasses import dataclass

from .behaviors import RobotBehavior


@dataclass(frozen=True, slots=True)
class BehaviorMotion:
    """Bounded raw target for one named behavior; lesson code never sees this."""

    head_z_mm: float = 0.0
    head_roll_degrees: float = 0.0
    head_pitch_degrees: float = 0.0
    antennas_rad: tuple[float, float] = (0.0, 0.0)
    head_yaw_degrees: float = 0.0

    def scaled(self, scale: float) -> "BehaviorMotion":
        if not 0.0 <= scale <= 1.0:
            raise ValueError("Motion scale must be between 0 and 1")
        return BehaviorMotion(
            head_z_mm=self.head_z_mm * scale,
            head_roll_degrees=self.head_roll_degrees * scale,
            head_pitch_degrees=self.head_pitch_degrees * scale,
            antennas_rad=(self.antennas_rad[0] * scale, self.antennas_rad[1] * scale),
            head_yaw_degrees=self.head_yaw_degrees * scale,
        )


# Shared by the MuJoCo and physical adapters. Amplitudes are deliberately small:
# at most 12 mm of lift, 9 degrees of tilt, and about 29 degrees of antenna swing.
BEHAVIOR_MOTIONS: dict[RobotBehavior, BehaviorMotion] = {
    RobotBehavior.IDLE: BehaviorMotion(),
    RobotBehavior.NOTICE: BehaviorMotion(head_z_mm=8, antennas_rad=(0.25, -0.25)),
    RobotBehavior.LISTEN: BehaviorMotion(head_pitch_degrees=6, antennas_rad=(0.1, -0.1)),
    RobotBehavior.THINKING: BehaviorMotion(head_roll_degrees=7, antennas_rad=(0.2, 0.0)),
    RobotBehavior.SUCCESS: BehaviorMotion(head_z_mm=10, antennas_rad=(0.45, -0.45)),
    RobotBehavior.ENCOURAGE: BehaviorMotion(head_roll_degrees=-5, antennas_rad=(0.15, -0.15)),
    RobotBehavior.CONFUSED: BehaviorMotion(head_roll_degrees=9, antennas_rad=(0.0, 0.25)),
    RobotBehavior.CELEBRATE: BehaviorMotion(head_z_mm=12, antennas_rad=(0.5, -0.5)),
    RobotBehavior.GOODBYE: BehaviorMotion(head_pitch_degrees=8, antennas_rad=(-0.2, 0.2)),
}

# Opt-in "expressive" profile (REACHY_BUDDY_MOTION_PROFILE=expressive): the
# same named behaviors with fuller head tilts and antenna swings, still inside
# the hard limits below. The default profile above is unchanged.
EXPRESSIVE_BEHAVIOR_MOTIONS: dict[RobotBehavior, BehaviorMotion] = {
    RobotBehavior.IDLE: BehaviorMotion(),
    RobotBehavior.NOTICE: BehaviorMotion(head_z_mm=10, head_pitch_degrees=-3, antennas_rad=(0.35, -0.35)),
    RobotBehavior.LISTEN: BehaviorMotion(head_roll_degrees=4, head_pitch_degrees=8, antennas_rad=(0.2, -0.05)),
    RobotBehavior.THINKING: BehaviorMotion(head_roll_degrees=9, head_pitch_degrees=-4, antennas_rad=(0.35, 0.05)),
    RobotBehavior.SUCCESS: BehaviorMotion(head_z_mm=12, antennas_rad=(0.5, -0.5)),
    RobotBehavior.ENCOURAGE: BehaviorMotion(head_roll_degrees=-7, head_pitch_degrees=5, antennas_rad=(0.3, -0.3)),
    RobotBehavior.CONFUSED: BehaviorMotion(head_roll_degrees=9, head_pitch_degrees=6, antennas_rad=(-0.1, 0.4)),
    RobotBehavior.CELEBRATE: BehaviorMotion(head_z_mm=12, head_roll_degrees=5, antennas_rad=(0.5, -0.5)),
    RobotBehavior.GOODBYE: BehaviorMotion(head_z_mm=-6, head_pitch_degrees=9, antennas_rad=(-0.35, 0.35)),
}

MOTION_PROFILES: dict[str, dict[RobotBehavior, BehaviorMotion]] = {
    "default": BEHAVIOR_MOTIONS,
    "expressive": EXPRESSIVE_BEHAVIOR_MOTIONS,
}
DEFAULT_MOTION_PROFILE = "default"

# Neutral antenna joint offset used by the official SDK's INIT pose (reachy-mini
# 1.10.0 INIT_ANTENNAS_JOINT_POSITIONS): about 10 degrees to reduce shaking.
INIT_ANTENNAS_RAD = (-0.1745, 0.1745)

MAX_HEAD_Z_MM = 12.0
MAX_HEAD_DEGREES = 9.0
MAX_ANTENNA_RAD = 0.5


@dataclass(frozen=True, slots=True)
class TrackingLimits:
    """How far face tracking may turn the head away from the behavior's pose."""

    yaw_degrees: float
    pitch_degrees: float


# Face tracking (presence branch) composes a bounded yaw/pitch offset on top of
# the current behavior's pose. The default profile keeps the pitch inside the
# behavior table's 9 degrees; the expressive profile allows a little more.
TRACKING_LIMITS: dict[str, TrackingLimits] = {
    "default": TrackingLimits(yaw_degrees=20.0, pitch_degrees=9.0),
    "expressive": TrackingLimits(yaw_degrees=30.0, pitch_degrees=12.0),
}
MAX_TRACKING_YAW_DEGREES = 30.0
MAX_TRACKING_PITCH_DEGREES = 12.0

# Idle life (presence branch): tiny procedural motions played between lesson
# events, each a sequence of (target, seconds) steps starting and ending at
# neutral. Every target stays inside the default behavior limits above, and a
# step never lasts longer than 0.6 s so a lesson action interrupts it quickly.
IdleStep = tuple[BehaviorMotion, float]
IDLE_MOTIONS: dict[str, tuple[IdleStep, ...]] = {
    "breath": (
        (BehaviorMotion(head_z_mm=3.0), 0.6),
        (BehaviorMotion(head_z_mm=3.0), 0.4),
        (BehaviorMotion(), 0.6),
    ),
    "look_left": (
        (BehaviorMotion(head_yaw_degrees=8.0), 0.6),
        (BehaviorMotion(head_yaw_degrees=8.0), 0.6),
        (BehaviorMotion(), 0.6),
    ),
    "look_right": (
        (BehaviorMotion(head_yaw_degrees=-8.0), 0.6),
        (BehaviorMotion(head_yaw_degrees=-8.0), 0.6),
        (BehaviorMotion(), 0.6),
    ),
    "antenna_flick": (
        (BehaviorMotion(antennas_rad=(0.2, -0.05)), 0.25),
        (BehaviorMotion(antennas_rad=(0.0, 0.0)), 0.25),
        (BehaviorMotion(antennas_rad=(0.05, -0.2)), 0.25),
        (BehaviorMotion(), 0.3),
    ),
    "tilt": (
        (BehaviorMotion(head_roll_degrees=5.0, head_pitch_degrees=-2.0), 0.6),
        (BehaviorMotion(head_roll_degrees=5.0, head_pitch_degrees=-2.0), 0.5),
        (BehaviorMotion(), 0.6),
    ),
}
MAX_IDLE_STEP_SECONDS = 0.6
MAX_IDLE_YAW_DEGREES = 10.0


def idle_motion(name: str) -> tuple[IdleStep, ...]:
    steps = IDLE_MOTIONS[name]
    for motion, seconds in steps:
        assert abs(motion.head_z_mm) <= MAX_HEAD_Z_MM
        assert abs(motion.head_roll_degrees) <= MAX_HEAD_DEGREES
        assert abs(motion.head_pitch_degrees) <= MAX_HEAD_DEGREES
        assert abs(motion.head_yaw_degrees) <= MAX_IDLE_YAW_DEGREES
        assert all(abs(value) <= MAX_ANTENNA_RAD for value in motion.antennas_rad)
        assert 0.0 < seconds <= MAX_IDLE_STEP_SECONDS
    assert steps[-1][0] == BehaviorMotion()
    return steps


def tracking_limits(profile: str = DEFAULT_MOTION_PROFILE) -> TrackingLimits:
    if profile not in TRACKING_LIMITS:
        raise ValueError(f"Unknown motion profile: {profile}")
    limits = TRACKING_LIMITS[profile]
    assert 0.0 < limits.yaw_degrees <= MAX_TRACKING_YAW_DEGREES
    assert 0.0 < limits.pitch_degrees <= MAX_TRACKING_PITCH_DEGREES
    return limits


def motion_for(
    behavior: RobotBehavior, *, scale: float = 1.0, profile: str = DEFAULT_MOTION_PROFILE
) -> BehaviorMotion:
    if not isinstance(behavior, RobotBehavior):
        raise ValueError("Robot motion requires a named RobotBehavior")
    if profile not in MOTION_PROFILES:
        raise ValueError(f"Unknown motion profile: {profile}")
    motion = MOTION_PROFILES[profile][behavior].scaled(scale)
    assert abs(motion.head_z_mm) <= MAX_HEAD_Z_MM
    assert abs(motion.head_roll_degrees) <= MAX_HEAD_DEGREES
    assert abs(motion.head_pitch_degrees) <= MAX_HEAD_DEGREES
    assert motion.head_yaw_degrees == 0.0  # behaviors never yaw; only tracking and idle do
    assert all(abs(value) <= MAX_ANTENNA_RAD for value in motion.antennas_rad)
    return motion
