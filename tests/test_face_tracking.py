"""Face tracking with a fake camera and detector: bearings, rate bound, dead zone, stop conditions, wiring."""
from __future__ import annotations

from pathlib import Path
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from reachy_learning.audio.fakes import FakeAudioCapture, FakeAudioPlayback, FakeTextToSpeech
from reachy_learning.config import Settings
from reachy_learning.robot.arbiter import HeadArbiter, HeadOwner
from reachy_learning.robot.behaviors import RobotBehavior
from reachy_learning.robot.motions import tracking_limits
from reachy_learning.robot.moves import FakeMovePlayer
from reachy_learning.robot.tracking import (
    DEFAULT_INTRINSICS,
    FaceBox,
    FaceTrackingController,
    FaceTrackingService,
    FakeCamera,
    FakeFaceDetector,
    Intrinsics,
    default_intrinsics,
)
from reachy_learning.web.app import AudioDevices, create_app
from reachy_learning.web.presence import PresenceDevices


INTRINSICS = Intrinsics(*DEFAULT_INTRINSICS)
WIDTH, HEIGHT = 320, 180


def face(u: float, v: float, size: float = 40.0) -> FaceBox:
    return FaceBox(x=u - size / 2, y=v - size / 2, width=size, height=size, nose_x=u, nose_y=v)


