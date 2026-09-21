"""Presence wiring for the web app: moves, idle life, face tracking, and console routes.

Kept out of `app.py` so the application factory only gains a handful of
lines: `build_presence` assembles the arbiter, director, idle life, and
tracking service from settings (all off by default), and
`register_presence_routes` adds the console's Moves panel endpoints and the
diagnostics contributor.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import threading
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool

from reachy_learning.audio.cues import SoundCuePort
from reachy_learning.audio.ports import AudioClip, AudioPlaybackPort, AudioTurnLock
from reachy_learning.config import Settings
from reachy_learning.robot.arbiter import HeadArbiter
from reachy_learning.robot.base import RobotPort
from reachy_learning.robot.daemon import DaemonMonitor, http_prober, systemctl_restarter
from reachy_learning.robot.moves import MoveCatalog, MoveMoment
from reachy_learning.robot.presence import IdleLife, MoveSoundCues, PresenceDirector, PresenceRobot
from reachy_learning.robot.tracking import (
    CameraPort,
    FaceDetectorPort,
    FaceTrackingController,
    FaceTrackingService,
    default_intrinsics,
)


LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


@dataclass
class PresenceDevices:
    """Injectable camera and detector for tests; None selects the hardware adapters."""

    camera: CameraPort | None = None
    detector: FaceDetectorPort | None = None


@dataclass
class Presence:
    arbiter: HeadArbiter
    robot: RobotPort
    director: PresenceDirector
    idle: IdleLife | None
    tracking: FaceTrackingService | None
    catalog: MoveCatalog | None
    daemon: DaemonMonitor | None = None
    daemon_watchdog: bool = False
    errors: list[str] = field(default_factory=list)
    preview_lock: threading.Lock = field(default_factory=threading.Lock)

    def wrap_cues(self, inner: SoundCuePort) -> SoundCuePort:
        """Let an armed move's native sound take the procedural cue's place in the speech clip."""
        return MoveSoundCues(inner, self.director) if self.director.enabled else inner

    def start(self) -> None:
        if self.daemon is not None and self.daemon_watchdog:
            self.daemon.start_watchdog(busy=lambda: self.director.current is not None)
        if self.idle is not None:
            self.idle.start()
        if self.tracking is not None:
            self.tracking.start()

    def stop(self) -> None:
        if self.tracking is not None:
            self.tracking.stop()
        if self.idle is not None:
            self.idle.stop()
        if self.daemon is not None:
            self.daemon.stop_watchdog()

    def snapshot(self) -> dict[str, Any]:
        return {
            "arbiter": self.arbiter.snapshot(),
            "moves": self.director.snapshot(),
            "idle": self.idle.snapshot() if self.idle is not None else None,
            "tracking": self.tracking.snapshot() if self.tracking is not None else None,
            "daemon": self.daemon.snapshot() if self.daemon is not None else None,
            "errors": list(self.errors),
        }


def build_presence(
    settings: Settings,
    *,
    robot: RobotPort,
    session_id: Callable[[], Any],
    audio_busy: Callable[[], bool],
    session_live: Callable[[], bool],
    grading: Callable[[], bool],
    devices: PresenceDevices | None = None,
    daemon: DaemonMonitor | None = None,
) -> Presence:
    arbiter = HeadArbiter()
    errors: list[str] = []
    # Since PR #3 the lesson seed may be None (fresh per session); presence then
    # derives its own seed from each session id, so the base only needs to exist.
    base_seed = settings.random_seed if settings.random_seed is not None else 0
    mover = robot if hasattr(robot, "play_move") else None
    catalog: MoveCatalog | None = None
    if settings.moves == "on" and settings.moves_root is not None:
        try:
            catalog = MoveCatalog(settings.moves_root)
        except (ValueError, OSError) as exc:
            errors.append(f"move catalog rejected: {str(exc)[:120]}")
    director = PresenceDirector(
        catalog=catalog,
        mover=mover,
        arbiter=arbiter,
        enabled=settings.moves == "on" and catalog is not None and mover is not None,
        enabled_moments=frozenset(MoveMoment(name) for name in settings.moves_moments),
        base_seed=base_seed,
        session_id=session_id,
        audio_busy=audio_busy,
    )
    if settings.moves == "on" and mover is None:
        errors.append("moves need the physical Reachy adapter (REACHY_BUDDY_ROBOT=reachy)")

    tracking: FaceTrackingService | None = None
    if settings.face_tracking == "on":
        camera = devices.camera if devices is not None else None
        detector = devices.detector if devices is not None else None
        if camera is None or detector is None:
            try:
                from reachy_learning.robot.camera import GStreamerCamera, YuNetFaceDetector

                camera = camera or GStreamerCamera(
                    identity=settings.face_camera_id, fps=int(settings.face_tracking_rate_hz), mode=settings.face_camera_mode
                )
                detector = detector or YuNetFaceDetector(settings.face_model_path)
            except Exception as exc:  # noqa: BLE001 - tracking is optional; the lesson runs without it
                errors.append(f"face tracking unavailable: {str(exc)[:120]}")
                camera = detector = None
        aim = getattr(robot, "aim", None)
        if camera is not None and detector is not None and callable(aim):
            controller = FaceTrackingController(
                intrinsics=default_intrinsics(camera.size),
                profile=settings.reachy_motion_profile,
                rate_hz=settings.face_tracking_rate_hz,
            )
            tracking = FaceTrackingService(
                camera=camera,
                detector=detector,
                controller=controller,
                arbiter=arbiter,
                aim=aim,
                # Tracking runs while a session is live and pauses while a scored
                # answer is graded; behaviors and moves pause it through the arbiter.
                allowed=lambda: session_live() and not grading(),
                weight=settings.face_tracking_weight,
            )
        elif camera is not None and detector is not None:
            errors.append("face tracking needs the physical Reachy adapter (REACHY_BUDDY_ROBOT=reachy)")

    if tracking is not None:
        reset_offset = getattr(robot, "reset_tracking_offset", None)
        if callable(reset_offset):
            tracking.reset_offset = reset_offset

    idle: IdleLife | None = None
    if settings.idle_life == "on":
        if mover is None:
            errors.append("idle life needs the physical Reachy adapter (REACHY_BUDDY_ROBOT=reachy)")
        else:
            idle = IdleLife(
                mover=mover,
                arbiter=arbiter,
                # Only while a session is live, nothing is speaking, and no microphone turn is open.
                allowed=lambda: session_live() and not audio_busy() and not grading(),
                seed=base_seed,
                tracking_quiet=(lambda: tracking.quiet()) if tracking is not None else (lambda: False),
            )

    monitor = daemon
    if monitor is None and settings.robot_adapter == "reachy":
        monitor = DaemonMonitor(http_prober(settings.reachy_daemon_port), restarter=systemctl_restarter())
    if monitor is not None:
        drop = getattr(robot, "drop_connection", None)
        if callable(drop):
            monitor.on_restarted = drop

    def after_behavior(_behavior: Any, move_played: bool) -> None:
        # A recorded move turns the head freely; a plain behavior keeps the tracking turn.
        if move_played and tracking is not None:
            tracking.controller.reset_pose()

    presence_robot = PresenceRobot(robot, arbiter=arbiter, director=director, on_behavior=after_behavior)
    return Presence(
        arbiter=arbiter,
        robot=presence_robot,
        director=director,
        idle=idle,
        tracking=tracking,
        catalog=catalog,
        daemon=monitor,
        daemon_watchdog=settings.daemon_watchdog == "on",
        errors=errors,
    )


def register_presence_routes(
    app: FastAPI,
    presence: Presence,
    *,
    playback: AudioPlaybackPort | None,
    turn_lock: AudioTurnLock,
    session_live: Callable[[], bool],
    caller_allowed: Callable[[Request], bool],
) -> None:
    @app.get("/api/parent/moves")
    async def parent_moves() -> dict[str, object]:
        catalog = presence.catalog
        return {
            "enabled": presence.director.enabled,
            "catalog": catalog.describe() if catalog is not None else None,
            "moves": [entry.public_dict() for entry in catalog.entries()] if catalog is not None else [],
            "state": presence.snapshot(),
        }

    @app.post("/api/parent/moves/play")
    async def parent_move_play(
        request: Request,
        name: str = Query(min_length=1, max_length=32, pattern=r"^[a-z0-9][a-z0-9_-]*$"),
    ) -> dict[str, object]:
        """Play one allowlisted move on the robot now; loopback and allowlisted tailnet callers only."""
        client_host = request.client.host if request.client else ""
        if client_host not in LOCAL_HOSTS or not caller_allowed(request):
            raise HTTPException(status_code=403, detail="Move preview is only available locally")
        if presence.catalog is None or not presence.director.enabled:
            raise HTTPException(status_code=409, detail="Recorded moves are not enabled on this server")
        if session_live():
            raise HTTPException(status_code=409, detail="Stop the lesson before previewing moves")
        if not presence.preview_lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="A move preview is already playing")
        try:
            try:
                entry, sound = presence.director.preview(name)
            except KeyError:
                raise HTTPException(status_code=404, detail="Unknown move") from None
            except RuntimeError as exc:
                raise HTTPException(status_code=409, detail=str(exc)[:160]) from exc
            played_sound = False
            if sound is not None and playback is not None and turn_lock.acquire(AudioTurnLock.SPEAKER):
                played_sound = await run_in_threadpool(_play_sound, playback, sound, turn_lock)
        finally:
            presence.preview_lock.release()
        return {"move": entry.public_dict(), "sound_played": played_sound, "state": presence.snapshot()}


def _play_sound(playback: AudioPlaybackPort, clip: AudioClip, turn_lock: AudioTurnLock) -> bool:
    """Play a move's sound under the speaker side of the turn lock and wait for it."""
    done = threading.Event()
    outcome: dict[str, str | None] = {"detail": None}

    def finished(detail: str | None) -> None:
        outcome["detail"] = detail
        done.set()

    try:
        playback.play(clip, finished)
        done.wait(clip.duration_seconds + 3.0)
    except Exception as exc:  # noqa: BLE001 - a preview never breaks the console
        outcome["detail"] = str(exc)[:100]
    finally:
        playback.stop()
        turn_lock.release(AudioTurnLock.SPEAKER)
    return outcome["detail"] is None


__all__ = ["Presence", "PresenceDevices", "build_presence", "register_presence_routes"]
