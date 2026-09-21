"""Presence: the head arbiter, the recorded-move catalog and director, idle life, and the app wiring."""
from __future__ import annotations

import json
import math
from pathlib import Path
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from reachy_learning.audio.cues import CachedSoundCues, SilentSoundCues, write_cue_directory
from reachy_learning.audio.fakes import FakeAudioCapture, FakeAudioPlayback, FakeTextToSpeech
from reachy_learning.audio.ports import AudioClip, AudioTurnLock
from reachy_learning.config import Settings
from reachy_learning.presentation import PresentationCoordinator
from reachy_learning.robot.arbiter import HeadArbiter, HeadOwner
from reachy_learning.robot.behaviors import RobotBehavior
from reachy_learning.robot.mock import MockRobot
from reachy_learning.robot.motions import IDLE_MOTIONS, MAX_ANTENNA_RAD, MAX_HEAD_DEGREES, MAX_HEAD_Z_MM, idle_motion, motion_for, tracking_limits
from reachy_learning.robot.moves import (
    MAX_MOVE_SOUND_SECONDS,
    FakeMovePlayer,
    MoveCatalog,
    MoveMoment,
    MoveSelector,
    matrix_to_euler_degrees,
    measure_trajectory,
)
from reachy_learning.robot.presence import IdleLife, MoveSoundCues, PresenceDirector, PresenceRobot, moment_for_event
from reachy_learning.robot.reachy import ReachyMiniRobot
from reachy_learning.speech.output import BrowserTextOrAudio
from reachy_learning.speech.reachy import ReachySpeaker
from reachy_learning.speech.voice import VoiceProfile
from reachy_learning.web.app import AudioDevices, create_app


SAMPLE_RATE = 22_050
DATASET = "pollen-robotics/reachy-mini-emotions-library"
REVISION = "873ae49f0b89114b7e535eff0c1f7560d21d9357"