def wait_until(predicate, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not met in time")


def test_bearing_signs_and_default_intrinsics() -> None:
    yaw, pitch = INTRINSICS.bearing(260, 90)
    assert yaw < -25 and abs(pitch) < 1.5  # a face to the right: turn right (negative yaw)
    yaw, pitch = INTRINSICS.bearing(60, 90)
    assert yaw > 25
    yaw, pitch = INTRINSICS.bearing(160, 150)
    assert abs(yaw) < 1.0 and pitch > 18  # a face below: look down (positive pitch)
    yaw, pitch = INTRINSICS.bearing(160, 30)
    assert pitch < -18
    scaled = default_intrinsics((640, 360))
    assert scaled.fx == pytest.approx(INTRINSICS.fx * 2, rel=0.02) and scaled.cx == pytest.approx(INTRINSICS.cx * 2, rel=0.02)


def test_controller_dead_zone_step_rate_limits_and_lost_timeout() -> None:
    controller = FaceTrackingController(intrinsics=INTRINSICS, rate_hz=5.0, dead_zone_degrees=3.0, step_degrees=4.0, lost_seconds=2.0)
    centre = [face(159, 92)]
    assert controller.step_from(centre, WIDTH, HEIGHT, 0.0) is None  # inside the dead zone: no motion
    assert controller.bearing is not None and controller.face_count == 1
    right = [face(260, 90)]
    aim = controller.step_from(right, WIDTH, HEIGHT, 0.1)
    assert aim is not None and aim.yaw_degrees == -4.0 and aim.duration_seconds == 0.2  # one bounded step
    assert controller.step_from(right, WIDTH, HEIGHT, 0.2) is None  # rate bound: at most 5 per second
    aim = controller.step_from(right, WIDTH, HEIGHT, 0.31)
    assert aim is not None and aim.yaw_degrees == -8.0
    assert FaceTrackingController(intrinsics=INTRINSICS).step_degrees == 6.0  # the default step is livelier
    for tick in range(20):
        controller.step_from(right, WIDTH, HEIGHT, 0.5 + tick * 0.25)
    limits = tracking_limits()
    assert controller.yaw == -limits.yaw_degrees  # clamped to the profile limit
    assert controller.step_from(right, WIDTH, HEIGHT, 6.0) is None  # at the limit: nothing more to do
    assert controller.step_from([], WIDTH, HEIGHT, 6.3) is None and controller.has_face  # a miss is not a loss yet
    assert not controller.lost(6.3)
    assert controller.step_from([], WIDTH, HEIGHT, 8.1) is None and controller.lost(8.1) and controller.bearing is None
    tiny = [face(260, 90, size=3.0)]
    assert controller.step_from(tiny, WIDTH, HEIGHT, 9.0) is None and controller.lost(9.0)  # too small to be the child
    two = [face(60, 90, size=20.0), face(260, 90, size=50.0)]
    controller.reset_pose()
    aim = controller.step_from(two, WIDTH, HEIGHT, 10.0)
    assert aim is not None and aim.yaw_degrees < 0  # the largest face wins
    snapshot = controller.snapshot()
    assert snapshot["faces"] == 2 and snapshot["bearing"]["yaw_degrees"] < 0 and snapshot["limits"]["yaw_degrees"] == limits.yaw_degrees
    for kwargs in ({"rate_hz": 6.0}, {"rate_hz": 0.1}, {"dead_zone_degrees": 0.0}, {"step_degrees": 20.0}, {"lost_seconds": 0.1}):
        with pytest.raises(ValueError):
            FaceTrackingController(intrinsics=INTRINSICS, **kwargs)


def make_service(**overrides: Any) -> tuple[FaceTrackingService, FakeMovePlayer, HeadArbiter, list[float], list[bool]]:
    now = [0.0]
    allowed = [True]
    arbiter = HeadArbiter(clock=lambda: now[0])
    player = FakeMovePlayer()
    controller = FaceTrackingController(intrinsics=INTRINSICS, rate_hz=5.0, lost_seconds=2.0)
    values: dict[str, Any] = {
        "camera": FakeCamera(),
        "detector": FakeFaceDetector(),
        "controller": controller,
        "arbiter": arbiter,
        "aim": player.aim,
        "allowed": lambda: allowed[0],
        "clock": lambda: now[0],
    }
    values.update(overrides)
    return FaceTrackingService(**values), player, arbiter, now, allowed


def test_service_steers_through_the_arbiter_and_stops_for_behaviors_moves_grading_and_session_end() -> None:
    service, player, arbiter, now, allowed = make_service(weight=0.5)
    right = [face(260, 90)]
    assert service.tick(right) is not None and arbiter.owner is HeadOwner.TRACKING and service.active
    assert player.aims[0][0] == -3.0 and abs(player.aims[0][1]) < 0.5 and player.aims[0][2] == 0.2  # the blend weight scales the 6-degree step
    now[0] = 0.3
    service.tick(right)
    assert len(player.aims) == 2

    # A named behavior takes the head: tracking stops within one control period,
    # but the turn is kept because the behavior composes on it.
    arbiter.claim(HeadOwner.BEHAVIOR, hold_seconds=1.0)
    now[0] = 0.6
    assert service.tick(right) is None and not service.active and len(player.aims) == 2
    assert service.controller.yaw == -12.0
    now[0] = 1.7  # the hold expired
    assert service.tick(right) is not None and service.active and len(player.aims) == 3
    assert service.controller.yaw == -18.0

    # A recorded move is stronger too, and it turns the head freely: the turn is forgotten.
    resets: list[int] = []
    service.reset_offset = lambda: resets.append(1)
    arbiter.claim(HeadOwner.MOVE, hold_seconds=2.0)
    assert resets == [1] and service.controller.yaw == 0.0
    now[0] = 2.0
    assert service.tick(right) is None and arbiter.owner is HeadOwner.MOVE
    arbiter.release(HeadOwner.MOVE)
    assert not service.quiet()

    # Grading / session end: the predicate says no, the head is released, nothing moves.
    allowed[0] = False
    now[0] = 2.3
    assert service.tick(right) is None and arbiter.owner is None and service.controller.face_count == 0
    allowed[0] = True

    # No face for two seconds: release, no motion at all.
    now[0] = 2.6
    assert service.tick(right) is not None and service.active
    now[0] = 2.9
    assert service.tick([]) is None and service.active  # a brief miss keeps the head where it is
    now[0] = 4.7
    assert service.tick([]) is None and not service.active and arbiter.owner is None
    count = len(player.aims)
    now[0] = 5.0
    assert service.tick([]) is None and len(player.aims) == count
    snapshot = service.snapshot()
    assert snapshot["tracking"] is False and snapshot["aims"] == count and snapshot["faces"] == 0 and snapshot["bearing"] is None
    assert "image" not in snapshot and "frame" not in snapshot


def test_service_thread_reads_the_fake_camera_and_reports_errors() -> None:
    class Exploding(FakeFaceDetector):
        def detect(self, frame: Any) -> list[FaceBox]:
            if frame == "boom":
                raise RuntimeError("model crashed")
            return super().detect(frame)

    camera = FakeCamera()
    service, player, arbiter, now, _ = make_service(camera=camera, detector=Exploding())
    service.start()
    try:
        assert service.enabled
        camera.push([face(260, 90)])
        wait_until(lambda: len(player.aims) == 1)
        camera.push("boom")
        wait_until(lambda: service.errors == 1)
        assert "model crashed" in service.last_error
    finally:
        service.stop()
    assert not service.enabled and camera.closed and arbiter.owner is None
    with pytest.raises(ValueError):
        make_service(weight=1.5)


def test_app_wires_tracking_only_when_enabled_and_with_the_physical_adapter(tmp_path: Path) -> None:
    model = tmp_path / "yunet.onnx"
    model.write_bytes(b"not a real model")
    off = create_app(Settings(database_path=tmp_path / "off.db"))
    with TestClient(off) as client:
        assert client.get("/api/device/diagnostics").json()["presence"]["tracking"] is None

    mock_only = create_app(
        Settings(database_path=tmp_path / "mock.db", face_tracking="on", face_model_path=model),
        presence_devices=PresenceDevices(camera=FakeCamera(), detector=FakeFaceDetector()),
    )
    with TestClient(mock_only) as client:
        presence = client.get("/api/device/diagnostics").json()["presence"]
        assert presence["tracking"] is None and any("physical Reachy adapter" in error for error in presence["errors"])

    camera = FakeCamera()
    settings = Settings(
        database_path=tmp_path / "track.db", robot_adapter="reachy", speech_output_adapter="reachy", tts_engine="fake",
        face_tracking="on", face_model_path=model, face_tracking_rate_hz=5.0, presentation_watchdog_seconds=0.4,
    )
    app = create_app(
        settings,
        audio=AudioDevices(tts=FakeTextToSpeech(), playback=FakeAudioPlayback(), capture=FakeAudioCapture()),
        presence_devices=PresenceDevices(camera=camera, detector=FakeFaceDetector()),
    )
    targets: list[Any] = []

    class Mini:
        def goto_target(self, *, head: Any, antennas: Any, duration: float) -> None:
            targets.append((head, antennas, duration))

        def __exit__(self, *_: Any) -> None:
            pass

    inner = app.state.presence.robot.inner
    inner._client_factory = lambda: Mini()
    inner._pose_factory = lambda motion: motion
    with TestClient(app) as client:
        tracking = client.get("/api/device/diagnostics").json()["presence"]["tracking"]
        assert tracking["enabled"] is True and tracking["tracking"] is False
        camera.push([face(260, 90)])
        time.sleep(0.3)
        assert app.state.presence.tracking.aims == 0  # no session: no tracking
        client.post("/api/session/start?developer=true", json={"learner": "tracker"})
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")
        wait_until(lambda: app.state.presence.arbiter.owner is None, timeout=3.0)
        camera.push([face(260, 90)])
        wait_until(lambda: app.state.presence.tracking.aims == 1)
        wait_until(lambda: any(getattr(head, "head_yaw_degrees", 0.0) < 0 for head, _, _ in targets))
        diagnostics = client.get("/api/device/diagnostics").json()["presence"]
        assert diagnostics["tracking"]["tracking"] is True and diagnostics["tracking"]["faces"] == 1
        assert diagnostics["tracking"]["bearing"]["yaw_degrees"] < 0 and diagnostics["arbiter"]["owner"] == "tracking"
        # A scored answer being graded performs THINKING: the behavior owns the head and tracking pauses.
        state = client.get("/api/state?developer=true").json()
        client.post("/api/answer?developer=true", json={"answer": state["question"]["expected_answer"]})
        wait_until(lambda: app.state.presence.arbiter.owner in {HeadOwner.BEHAVIOR, HeadOwner.MOVE})
        wait_until(lambda: app.state.presence.tracking.active is False)
        client.post("/api/session/stop?developer=true")
        wait_until(lambda: not app.state.engine.has_live_session)
        camera.push([face(260, 90)])
        time.sleep(0.3)
        assert app.state.presence.tracking.active is False
    assert camera.closed and inner.current_behavior is RobotBehavior.IDLE
