"""Recorded moves (emotes and dances) behind named behaviors and lesson moments.

Lesson code keeps asking for named behaviors. This module owns the allowlist
of recorded moves that may stand in for those behaviors at a lesson moment:

- `MoveCatalog` reads `<root>/index.json` written by
  `scripts/build_move_catalog.py` on the laptop from the two official Pollen
  Robotics datasets at pinned revisions. Every entry carries the dataset, the
  trajectory file, its SHA-256, the measured maxima (head lift, roll, pitch,
  yaw, body yaw, antenna swing), the duration, and an optional bounded sound.
  The catalog re-measures each trajectory when it loads and refuses a move
  whose recorded numbers disagree or exceed the hard bounds below, so the
  reviewed allowlist in `docs/robot-moves.md` is also enforced at runtime.
- `MoveSelector` picks a move for a lesson moment deterministically from a
  per-session seed, never the same move twice in a row.
- `MovePort` is what an adapter implements to play one entry (`sound=False`,
  the app plays sounds itself) and to cancel it; `FakeMovePlayer` backs the
  tests.

Nothing here talks to the network: the Pi only ever reads the shipped files.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum
import hashlib
import json
import math
from pathlib import Path
import random
import re
import sys
from array import array
from typing import Any, Callable

from reachy_learning.audio.ports import AudioClip

from .behaviors import RobotBehavior


class MoveMoment(StrEnum):
    QUESTION = "question"
    CORRECT = "correct"
    INCORRECT = "incorrect"
    HINT = "hint"
    BREAK = "break"
    CELEBRATE = "celebrate"
    SUMMARY = "summary"
    PROMPT = "prompt"
    IDLE = "idle"


# Which presentation event kinds are which lesson moment, and which named
# behavior each moment's move stands in for. A move only replaces the behavior
# it is listed with; any other behavior request cancels a running move.
MOMENT_BEHAVIORS: dict[MoveMoment, frozenset[RobotBehavior]] = {
    MoveMoment.QUESTION: frozenset({RobotBehavior.LISTEN}),
    MoveMoment.CORRECT: frozenset({RobotBehavior.SUCCESS}),
    MoveMoment.INCORRECT: frozenset({RobotBehavior.ENCOURAGE}),
    MoveMoment.HINT: frozenset({RobotBehavior.ENCOURAGE}),
    MoveMoment.BREAK: frozenset({RobotBehavior.ENCOURAGE, RobotBehavior.NOTICE}),
    MoveMoment.CELEBRATE: frozenset({RobotBehavior.CELEBRATE, RobotBehavior.SUCCESS, RobotBehavior.NOTICE}),
    MoveMoment.SUMMARY: frozenset({RobotBehavior.GOODBYE, RobotBehavior.CELEBRATE}),
    # Voice-turn lines (nudge, echo, confirmation question): motion only, so
    # the confirmation loop is never slowed down by a sound.
    MoveMoment.PROMPT: frozenset({RobotBehavior.LISTEN, RobotBehavior.NOTICE}),
    MoveMoment.IDLE: frozenset(),
}
MOMENT_SOUND: dict[MoveMoment, bool] = {moment: moment is not MoveMoment.PROMPT for moment in MoveMoment}

# Hard bounds for any recorded move that may play (the daemon enforces the
# hardware limits; this allowlist is ours). Chosen from the offline
# measurements in docs/robot-moves.md: they admit the reviewed emotes and
# dances and exclude the sleep/wake recordings (head 45 mm down).
MAX_MOVE_HEAD_Z_MM = 25.0
MAX_MOVE_ROLL_DEGREES = 30.0
MAX_MOVE_PITCH_DEGREES = 30.0
MAX_MOVE_YAW_DEGREES = 45.0
MAX_MOVE_BODY_YAW_DEGREES = 30.0
MAX_MOVE_ANTENNA_RAD = 3.2
MAX_MOVE_SECONDS = 8.0
MAX_MOVE_FRAMES = 1000
MAX_MOVE_SOUND_SECONDS = 4.0  # raised from 3 s on 2026-09-06 so celebrations and 'oh no' are heard in full
MAX_MOVE_SOUND_PEAK = 30_000
MAX_CATALOG_MOVES = 64
MEASUREMENT_TOLERANCE = 0.25
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_FILE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}\.(json|pcm)$")


@dataclass(frozen=True, slots=True)
class MoveMeasurement:
    """Maxima over the recorded frames; head values are absolute extremes."""

    head_z_mm: float
    roll_degrees: float
    pitch_degrees: float
    yaw_degrees: float
    body_yaw_degrees: float
    antenna_rad: float

    def within_bounds(self) -> bool:
        return (
            self.head_z_mm <= MAX_MOVE_HEAD_Z_MM
            and self.roll_degrees <= MAX_MOVE_ROLL_DEGREES
            and self.pitch_degrees <= MAX_MOVE_PITCH_DEGREES
            and self.yaw_degrees <= MAX_MOVE_YAW_DEGREES
            and self.body_yaw_degrees <= MAX_MOVE_BODY_YAW_DEGREES
            and self.antenna_rad <= MAX_MOVE_ANTENNA_RAD
        )

    def close_to(self, other: "MoveMeasurement", tolerance: float = MEASUREMENT_TOLERANCE) -> bool:
        return all(
            abs(getattr(self, name) - getattr(other, name)) <= tolerance
            for name in ("head_z_mm", "roll_degrees", "pitch_degrees", "yaw_degrees", "body_yaw_degrees", "antenna_rad")
        )

    def public_dict(self) -> dict[str, float]:
        return {
            "head_z_mm": round(self.head_z_mm, 1),
            "roll_degrees": round(self.roll_degrees, 1),
            "pitch_degrees": round(self.pitch_degrees, 1),
            "yaw_degrees": round(self.yaw_degrees, 1),
            "body_yaw_degrees": round(self.body_yaw_degrees, 1),
            "antenna_rad": round(self.antenna_rad, 2),
        }


@dataclass(frozen=True, slots=True)
class MoveEntry:
    name: str
    dataset: str
    file: str
    sha256: str
    duration_seconds: float
    measurement: MoveMeasurement
    sound: str | None
    sound_seconds: float
    description: str

    def public_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "dataset": self.dataset,
            "duration_seconds": round(self.duration_seconds, 2),
            "sound": self.sound is not None,
            "sound_seconds": round(self.sound_seconds, 2),
            "measurement": self.measurement.public_dict(),
            "description": self.description,
        }


def matrix_to_euler_degrees(matrix: list[list[float]]) -> tuple[float, float, float]:
    """Roll, pitch, yaw in degrees for a rotation matrix, matching scipy's `as_euler("xyz")`.

    The SDK's poses are R = Rz(yaw) · Ry(pitch) · Rx(roll); pure Python so the
    catalog can be validated on a machine without NumPy or SciPy.
    """
    r20 = max(-1.0, min(1.0, float(matrix[2][0])))
    pitch = math.atan2(-r20, math.hypot(float(matrix[2][1]), float(matrix[2][2])))
    if abs(abs(r20) - 1.0) < 1e-9:  # gimbal lock: fold everything into roll
        roll = math.atan2(-float(matrix[1][2]), float(matrix[1][1]))
        yaw = 0.0
    else:
        roll = math.atan2(float(matrix[2][1]), float(matrix[2][2]))
        yaw = math.atan2(float(matrix[1][0]), float(matrix[0][0]))
    return math.degrees(roll), math.degrees(pitch), math.degrees(yaw)


def measure_trajectory(move: dict[str, Any]) -> tuple[MoveMeasurement, float]:
    """Measure a recorded move dict (`time`, `set_target_data`) → (maxima, duration)."""
    times = move.get("time")
    frames = move.get("set_target_data")
    if not isinstance(times, list) or not isinstance(frames, list) or not frames or len(times) != len(frames):
        raise ValueError("Recorded move must have matching time and set_target_data lists")
    if len(frames) > MAX_MOVE_FRAMES:
        raise ValueError(f"Recorded move has more than {MAX_MOVE_FRAMES} frames")
    z = roll = pitch = yaw = body = antenna = 0.0
    for frame in frames:
        if not isinstance(frame, dict):
            raise ValueError("Recorded move frame is not an object")
        head = frame.get("head")
        antennas = frame.get("antennas")
        if (
            not isinstance(head, list)
            or len(head) != 4
            or any(not isinstance(row, list) or len(row) != 4 for row in head)
            or not isinstance(antennas, list)
            or len(antennas) != 2
        ):
            raise ValueError("Recorded move frame needs a 4x4 head pose and two antenna angles")
        z = max(z, abs(float(head[2][3])) * 1000.0)
        r, p, y = matrix_to_euler_degrees(head)
        roll, pitch, yaw = max(roll, abs(r)), max(pitch, abs(p)), max(yaw, abs(y))
        body = max(body, abs(math.degrees(float(frame.get("body_yaw") or 0.0))))
        antenna = max(antenna, abs(float(antennas[0])), abs(float(antennas[1])))
    duration = float(times[-1]) - float(times[0])
    if not 0.2 <= duration <= MAX_MOVE_SECONDS:
        raise ValueError(f"Recorded move must last between 0.2 and {MAX_MOVE_SECONDS:g} seconds")
    return MoveMeasurement(z, roll, pitch, yaw, body, antenna), duration


def _pcm_peak(pcm: bytes) -> int:
    samples = array("h", pcm[: len(pcm) - (len(pcm) % 2)])
    if sys.byteorder == "big":
        samples.byteswap()
    return max((abs(sample) for sample in samples), default=0)


class MoveCatalog:
    """The reviewed, shipped allowlist: `<root>/index.json` plus trajectories and sounds."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        index_path = self.root / "index.json"
        if not index_path.is_file():
            raise ValueError("Move catalog index is missing")
        index = json.loads(index_path.read_text(encoding="utf-8"))
        if not isinstance(index, dict) or index.get("version") != 1:
            raise ValueError("Unsupported move catalog index")
        rate = index.get("sample_rate")
        if isinstance(rate, bool) or not isinstance(rate, int) or not 8_000 <= rate <= 48_000:
            raise ValueError("Move catalog sample rate is out of range")
        self.sample_rate = rate
        datasets = index.get("datasets")
        if not isinstance(datasets, dict) or not datasets or len(datasets) > 4:
            raise ValueError("Move catalog must name its datasets")
        self.datasets: dict[str, dict[str, str]] = {}
        for name, facts in datasets.items():
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}/[A-Za-z0-9_.-]{1,64}", str(name)) or not isinstance(facts, dict):
                raise ValueError("Move catalog dataset entry is invalid")
            revision = str(facts.get("revision", ""))
            if not re.fullmatch(r"[0-9a-f]{40}", revision):
                raise ValueError(f"Move catalog dataset {name} needs a pinned 40-hex revision")
            self.datasets[str(name)] = {"revision": revision, "license": str(facts.get("license", ""))[:40]}
        moves = index.get("moves")
        if not isinstance(moves, dict) or not moves or len(moves) > MAX_CATALOG_MOVES:
            raise ValueError(f"Move catalog must list 1-{MAX_CATALOG_MOVES} moves")
        self._entries: dict[str, MoveEntry] = {}
        self._trajectories: dict[str, dict[str, Any]] = {}
        self._sounds: dict[str, AudioClip] = {}
        for name, raw in moves.items():
            self._entries[str(name)] = self._load_entry(str(name), raw)
        moments = index.get("moments")
        if not isinstance(moments, dict):
            raise ValueError("Move catalog must map moments to moves")
        self.moments: dict[MoveMoment, tuple[str, ...]] = {moment: () for moment in MoveMoment}
        for moment_name, names in moments.items():
            try:
                moment = MoveMoment(str(moment_name))
            except ValueError as exc:
                raise ValueError(f"Unknown move moment: {moment_name}") from exc
            if not isinstance(names, list) or len(names) > 16 or any(str(n) not in self._entries for n in names):
                raise ValueError(f"Move moment {moment.value} lists an unknown move")
            self.moments[moment] = tuple(dict.fromkeys(str(n) for n in names))

    def _load_entry(self, name: str, raw: Any) -> MoveEntry:
        if not _NAME.fullmatch(name) or not isinstance(raw, dict):
            raise ValueError(f"Move catalog entry {name!r} is invalid")
        dataset = str(raw.get("dataset", ""))
        if dataset not in self.datasets:
            raise ValueError(f"Move {name} names an unlisted dataset")
        file = str(raw.get("file", ""))
        if not _FILE.fullmatch(file) or not file.endswith(".json"):
            raise ValueError(f"Move {name} has an invalid trajectory file name")
        path = self.root / file
        if not path.is_file():
            raise ValueError(f"Move {name} trajectory is missing")
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if str(raw.get("sha256", "")) != digest:
            raise ValueError(f"Move {name} trajectory hash does not match the index")
        move = json.loads(data.decode("utf-8"))
        if not isinstance(move, dict):
            raise ValueError(f"Move {name} trajectory is not an object")
        measured, duration = measure_trajectory(move)
        recorded = raw.get("measurement")
        if not isinstance(recorded, dict):
            raise ValueError(f"Move {name} has no recorded measurement")
        try:
            declared = MoveMeasurement(
                head_z_mm=float(recorded["head_z_mm"]),
                roll_degrees=float(recorded["roll_degrees"]),
                pitch_degrees=float(recorded["pitch_degrees"]),
                yaw_degrees=float(recorded["yaw_degrees"]),
                body_yaw_degrees=float(recorded["body_yaw_degrees"]),
                antenna_rad=float(recorded["antenna_rad"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Move {name} measurement is malformed") from exc
        if not measured.close_to(declared):
            raise ValueError(f"Move {name} measurement disagrees with its trajectory")
        if not measured.within_bounds():
            raise ValueError(f"Move {name} exceeds the allowlist bounds")
        if abs(float(raw.get("duration_seconds", -1.0)) - duration) > 0.1:
            raise ValueError(f"Move {name} duration disagrees with its trajectory")
        sound = raw.get("sound")
        sound_seconds = 0.0
        if sound is not None:
            sound = str(sound)
            if not _FILE.fullmatch(sound) or not sound.endswith(".pcm"):
                raise ValueError(f"Move {name} has an invalid sound file name")
            pcm = (self.root / sound).read_bytes()
            clip = AudioClip(sample_rate=self.sample_rate, channels=1, pcm=pcm)
            if clip.duration_seconds > MAX_MOVE_SOUND_SECONDS:
                raise ValueError(f"Move {name} sound exceeds {MAX_MOVE_SOUND_SECONDS:g} seconds")
            if _pcm_peak(pcm) > MAX_MOVE_SOUND_PEAK:
                raise ValueError(f"Move {name} sound is louder than the allowed peak")
            self._sounds[name] = clip
            sound_seconds = clip.duration_seconds
        description = str(raw.get("description", move.get("description", "")))[:160]
        self._trajectories[name] = move
        return MoveEntry(
            name=name,
            dataset=dataset,
            file=file,
            sha256=digest,
            duration_seconds=duration,
            measurement=measured,
            sound=sound,
            sound_seconds=sound_seconds,
            description=description,
        )

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, name: object) -> bool:
        return name in self._entries

    def names(self) -> list[str]:
        return sorted(self._entries)

    def entry(self, name: str) -> MoveEntry:
        if name not in self._entries:
            raise KeyError(name)
        return self._entries[name]

    def entries(self) -> list[MoveEntry]:
        return [self._entries[name] for name in self.names()]

    def trajectory(self, name: str) -> dict[str, Any]:
        """The recorded move dict (`description`, `time`, `set_target_data`) for the SDK."""
        return self._trajectories[name]

    def sound(self, name: str) -> AudioClip | None:
        return self._sounds.get(name)

    def for_moment(self, moment: MoveMoment) -> tuple[str, ...]:
        return self.moments.get(moment, ())

    def describe(self) -> dict[str, Any]:
        return {
            "root": self.root.name,
            "size": len(self),
            "sample_rate": self.sample_rate,
            "datasets": dict(self.datasets),
            "moments": {moment.value: list(names) for moment, names in self.moments.items()},
        }


class MoveSelector:
    """Deterministic per-session choice with variety: never the same move twice in a row."""

    def __init__(self, catalog: MoveCatalog, *, seed: int = 0, enabled_moments: frozenset[MoveMoment] | None = None) -> None:
        self.catalog = catalog
        self.enabled_moments = enabled_moments if enabled_moments is not None else frozenset(MoveMoment)
        self.reseed(seed)

    def reseed(self, seed: int) -> None:
        self.seed = int(seed)
        self._rng = random.Random(self.seed)
        self.last_name: str | None = None

    def choose(self, moment: MoveMoment) -> MoveEntry | None:
        if moment not in self.enabled_moments:
            return None
        names = [name for name in self.catalog.for_moment(moment) if name != self.last_name]
        if not names:
            names = list(self.catalog.for_moment(moment))
        if not names:
            return None
        name = self._rng.choice(names)
        self.last_name = name
        return self.catalog.entry(name)


MoveFinished = Callable[[str | None], None]


class MovePort(ABC):
    """An adapter that can play one allowlisted recorded move and cancel it."""

    @abstractmethod
    def play_move(
        self,
        entry: MoveEntry,
        trajectory: dict[str, Any],
        on_finished: MoveFinished,
        *,
        behavior: RobotBehavior | None = None,
    ) -> bool:
        """Start the move (sound=False); return False when the robot cannot take it now.

        `behavior` is the named behavior the move stands in for: the adapter
        reports it as current and settles on its pose when the move ends.
        `on_finished(None)` marks a completed move, `on_finished(detail)` a
        cancelled or failed one. The callback runs on the adapter's thread.
        """
        raise NotImplementedError

    @abstractmethod
    def cancel_move(self) -> None:
        raise NotImplementedError

    @property
    @abstractmethod
    def move_playing(self) -> bool:
        raise NotImplementedError


class FakeMovePlayer(MovePort):
    """Records requested moves, aims, and idle sequences; completion is explicit or automatic."""

    def __init__(self, *, auto_complete: bool = True, refuse: bool = False) -> None:
        self.auto_complete = auto_complete
        self.refuse = refuse
        self.played: list[str] = []
        self.cancelled = 0
        self.aims: list[tuple[float, float, float]] = []
        self.idles: list[str] = []
        self.behaviors: list[RobotBehavior | None] = []
        self._current: tuple[str, MoveFinished] | None = None

    def aim(self, yaw_degrees: float, pitch_degrees: float, duration_seconds: float) -> bool:
        if self.refuse or self._current is not None:
            return False
        self.aims.append((round(yaw_degrees, 3), round(pitch_degrees, 3), duration_seconds))
        return True

    def play_idle(self, name: str, steps: Any, on_finished: MoveFinished) -> bool:
        if self.refuse or self._current is not None:
            return False
        self.idles.append(name)
        on_finished(None)
        return True

    def play_move(
        self,
        entry: MoveEntry,
        trajectory: dict[str, Any],
        on_finished: MoveFinished,
        *,
        behavior: RobotBehavior | None = None,
    ) -> bool:
        if self.refuse or self._current is not None:
            return False
        assert trajectory.get("set_target_data"), "the fake receives the real trajectory"
        self.played.append(entry.name)
        self.behaviors.append(behavior)
        self._current = (entry.name, on_finished)
        if self.auto_complete:
            self.finish()
        return True

    def finish(self) -> None:
        current, self._current = self._current, None
        if current is not None:
            current[1](None)

    def cancel_move(self) -> None:
        current, self._current = self._current, None
        if current is not None:
            self.cancelled += 1
            current[1]("cancelled")

    @property
    def move_playing(self) -> bool:
        return self._current is not None


__all__ = [
    "FakeMovePlayer",
    "MAX_MOVE_SECONDS",
    "MAX_MOVE_SOUND_SECONDS",
    "MOMENT_BEHAVIORS",
    "MOMENT_SOUND",
    "MoveCatalog",
    "MoveEntry",
    "MoveMeasurement",
    "MoveMoment",
    "MovePort",
    "MoveSelector",
    "matrix_to_euler_degrees",
    "measure_trajectory",
]