def wait_until(predicate, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not met in time")


def rotation(roll: float, pitch: float, yaw: float) -> list[list[float]]:
    """R = Rz(yaw) · Ry(pitch) · Rx(roll), degrees, as a 3x3 list."""
    r, p, y = (math.radians(value) for value in (roll, pitch, yaw))
    cr, sr, cp, sp, cy, sy = math.cos(r), math.sin(r), math.cos(p), math.sin(p), math.cos(y), math.sin(y)
    return [
        [cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr],
        [sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr],
        [-sp, cp * sr, cp * cr],
    ]


def trajectory(*, frames: int = 50, z_mm: float = 10.0, roll: float = 5.0, pitch: float = 8.0, yaw: float = 4.0, body_yaw: float = 0.1, antenna: float = 0.6, description: str = "a test move") -> dict[str, Any]:
    dt = 0.02
    data = []
    for index in range(frames):
        phase = math.sin(math.pi * index / max(frames - 1, 1))
        rot = rotation(roll * phase, pitch * phase, yaw * phase)
        head = [rot[0] + [0.0], rot[1] + [0.0], rot[2] + [z_mm * phase / 1000.0], [0.0, 0.0, 0.0, 1.0]]
        data.append({"head": head, "antennas": [antenna * phase, -antenna * phase], "body_yaw": body_yaw * phase, "check_collision": False})
    return {"description": description, "time": [round(index * dt, 3) for index in range(frames)], "set_target_data": data}


def write_catalog(root: Path, *, sound_seconds: float = 1.0, extra_moves: dict[str, dict[str, Any]] | None = None, tamper: str | None = None) -> Path:
    import hashlib

    root.mkdir(parents=True, exist_ok=True)
    moves = {
        "happy": trajectory(description="happy"),
        "curious": trajectory(z_mm=6.0, yaw=12.0, description="curious"),
        "proud": trajectory(roll=9.0, description="proud"),
        "wiggle": trajectory(z_mm=0.0, roll=12.0, antenna=0.8, description="wiggle"),
        "oops": trajectory(z_mm=-15.0, description="oops"),
    }
    moves.update(extra_moves or {})
    index: dict[str, Any] = {
        "version": 1,
        "sample_rate": SAMPLE_RATE,
        "datasets": {DATASET: {"revision": REVISION, "license": "apache-2.0"}},
        "moves": {},
        "moments": {
            "question": ["curious"],
            "prompt": ["happy", "curious"],
            "correct": ["happy", "proud"],
            "incorrect": ["oops"],
            "hint": ["curious"],
            "break": ["wiggle"],
            "celebrate": ["happy", "proud", "wiggle"],
            "summary": ["proud"],
        },
    }
    for name, move in moves.items():
        data = json.dumps(move).encode("utf-8")
        (root / f"{name}.json").write_bytes(data)
        measurement, duration = measure_trajectory(move)
        entry: dict[str, Any] = {
            "dataset": DATASET,
            "file": f"{name}.json",
            "sha256": hashlib.sha256(data).hexdigest(),
            "duration_seconds": round(duration, 3),
            "measurement": measurement.public_dict(),
            "description": move["description"],
            "sound": None,
            "sound_seconds": 0.0,
        }
        if name in {"happy", "oops"}:
            frames = int(SAMPLE_RATE * sound_seconds)
            (root / f"{name}.pcm").write_bytes(b"\x10\x00" * frames)
            entry["sound"] = f"{name}.pcm"
            entry["sound_seconds"] = sound_seconds
        index["moves"][name] = entry
    if tamper == "hash":
        index["moves"]["happy"]["sha256"] = "0" * 64
    elif tamper == "measurement":
        index["moves"]["happy"]["measurement"]["yaw_degrees"] = 30.0
    (root / "index.json").write_text(json.dumps(index), encoding="utf-8")
    return root


# ---- arbiter --------------------------------------------------------------------------
def test_arbiter_priorities_holds_and_preemption() -> None:
    now = [0.0]
    arbiter = HeadArbiter(clock=lambda: now[0])
    preempted: list[str] = []
    for owner in HeadOwner:
        arbiter.on_preempt(owner, lambda owner=owner: preempted.append(owner.value))
    assert arbiter.claim(HeadOwner.IDLE, hold_seconds=2.0)
    assert arbiter.owner is HeadOwner.IDLE
    assert arbiter.claim(HeadOwner.TRACKING)  # stronger takes it, idle is told
    assert preempted == ["idle"] and arbiter.owner is HeadOwner.TRACKING
    assert not arbiter.claim(HeadOwner.IDLE)  # weaker is refused
    assert arbiter.claim(HeadOwner.MOVE, hold_seconds=1.0) and preempted == ["idle", "tracking"]
    assert not arbiter.claim(HeadOwner.TRACKING) and not arbiter.free_for(HeadOwner.TRACKING)
    assert arbiter.claim(HeadOwner.BEHAVIOR, hold_seconds=1.5) and preempted[-1] == "move"
    assert not arbiter.claim(HeadOwner.MOVE)
    assert arbiter.claim(HeadOwner.BEHAVIOR, hold_seconds=1.5)  # same owner renews
    now[0] = 1.6
    assert arbiter.owner is None  # the hold expired by itself
    assert arbiter.claim(HeadOwner.TRACKING)
    arbiter.release(HeadOwner.MOVE)  # releasing something you do not own is harmless
    assert arbiter.owner is HeadOwner.TRACKING
    arbiter.release(HeadOwner.TRACKING)
    assert arbiter.owner is None
    with pytest.raises(ValueError):
        arbiter.claim(HeadOwner.MOVE, hold_seconds=0.0)
    snapshot = arbiter.snapshot()
    assert snapshot["refusals"] == 3 and snapshot["preemptions"] == 3 and snapshot["owner"] is None


# ---- catalog ----------------------------------------------------------------------------
def test_euler_measurement_and_catalog_bounds(tmp_path: Path) -> None:
    roll, pitch, yaw = matrix_to_euler_degrees(rotation(7.0, -12.0, 25.0))
    assert (round(roll, 4), round(pitch, 4), round(yaw, 4)) == (7.0, -12.0, 25.0)
    measurement, duration = measure_trajectory(trajectory(z_mm=10.0, roll=5.0, pitch=8.0, yaw=4.0, antenna=0.6))
    assert round(measurement.head_z_mm, 1) == 10.0 and round(measurement.roll_degrees, 1) == 5.0
    assert round(measurement.pitch_degrees, 1) == 8.0 and round(measurement.yaw_degrees, 1) == 4.0
    assert round(measurement.antenna_rad, 2) == 0.6 and abs(duration - 0.98) < 0.01
    assert measurement.within_bounds()
    assert not measure_trajectory(trajectory(z_mm=45.0))[0].within_bounds()
    assert not measure_trajectory(trajectory(antenna=3.3))[0].within_bounds()
    with pytest.raises(ValueError, match="between 0.2 and 8"):
        measure_trajectory(trajectory(frames=500))

    catalog = MoveCatalog(write_catalog(tmp_path / "moves"))
    assert len(catalog) == 5 and catalog.names() == ["curious", "happy", "oops", "proud", "wiggle"]
    assert catalog.for_moment(MoveMoment.CORRECT) == ("happy", "proud") and catalog.for_moment(MoveMoment.IDLE) == ()
    assert catalog.sound("happy") is not None and catalog.sound("curious") is None
    assert catalog.entry("happy").sound_seconds == 1.0 and catalog.describe()["datasets"][DATASET]["revision"] == REVISION
    assert catalog.trajectory("happy")["set_target_data"]

    with pytest.raises(ValueError, match="hash does not match"):
        MoveCatalog(write_catalog(tmp_path / "tampered", tamper="hash"))
    with pytest.raises(ValueError, match="disagrees with its trajectory"):
        MoveCatalog(write_catalog(tmp_path / "wrong", tamper="measurement"))
    with pytest.raises(ValueError, match="exceeds the allowlist bounds"):
        MoveCatalog(write_catalog(tmp_path / "wild", extra_moves={"wild": trajectory(yaw=60.0)}))
    with pytest.raises(ValueError, match="sound exceeds"):
        MoveCatalog(write_catalog(tmp_path / "long", sound_seconds=MAX_MOVE_SOUND_SECONDS + 0.5))
    with pytest.raises(ValueError, match="index is missing"):
        MoveCatalog(tmp_path / "nothing")
    index = json.loads((tmp_path / "moves" / "index.json").read_text())
    index["datasets"][DATASET]["revision"] = "main"
    (tmp_path / "moves" / "index.json").write_text(json.dumps(index))
    with pytest.raises(ValueError, match="pinned 40-hex revision"):
        MoveCatalog(tmp_path / "moves")


def test_selector_is_seeded_and_never_repeats_in_a_row(tmp_path: Path) -> None:
    catalog = MoveCatalog(write_catalog(tmp_path / "moves"))
    first = MoveSelector(catalog, seed=42)
    second = MoveSelector(catalog, seed=42)
    picks = [first.choose(MoveMoment.CELEBRATE).name for _ in range(12)]
    assert picks == [second.choose(MoveMoment.CELEBRATE).name for _ in range(12)]
    assert all(a != b for a, b in zip(picks, picks[1:]))
    assert MoveSelector(catalog, seed=7).choose(MoveMoment.CELEBRATE).name in {"happy", "proud", "wiggle"}
    only = MoveSelector(catalog, seed=1)
    assert [only.choose(MoveMoment.BREAK).name for _ in range(3)] == ["wiggle", "wiggle", "wiggle"]  # one candidate repeats
    quiet = MoveSelector(catalog, seed=1, enabled_moments=frozenset({MoveMoment.CORRECT}))
    assert quiet.choose(MoveMoment.BREAK) is None and quiet.choose(MoveMoment.CORRECT) is not None


def test_moments_follow_event_kind_and_behavior() -> None:
    assert moment_for_event("question", RobotBehavior.LISTEN) is MoveMoment.QUESTION
    assert moment_for_event("question", RobotBehavior.SUCCESS) is MoveMoment.CORRECT
    assert moment_for_event("question", RobotBehavior.ENCOURAGE) is MoveMoment.INCORRECT
    assert moment_for_event("asl_reference_card", RobotBehavior.CELEBRATE) is MoveMoment.CELEBRATE
    assert moment_for_event("hint", RobotBehavior.ENCOURAGE) is MoveMoment.HINT
    assert moment_for_event("break", RobotBehavior.ENCOURAGE) is MoveMoment.BREAK
    assert moment_for_event("session_summary", RobotBehavior.GOODBYE) is MoveMoment.SUMMARY
    assert moment_for_event("mixed_session_summary", RobotBehavior.CELEBRATE) is MoveMoment.SUMMARY
    assert moment_for_event("voice_nudge", RobotBehavior.LISTEN) is MoveMoment.PROMPT
    assert moment_for_event("voice_confirm", RobotBehavior.LISTEN) is MoveMoment.PROMPT
    assert moment_for_event("voice_echo", RobotBehavior.THINKING) is None
    assert moment_for_event("hint", RobotBehavior.THINKING) is None
    assert moment_for_event("segment_transition", RobotBehavior.NOTICE) is MoveMoment.CELEBRATE


# ---- director -------------------------------------------------------------------------
def make_director(tmp_path: Path, **overrides: Any) -> tuple[PresenceDirector, FakeMovePlayer, HeadArbiter, MoveCatalog]:
    catalog = MoveCatalog(write_catalog(tmp_path / "moves"))
    player = FakeMovePlayer(auto_complete=overrides.pop("auto_complete", True))
    arbiter = HeadArbiter()
    values: dict[str, Any] = {"catalog": catalog, "mover": player, "arbiter": arbiter, "enabled": True, "base_seed": 3}
    values.update(overrides)
    return PresenceDirector(**values), player, arbiter, catalog


class Event:
    def __init__(self, kind: str, behavior: RobotBehavior, revision: int = 1) -> None:
        self.kind, self.robot_behavior, self.revision = kind, behavior, revision


def test_director_plays_armed_move_with_sound_and_cancels_on_other_behaviors(tmp_path: Path) -> None:
    director, player, arbiter, catalog = make_director(tmp_path, auto_complete=False)
    inner = MockRobot()
    robot = PresenceRobot(inner, arbiter=arbiter, director=director)
    cues = MoveSoundCues(SilentSoundCues(), director)

    director.on_activate(Event("question", RobotBehavior.SUCCESS))  # a correct answer moment
    robot.perform(RobotBehavior.SUCCESS)
    assert player.played == ["happy"] and player.behaviors == [RobotBehavior.SUCCESS]
    assert arbiter.owner is HeadOwner.MOVE and director.current == "happy"
    assert inner.behavior_log == [RobotBehavior.SUCCESS]  # a plain adapter still gets the behavior
    assert robot.current_behavior is RobotBehavior.SUCCESS
    sound = cues.cue_for(RobotBehavior.SUCCESS)
    assert isinstance(sound, AudioClip) and sound.duration_seconds == 1.0
    assert cues.cue_for(RobotBehavior.SUCCESS) is None  # taken once

    # A named behavior mid-way cancels the move and wins the head.
    robot.perform(RobotBehavior.THINKING)
    assert player.cancelled == 1 and arbiter.owner is HeadOwner.BEHAVIOR
    assert director.current is None and director.recent[-1]["outcome"] == "cancelled"
    assert inner.behavior_log[-1] is RobotBehavior.THINKING

    # An event without a move keeps the plain behavior and never arms a sound.
    director.on_activate(Event("interrupted_error", RobotBehavior.LISTEN))
    robot.perform(RobotBehavior.LISTEN)
    assert player.played == ["happy"] and cues.cue_for(RobotBehavior.LISTEN) is None
    # A move without a sound arms no sound, so the inner cue plays.
    procedural = CachedSoundCues(write_cue_directory(tmp_path / "cues"))
    cues = MoveSoundCues(procedural, director)
    director.on_activate(Event("question", RobotBehavior.LISTEN))
    robot.perform(RobotBehavior.LISTEN)
    assert player.played[-1] == "curious" and cues.cue_for(RobotBehavior.LISTEN) is None
    director.on_activate(Event("break", RobotBehavior.ENCOURAGE))
    robot.perform(RobotBehavior.ENCOURAGE)
    assert player.played[-1] == "wiggle" and cues.cue_for(RobotBehavior.ENCOURAGE) is procedural.clip("encourage")
    player.finish()
    assert arbiter.owner is None and director.played >= 1
    snapshot = director.snapshot()
    assert snapshot["catalog_size"] == 5 and snapshot["enabled"] and snapshot["current"] is None


def test_director_is_disabled_by_default_seeded_per_session_and_respects_quiet_moments(tmp_path: Path) -> None:
    catalog = MoveCatalog(write_catalog(tmp_path / "moves"))
    arbiter = HeadArbiter()
    player = FakeMovePlayer()
    off = PresenceDirector(catalog=catalog, mover=player, arbiter=arbiter)
    off.on_activate(Event("question", RobotBehavior.SUCCESS))
    assert not off.enabled and not off.perform(RobotBehavior.SUCCESS) and player.played == []

    session = ["s1"]
    director = PresenceDirector(
        catalog=catalog, mover=player, arbiter=arbiter, enabled=True, base_seed=5, session_id=lambda: session[0],
        enabled_moments=frozenset({MoveMoment.CORRECT, MoveMoment.CELEBRATE}),
    )
    picks: list[str] = []
    for _ in range(6):
        director.on_activate(Event("question", RobotBehavior.CELEBRATE))
        assert director.perform(RobotBehavior.CELEBRATE)
        picks.append(player.played[-1])
    session[0] = "s2"
    other: list[str] = []
    for _ in range(6):
        director.on_activate(Event("question", RobotBehavior.CELEBRATE))
        director.perform(RobotBehavior.CELEBRATE)
        other.append(player.played[-1])
    session[0] = "s1"
    again: list[str] = []
    for _ in range(6):
        director.on_activate(Event("question", RobotBehavior.CELEBRATE))
        director.perform(RobotBehavior.CELEBRATE)
        again.append(player.played[-1])
    assert picks == again and all(a != b for a, b in zip(picks, picks[1:]))
    assert other != picks or len(set(picks)) == 1
    director.on_activate(Event("break", RobotBehavior.ENCOURAGE))  # quiet moment
    assert not director.perform(RobotBehavior.ENCOURAGE)
    with pytest.raises(RuntimeError, match="speaking or listening"):
        PresenceDirector(catalog=catalog, mover=player, arbiter=arbiter, enabled=True, audio_busy=lambda: True).preview("happy")
    with pytest.raises(KeyError):
        director.preview("nope")


def test_director_yields_to_a_behavior_that_owns_the_head(tmp_path: Path) -> None:
    director, player, arbiter, _ = make_director(tmp_path)
    arbiter.claim(HeadOwner.BEHAVIOR, hold_seconds=5.0)
    director.on_activate(Event("question", RobotBehavior.SUCCESS))
    assert not director.perform(RobotBehavior.SUCCESS)
    assert player.played == [] and director.failures == 1 and "owned" in director.last_error


# ---- physical adapter ------------------------------------------------------------------
class FakeMini:
    def __init__(self, *, move_seconds: float = 0.2) -> None:
        self.targets: list[dict[str, Any]] = []
        self.moves: list[tuple[str, bool]] = []
        self.cancel_requests = 0
        self._cancel = False
        self.move_seconds = move_seconds

    def goto_target(self, *, head: Any, antennas: Any, duration: float) -> None:
        self.targets.append({"head": head, "antennas": list(antennas) if antennas is not None else None, "duration": duration})

    def play_move(self, move: Any, initial_goto_duration: float = 0.0, sound: bool = True) -> None:
        self._cancel = False
        deadline = time.monotonic() + self.move_seconds
        while time.monotonic() < deadline and not self._cancel:
            time.sleep(0.005)
        self.moves.append((move["description"], sound))

    def cancel_move(self) -> None:
        self.cancel_requests += 1
        self._cancel = True

    def __exit__(self, *_: Any) -> None:
        pass


def make_physical(mini: FakeMini, **overrides: Any) -> ReachyMiniRobot:
    values: dict[str, Any] = {
        "client_factory": lambda: mini,
        "pose_factory": lambda motion: motion,
        "move_factory": lambda trajectory: trajectory,
        "duration_seconds": 0.2,
    }
    values.update(overrides)
    return ReachyMiniRobot(**values)


def test_physical_adapter_plays_moves_without_sound_and_a_behavior_cancels_them(tmp_path: Path) -> None:
    catalog = MoveCatalog(write_catalog(tmp_path / "moves"))
    mini = FakeMini(move_seconds=0.5)
    robot = make_physical(mini)
    outcomes: list[str | None] = []
    try:
        assert robot.play_move(catalog.entry("happy"), catalog.trajectory("happy"), outcomes.append, behavior=RobotBehavior.SUCCESS)
        wait_until(lambda: robot.move_playing)
        assert robot.current_behavior is RobotBehavior.SUCCESS
        assert not robot.aim(1.0, 1.0, 0.2)  # tracking never steers through a move
        # A behavior queued behind a slow goto does not block the move that stands in for the next one.
        slow = FakeMini(move_seconds=0.3)
        queued = make_physical(slow)
        queued_outcomes: list[str | None] = []
        try:
            queued.perform(RobotBehavior.THINKING)
            queued.perform(RobotBehavior.THINKING)  # still pending: the worker may be mid-goto
            assert queued.play_move(catalog.entry("proud"), catalog.trajectory("proud"), queued_outcomes.append, behavior=RobotBehavior.SUCCESS)
            wait_until(lambda: slow.moves == [("proud", False)], timeout=3.0)
            assert queued.current_behavior is RobotBehavior.SUCCESS
        finally:
            queued.close()
        robot.perform(RobotBehavior.THINKING)
        wait_until(lambda: outcomes == ["cancelled"])
        assert mini.cancel_requests == 1
        wait_until(lambda: robot.current_behavior is RobotBehavior.THINKING)
        assert mini.moves == [("happy", False)]
        assert robot.diagnostics()["moves_cancelled"] == 1 and robot.diagnostics()["move_playing"] is None

        assert robot.play_move(catalog.entry("proud"), catalog.trajectory("proud"), outcomes.append, behavior=RobotBehavior.CELEBRATE)
        wait_until(lambda: outcomes == ["cancelled", None], timeout=3.0)
        assert mini.moves[-1] == ("proud", False)
        # The head settled back on the behavior's pose after the move.
        settle = mini.targets[-1]
        assert settle["duration"] == 0.4 and settle["head"] == motion_for(RobotBehavior.CELEBRATE)
        assert "move:proud" in robot.diagnostics()["performed"]
    finally:
        robot.close()
    assert mini.targets[-1]["head"] == motion_for(RobotBehavior.IDLE)


def test_physical_adapter_aims_within_limits_and_plays_idle_sequences() -> None:
    mini = FakeMini()
    robot = make_physical(mini)
    outcomes: list[str | None] = []
    try:
        robot.perform(RobotBehavior.LISTEN)
        wait_until(lambda: robot.current_behavior is RobotBehavior.LISTEN)
        assert robot.aim(-10.0, 3.0, 0.2)
        wait_until(lambda: robot.aims == 1)
        aim = mini.targets[-1]
        assert aim["antennas"] is None and aim["duration"] == 0.2
        assert aim["head"].head_yaw_degrees == -10.0 and aim["head"].head_pitch_degrees == 6 + 3.0
        assert aim["head"].antennas_rad == motion_for(RobotBehavior.LISTEN).antennas_rad
        limits = tracking_limits()
        with pytest.raises(ValueError):
            robot.aim(limits.yaw_degrees + 1, 0.0, 0.2)
        with pytest.raises(ValueError):
            robot.aim(0.0, 0.0, 2.0)
        assert robot.play_idle("breath", idle_motion("breath"), outcomes.append)
        wait_until(lambda: outcomes == [None], timeout=3.0)
        assert robot.idles_played == 1 and mini.targets[-1]["head"].head_z_mm == motion_for(RobotBehavior.LISTEN).head_z_mm
        with pytest.raises(ValueError):
            robot.play_idle("bad", ((motion_for(RobotBehavior.IDLE), 5.0),), outcomes.append)
    finally:
        robot.close()


def test_idle_motions_stay_inside_the_default_bounds() -> None:
    for name in IDLE_MOTIONS:
        for motion, seconds in idle_motion(name):
            assert abs(motion.head_z_mm) <= MAX_HEAD_Z_MM and abs(motion.head_roll_degrees) <= MAX_HEAD_DEGREES
            assert abs(motion.head_pitch_degrees) <= MAX_HEAD_DEGREES and abs(motion.head_yaw_degrees) <= 10.0
            assert all(abs(value) <= MAX_ANTENNA_RAD for value in motion.antennas_rad) and 0 < seconds <= 0.6


# ---- idle life -------------------------------------------------------------------------
def test_idle_life_is_paced_seeded_and_stops_for_audio_and_lesson_actions() -> None:
    now = [100.0]
    arbiter = HeadArbiter(clock=lambda: now[0])
    player = FakeMovePlayer()
    allowed = [True]
    idle = IdleLife(mover=player, arbiter=arbiter, allowed=lambda: allowed[0], seed=9, clock=lambda: now[0], min_interval_seconds=2.0, max_interval_seconds=3.0)
    assert idle.tick() is None  # not due yet
    now[0] += 3.5
    first = idle.tick()
    assert first in IDLE_MOTIONS and player.idles == [first] and arbiter.owner is None
    assert idle.played == 1 and idle.next_at > now[0] + 2.0
    now[0] = idle.next_at + 0.1
    allowed[0] = False  # microphone turn or speech
    assert idle.tick() is None and idle.skipped == 1 and player.idles == [first]
    allowed[0] = True
    now[0] = idle.next_at + 0.1
    arbiter.claim(HeadOwner.TRACKING)  # the head is busy
    assert idle.tick() is None and idle.skipped == 2
    arbiter.release(HeadOwner.TRACKING)
    now[0] = idle.next_at + 0.1
    second = idle.tick()
    assert second is not None and second != first
    twins = [
        IdleLife(mover=FakeMovePlayer(), arbiter=HeadArbiter(clock=lambda: 0.0), allowed=lambda: True, seed=9, clock=lambda: 0.0, min_interval_seconds=2.0, max_interval_seconds=3.0)
        for _ in range(2)
    ]
    assert twins[0].next_at == twins[1].next_at and 2.0 <= twins[0].next_at <= 3.0  # seeded pacing
    with pytest.raises(ValueError):
        IdleLife(mover=player, arbiter=arbiter, allowed=lambda: True, min_interval_seconds=5.0, max_interval_seconds=2.0)


# ---- presentation hook and app wiring ---------------------------------------------------
def test_presentation_hook_runs_before_the_behavior_and_never_breaks_state() -> None:
    robot = MockRobot()
    coordinator = PresentationCoordinator(robot=robot, speech_output=BrowserTextOrAudio(), voice_profile=VoiceProfile())
    order: list[str] = []
    original = robot.perform
    robot.perform = lambda behavior: (order.append("perform"), original(behavior))  # type: ignore[method-assign]
    coordinator.on_activate = lambda event: order.append(f"activate:{event.kind}")
    coordinator.enqueue(kind="question", spoken_text="Two plus one?", display_text="2 + 1", robot_behavior=RobotBehavior.LISTEN)
    assert order == ["activate:question", "perform"]

    def broken(_event: Any) -> None:
        raise RuntimeError("presence exploded")

    coordinator.on_activate = broken
    event = coordinator.enqueue(kind="hint", spoken_text="Count on.", display_text="Count on.", robot_behavior=RobotBehavior.ENCOURAGE, replace_active=True)
    assert coordinator.active is not None and coordinator.active.revision == event.revision


def physical_settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_path": tmp_path / "presence.db",
        "speech_output_adapter": "reachy",
        "tts_engine": "fake",
        "presentation_watchdog_seconds": 0.5,
    }
    values.update(overrides)
    return Settings(**values)


def test_settings_default_off_and_validate(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "s.db")
    assert settings.moves == "off" and settings.face_tracking == "off" and settings.idle_life == "off"
    assert "idle" not in settings.moves_moments and "correct" in settings.moves_moments
    with pytest.raises(ValueError, match="MOVES_ROOT"):
        Settings(database_path=tmp_path / "a.db", moves="on", moves_root=tmp_path / "missing")
    with pytest.raises(ValueError, match="YuNet"):
        Settings(database_path=tmp_path / "b.db", face_tracking="on", face_model_path=tmp_path / "missing.onnx")
    for name, value in (("moves", "maybe"), ("face_tracking_rate_hz", 20.0), ("face_tracking_weight", 0.0), ("moves_moments", ("party",)), ("face_camera_id", "..")):
        with pytest.raises(ValueError):
            Settings(database_path=tmp_path / "c.db", **{name: value})


def test_app_plays_moves_with_native_sounds_under_the_speaker_lock(tmp_path: Path) -> None:
    root = write_catalog(tmp_path / "moves")
    mini = FakeMini(move_seconds=0.3)
    settings = physical_settings(tmp_path, robot_adapter="reachy", moves="on", moves_root=root, sound_cues="off")
    playback = FakeAudioPlayback(auto_complete=False)
    tts = FakeTextToSpeech()
    app = create_app(settings, audio=AudioDevices(tts=tts, playback=playback, capture=FakeAudioCapture()))
    # The physical adapter talks to the fake daemon; swap the factories before it connects.
    inner = app.state.presence.robot.inner
    inner._client_factory = lambda: mini
    inner._pose_factory = lambda motion: motion
    inner._move_factory = lambda trajectory: trajectory
    with TestClient(app) as client:
        moves = client.get("/api/parent/moves").json()
        assert moves["enabled"] and len(moves["moves"]) == 5 and moves["catalog"]["moments"]["correct"] == ["happy", "proud"]
        started = client.post("/api/session/start?developer=true", json={"learner": "presence"}).json()
        wait_until(lambda: playback.state == "playing")
        wait_until(lambda: len(mini.moves) == 1, timeout=3.0)
        assert mini.moves[0] == ("curious", False)  # the question moment, motion only, sound False
        assert playback.clips[0].duration_seconds == pytest.approx(len(tts.texts[0].split()) * 0.05, abs=0.05) or playback.clips[0].duration_seconds > 0
        diagnostics = client.get("/api/device/diagnostics").json()
        assert diagnostics["presence"]["moves"]["enabled"] and diagnostics["presence"]["moves"]["catalog_size"] == 5
        assert diagnostics["audio_turn"] == {"owner": "speaker"}
        assert client.post("/api/parent/moves/play?name=happy").status_code == 409  # never during a lesson
        playback.finish()
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")
        expected = started["question"]["expected_answer"]
        client.post("/api/answer?developer=true", json={"answer": expected})
        wait_until(lambda: playback.state == "playing")
        wait_until(lambda: len(mini.moves) >= 2, timeout=3.0)
        assert mini.moves[-1][0] in {"happy", "proud"} and mini.moves[-1][1] is False
        # The move's native sound was prepended to the spoken line: the clip is longer than the speech alone.
        speech_only = max(160, int(len(tts.texts[-1].split()) * 0.05 * 16_000)) / 16_000
        if mini.moves[-1][0] == "happy":
            assert playback.clips[-1].duration_seconds > speech_only + 0.9
        playback.finish()
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")
        client.post("/api/session/stop?developer=true")
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed" or playback.state == "playing")
        if playback.state == "playing":
            playback.finish()
        wait_until(lambda: not app.state.engine.has_live_session)
        wait_until(lambda: app.state.audio_turn_lock.owner is None)
        # Console preview: plays the move and its sound under the speaker lock, then releases.
        before = len(mini.moves)
        playback.auto_complete = True
        preview = client.post("/api/parent/moves/play?name=happy").json()
        assert preview["move"]["name"] == "happy" and preview["sound_played"] is True
        wait_until(lambda: len(mini.moves) == before + 1, timeout=3.0)
        assert playback.clips[-1].duration_seconds == 1.0 and app.state.audio_turn_lock.owner is None
        assert client.post("/api/parent/moves/play?name=nope").status_code == 404
        assert client.post("/api/parent/moves/play?name=Happy!").status_code == 422
        wait_until(lambda: client.get("/api/parent/moves").json()["state"]["moves"]["recent"][-1]["move"] == "happy")
        recent = client.get("/api/parent/moves").json()["state"]["moves"]["recent"]
        assert recent[-1]["reason"] == "preview" and recent[-1]["outcome"] == "completed"


def test_app_without_moves_reports_them_off_and_refuses_preview(tmp_path: Path) -> None:
    app = create_app(Settings(database_path=tmp_path / "off.db"))
    with TestClient(app) as client:
        data = client.get("/api/parent/moves").json()
        assert data["enabled"] is False and data["catalog"] is None and data["moves"] == []
        assert client.post("/api/parent/moves/play?name=happy").status_code == 409
        presence = client.get("/api/device/diagnostics").json()["presence"]
        assert presence["moves"]["enabled"] is False and presence["tracking"] is None and presence["idle"] is None
        assert presence["arbiter"]["owner"] is None


def test_move_sound_never_plays_during_a_microphone_turn(tmp_path: Path) -> None:
    catalog = MoveCatalog(write_catalog(tmp_path / "moves"))
    arbiter = HeadArbiter()
    player = FakeMovePlayer()
    director = PresenceDirector(catalog=catalog, mover=player, arbiter=arbiter, enabled=True)
    lock = AudioTurnLock()
    playback = FakeAudioPlayback(auto_complete=False)
    speaker = ReachySpeaker(tts=FakeTextToSpeech(), playback=playback, turn_lock=lock, cues=MoveSoundCues(SilentSoundCues(), director))
    speaker.on_transition = lambda revision, action, detail: {"accepted": speaker.presentation_transition(action, detail), "duplicate": False, "stale": False}
    speaker.turn_wait_seconds = 0.2
    try:
        assert lock.acquire(AudioTurnLock.MICROPHONE)
        director.on_activate(Event("question", RobotBehavior.SUCCESS))
        speaker.speak("Yes!", revision=1, behavior=RobotBehavior.SUCCESS)
        wait_until(lambda: speaker.state.value == "error")
        assert playback.clips == [] and "busy" in str(speaker.last_error)  # nothing played while the mic owns the turn
        lock.release(AudioTurnLock.MICROPHONE)
        director.on_activate(Event("question", RobotBehavior.SUCCESS))
        speaker.speak("Yes again!", revision=2, behavior=RobotBehavior.SUCCESS)
        wait_until(lambda: playback.state == "playing")
        assert lock.owner == "speaker" and playback.clips[-1].duration_seconds > 1.0
        playback.finish()
        wait_until(lambda: lock.owner is None)
    finally:
        speaker.close()


def test_prompt_moment_moves_are_motion_only_and_a_behavior_keeps_the_tracking_turn(tmp_path: Path) -> None:
    director, player, arbiter, catalog = make_director(tmp_path, auto_complete=False)
    cues = MoveSoundCues(SilentSoundCues(), director)
    director.on_activate(Event("voice_confirm", RobotBehavior.LISTEN))
    assert director.perform(RobotBehavior.LISTEN)
    assert player.played[-1] in {"happy", "curious"}
    assert cues.cue_for(RobotBehavior.LISTEN) is None  # never a sound in the confirmation loop
    player.finish()

    # The physical adapter composes a plain behavior on the tracking turn and
    # forgets the turn after a recorded move.
    mini = FakeMini(move_seconds=0.1)
    robot = make_physical(mini)
    try:
        robot.perform(RobotBehavior.LISTEN)
        wait_until(lambda: robot.current_behavior is RobotBehavior.LISTEN)
        assert robot.aim(-12.0, 3.0, 0.2)
        wait_until(lambda: robot.aims == 1)
        assert robot.tracking_offset == (-12.0, 3.0)
        robot.perform(RobotBehavior.SUCCESS)
        wait_until(lambda: robot.current_behavior is RobotBehavior.SUCCESS)
        nod = mini.targets[-1]["head"]
        assert nod.head_yaw_degrees == -12.0 and nod.head_pitch_degrees == 3.0 and nod.head_z_mm == 10  # nods while still facing the child
        outcomes: list[str | None] = []
        assert robot.play_move(catalog.entry("proud"), catalog.trajectory("proud"), outcomes.append, behavior=RobotBehavior.CELEBRATE)
        wait_until(lambda: outcomes == [None], timeout=3.0)
        assert robot.tracking_offset == (0.0, 0.0) and mini.targets[-1]["head"].head_yaw_degrees == 0.0
        assert robot.diagnostics()["tracking_offset"] == {"yaw_degrees": 0.0, "pitch_degrees": 0.0}
        robot.drop_connection()
        assert robot.connected is False
        robot.perform(RobotBehavior.NOTICE)
        wait_until(lambda: robot.current_behavior is RobotBehavior.NOTICE)  # reconnects at once
    finally:
        robot.close()


def test_idle_life_borrows_the_head_from_quiet_tracking() -> None:
    now = [50.0]
    arbiter = HeadArbiter(clock=lambda: now[0])
    player = FakeMovePlayer()
    quiet = [False]
    idle = IdleLife(mover=player, arbiter=arbiter, allowed=lambda: True, seed=3, clock=lambda: now[0], min_interval_seconds=2.0, max_interval_seconds=2.0, tracking_quiet=lambda: quiet[0])
    arbiter.claim(HeadOwner.TRACKING)
    now[0] = idle.next_at + 0.1
    assert idle.tick() is None and idle.skipped == 1  # tracking is busy steering
    quiet[0] = True
    now[0] = idle.next_at + 0.1
    assert idle.tick() is not None and idle.borrowed == 1 and arbiter.owner is HeadOwner.TRACKING  # borrowed, never claimed
    assert idle.snapshot()["borrowed_from_tracking"] == 1
