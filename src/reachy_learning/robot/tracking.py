"""Face tracking: bounded head steering from face detections, camera-agnostic.

`FaceTrackingController` is pure arithmetic and drives every test: it takes
the faces seen in one frame and decides whether the head should turn, by how
much, and when. `FaceTrackingService` runs a camera and a detector on a
thread, asks the controller, and steers the robot through the head arbiter
only while tracking is allowed. Frames never leave the process, are never
stored, and the diagnostics carry only on/off, a face count, and a bearing.

Steering is relative to the current behavior's pose: the controller keeps the
yaw/pitch offset it has commanded so far, adds a bounded step towards the
face's bearing, and clamps the result to the motion profile's tracking
limits. A dead zone stops jitter, at most `rate_hz` updates per second are
issued, and after `lost_seconds` without a face nothing moves at all.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
import math
import threading
import time
from typing import Any, Callable

from .arbiter import HeadArbiter, HeadOwner
from .motions import DEFAULT_MOTION_PROFILE, TrackingLimits, tracking_limits


MAX_RATE_HZ = 5.0
MIN_RATE_HZ = 0.5
DEFAULT_RATE_HZ = 5.0
DEFAULT_DEAD_ZONE_DEGREES = 2.5
DEFAULT_STEP_DEGREES = 6.0
DEFAULT_LOST_SECONDS = 2.0
DEFAULT_MIN_FACE_FRACTION = 0.004  # a face this small (of the frame area) is noise, not the child
DEFAULT_TRACKING_SIZE = (320, 180)
# Reachy Mini Lite camera at 1920x1080 (crop scale 1.115), scaled to 320x180 by
# the SDK's `intrinsics_for_size`; recomputed from the SDK when it is installed.
DEFAULT_INTRINSICS = (186.0, 155.1, 158.8, 92.2)


@dataclass(frozen=True, slots=True)
class FaceBox:
    """One detected face in pixel coordinates: bounding box plus the nose point."""

    x: float
    y: float
    width: float
    height: float
    nose_x: float
    nose_y: float

    @property
    def area(self) -> float:
        return max(0.0, self.width) * max(0.0, self.height)


@dataclass(frozen=True, slots=True)
class Intrinsics:
    fx: float
    fy: float
    cx: float
    cy: float

    def bearing(self, u: float, v: float) -> tuple[float, float]:
        """Yaw and pitch (degrees) the head must turn to face pixel (u, v).

        Right in the image is a negative yaw (turn right), lower is a positive
        pitch (look down); matches the SDK's `look_at_image_pose`.
        """
        yaw = -math.degrees(math.atan2(u - self.cx, self.fx))
        pitch = math.degrees(math.atan2(v - self.cy, self.fy))
        return yaw, pitch


def default_intrinsics(size: tuple[int, int] = DEFAULT_TRACKING_SIZE) -> Intrinsics:
    """Lite camera intrinsics for the tracking frame size, from the SDK when available."""
    try:
        from reachy_mini.media.camera_constants import ReachyMiniLiteCamSpecs
        from reachy_mini.media.camera_utils import intrinsics_for_size

        spec = ReachyMiniLiteCamSpecs()
        matrix = intrinsics_for_size(spec.K, spec.default_resolution.value[3], size)
        return Intrinsics(float(matrix[0][0]), float(matrix[1][1]), float(matrix[0][2]), float(matrix[1][2]))
    except Exception:  # noqa: BLE001 - the SDK is optional; the defaults are the same numbers
        scale_x = size[0] / DEFAULT_TRACKING_SIZE[0]
        scale_y = size[1] / DEFAULT_TRACKING_SIZE[1]
        fx, fy, cx, cy = DEFAULT_INTRINSICS
        return Intrinsics(fx * scale_x, fy * scale_y, cx * scale_x, cy * scale_y)


@dataclass(frozen=True, slots=True)
class Aim:
    yaw_degrees: float
    pitch_degrees: float
    duration_seconds: float


class FaceTrackingController:
    """Decide bounded head steps from face detections; no hardware, no threads."""

    def __init__(
        self,
        *,
        intrinsics: Intrinsics,
        limits: TrackingLimits | None = None,
        profile: str = DEFAULT_MOTION_PROFILE,
        rate_hz: float = DEFAULT_RATE_HZ,
        dead_zone_degrees: float = DEFAULT_DEAD_ZONE_DEGREES,
        step_degrees: float = DEFAULT_STEP_DEGREES,
        lost_seconds: float = DEFAULT_LOST_SECONDS,
        min_face_fraction: float = DEFAULT_MIN_FACE_FRACTION,
    ) -> None:
        if not MIN_RATE_HZ <= float(rate_hz) <= MAX_RATE_HZ:
            raise ValueError(f"Tracking rate must be between {MIN_RATE_HZ:g} and {MAX_RATE_HZ:g} Hz")
        if not 0.5 <= float(dead_zone_degrees) <= 10.0:
            raise ValueError("Tracking dead zone must be between 0.5 and 10 degrees")
        if not 0.5 <= float(step_degrees) <= 10.0:
            raise ValueError("Tracking step must be between 0.5 and 10 degrees")
        if not 0.5 <= float(lost_seconds) <= 10.0:
            raise ValueError("Tracking lost timeout must be between 0.5 and 10 seconds")
        self.intrinsics = intrinsics
        self.limits = limits or tracking_limits(profile)
        self.rate_hz = float(rate_hz)
        self.interval = 1.0 / self.rate_hz
        self.dead_zone = float(dead_zone_degrees)
        self.step_degrees = float(step_degrees)
        self.lost_seconds = float(lost_seconds)
        self.min_face_fraction = float(min_face_fraction)
        self.yaw = 0.0
        self.pitch = 0.0
        self.last_face_at: float | None = None
        self.last_aim_at: float | None = None
        self.face_count = 0
        self.bearing: tuple[float, float] | None = None
        self.detections = 0
        self.frames = 0

    def reset_pose(self) -> None:
        """The head was re-centred by a behavior or a move; start offsets from zero again."""
        self.yaw = 0.0
        self.pitch = 0.0

    def forget(self) -> None:
        self.last_face_at = None
        self.bearing = None
        self.face_count = 0

    @property
    def has_face(self) -> bool:
        return self.last_face_at is not None

    def lost(self, now: float) -> bool:
        return self.last_face_at is None or now - self.last_face_at >= self.lost_seconds

    def select(self, faces: list[FaceBox], width: int, height: int) -> FaceBox | None:
        plausible = [face for face in faces if face.area >= self.min_face_fraction * width * height]
        if not plausible:
            return None
        return max(plausible, key=lambda face: face.area)

    def observe(self, faces: list[FaceBox], width: int, height: int, now: float) -> tuple[float, float] | None:
        """Record one frame's detections; return the raw bearing to the chosen face, if any."""
        self.frames += 1
        self.face_count = len(faces)
        face = self.select(faces, width, height)
        if face is None:
            if self.lost(now):
                self.bearing = None
                self.last_face_at = None
            return None
        self.detections += 1
        self.last_face_at = now
        yaw_delta, pitch_delta = self.intrinsics.bearing(face.nose_x, face.nose_y)
        self.bearing = (
            round(max(-90.0, min(90.0, yaw_delta)), 1),
            round(max(-90.0, min(90.0, pitch_delta)), 1),
        )
        return yaw_delta, pitch_delta

    def step(self, bearing: tuple[float, float], now: float) -> Aim | None:
        """Turn an observed bearing into a bounded, rate-limited head step, or None."""
        yaw_delta, pitch_delta = bearing
        if self.last_aim_at is not None and now - self.last_aim_at < self.interval - 1e-9:
            return None
        if math.hypot(yaw_delta, pitch_delta) < self.dead_zone:
            return None
        target_yaw = max(-self.limits.yaw_degrees, min(self.limits.yaw_degrees, self.yaw + self._clamp(yaw_delta)))
        target_pitch = max(-self.limits.pitch_degrees, min(self.limits.pitch_degrees, self.pitch + self._clamp(pitch_delta)))
        if abs(target_yaw - self.yaw) < 1e-6 and abs(target_pitch - self.pitch) < 1e-6:
            return None  # already at the limit in that direction
        self.yaw, self.pitch = target_yaw, target_pitch
        self.last_aim_at = now
        return Aim(round(self.yaw, 3), round(self.pitch, 3), round(self.interval, 3))

    def step_from(self, faces: list[FaceBox], width: int, height: int, now: float) -> Aim | None:
        """Consume one frame's detections and return the head step to issue, if any."""
        bearing = self.observe(faces, width, height, now)
        return self.step(bearing, now) if bearing is not None else None

    def _clamp(self, delta: float) -> float:
        return max(-self.step_degrees, min(self.step_degrees, delta))

    def snapshot(self) -> dict[str, Any]:
        return {
            "rate_hz": self.rate_hz,
            "dead_zone_degrees": self.dead_zone,
            "step_degrees": self.step_degrees,
            "lost_seconds": self.lost_seconds,
            "limits": {"yaw_degrees": self.limits.yaw_degrees, "pitch_degrees": self.limits.pitch_degrees},
            "offset": {"yaw_degrees": round(self.yaw, 1), "pitch_degrees": round(self.pitch, 1)},
            "faces": self.face_count,
            "bearing": {"yaw_degrees": self.bearing[0], "pitch_degrees": self.bearing[1]} if self.bearing else None,
            "frames": self.frames,
            "detections": self.detections,
        }


# ---- ports ---------------------------------------------------------------------------
class CameraPort(ABC):
    """Frames from the Reachy camera for tracking only; never stored, never sent."""

    @abstractmethod
    def read(self, timeout_seconds: float) -> Any | None:
        """Return the latest frame (adapter-specific object) or None when none arrived."""
        raise NotImplementedError

    @property
    @abstractmethod
    def size(self) -> tuple[int, int]:
        raise NotImplementedError

    @abstractmethod
    def describe(self) -> dict[str, Any]:
        raise NotImplementedError

    def close(self) -> None:
        """Release the device."""


class FaceDetectorPort(ABC):
    @abstractmethod
    def detect(self, frame: Any) -> list[FaceBox]:
        raise NotImplementedError

    @abstractmethod
    def describe(self) -> dict[str, Any]:
        raise NotImplementedError


class FakeCamera(CameraPort):
    """Hands out scripted frames; each frame is whatever the fake detector expects."""

    def __init__(self, size: tuple[int, int] = DEFAULT_TRACKING_SIZE) -> None:
        self._size = size
        self._frames: list[Any] = []
        self._lock = threading.Lock()
        self._available = threading.Event()
        self.reads = 0
        self.closed = False

    def push(self, frame: Any) -> None:
        with self._lock:
            self._frames.append(frame)
            self._available.set()

    def read(self, timeout_seconds: float) -> Any | None:
        self.reads += 1
        if not self._available.wait(timeout_seconds):
            return None
        with self._lock:
            frame = self._frames.pop(0) if self._frames else None
            if not self._frames:
                self._available.clear()
        return frame

    @property
    def size(self) -> tuple[int, int]:
        return self._size

    def describe(self) -> dict[str, Any]:
        return {"backend": "fake", "size": list(self._size)}

    def close(self) -> None:
        self.closed = True


class FakeFaceDetector(FaceDetectorPort):
    """A frame is a list of FaceBox (or None for no faces); the detector returns it."""

    def __init__(self) -> None:
        self.calls = 0

    def detect(self, frame: Any) -> list[FaceBox]:
        self.calls += 1
        return list(frame or [])

    def describe(self) -> dict[str, Any]:
        return {"backend": "fake"}


class FaceTrackingService:
    """Camera → detector → controller → arbiter → robot, on one background thread."""

    def __init__(
        self,
        *,
        camera: CameraPort,
        detector: FaceDetectorPort,
        controller: FaceTrackingController,
        arbiter: HeadArbiter,
        aim: Callable[[float, float, float], bool],
        allowed: Callable[[], bool],
        clock: Callable[[], float] = time.monotonic,
        weight: float = 1.0,
    ) -> None:
        if not 0.0 < float(weight) <= 1.0:
            raise ValueError("Tracking weight must be between 0 and 1")
        self.camera = camera
        self.detector = detector
        self.controller = controller
        self.arbiter = arbiter
        self.aim = aim
        self.allowed = allowed
        self.clock = clock
        self.weight = float(weight)
        self.enabled = False
        self.active = False  # the arbiter granted tracking and a face is being followed
        self.aims = 0
        self.refused = 0
        self.errors = 0
        self.last_error: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        # Lets the adapter forget its tracking turn when tracking does.
        self.reset_offset: Callable[[], None] = lambda: None
        arbiter.on_preempt(HeadOwner.TRACKING, self._preempted)

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            self.enabled = True
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="reachy-face-tracking", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            thread, self._thread = self._thread, None
            self.enabled = False
            self._stop.set()
        if thread is not None:
            thread.join(timeout=3.0)
        self._release()
        self.camera.close()

    def _preempted(self) -> None:
        # Something stronger took the head. A behavior composes on our offset
        # (the adapter keeps facing the child), so only a recorded move, which
        # turns the head freely, makes the offset stale.
        if self.arbiter.owner is HeadOwner.MOVE:
            self.controller.reset_pose()
            self.reset_offset()
        self.active = False

    def _release(self) -> None:
        if self.active:
            self.arbiter.release(HeadOwner.TRACKING)
            self.active = False
        self.controller.reset_pose()
        self.reset_offset()

    def quiet(self, seconds: float = 3.0) -> bool:
        """True while tracking holds the head but has not moved it for `seconds` (the face is centred)."""
        last = self.controller.last_aim_at
        return self.active and self.controller.has_face and last is not None and self.clock() - last >= seconds

    def tick(self, frame: Any) -> Aim | None:
        """Process one frame; exposed so tests can drive the loop deterministically."""
        now = self.clock()
        if not self.allowed():
            self._release()
            self.controller.forget()
            return None
        try:
            faces = self.detector.detect(frame)
        except Exception as exc:  # noqa: BLE001 - a detector fault is a diagnostic
            self.errors += 1
            self.last_error = f"detector failed: {str(exc)[:100]}"
            return None
        width, height = self.camera.size
        bearing = self.controller.observe(faces, width, height, now)
        if self.controller.lost(now):
            self._release()
            return None
        if bearing is None:
            return None
        if not self.arbiter.free_for(HeadOwner.TRACKING):
            # A behavior or a move owns the head: watch, but do not steer.
            self.active = False
            return None
        aim = self.controller.step(bearing, now)
        if aim is None:
            return None
        if not self.active:
            if not self.arbiter.claim(HeadOwner.TRACKING):
                self.refused += 1
                return None
            self.active = True
        scaled = Aim(round(aim.yaw_degrees * self.weight, 3), round(aim.pitch_degrees * self.weight, 3), aim.duration_seconds)
        if not self.aim(scaled.yaw_degrees, scaled.pitch_degrees, scaled.duration_seconds):
            self.refused += 1
            return None
        self.aims += 1
        return scaled

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                frame = self.camera.read(0.5)
            except Exception as exc:  # noqa: BLE001 - camera faults are diagnostics; keep trying
                self.errors += 1
                self.last_error = f"camera failed: {str(exc)[:100]}"
                self._release()
                self._stop.wait(1.0)
                continue
            if frame is None:
                if self.controller.lost(self.clock()):
                    self._release()
                continue
            try:
                self.tick(frame)
            except Exception as exc:  # noqa: BLE001
                self.errors += 1
                self.last_error = f"tracking failed: {str(exc)[:100]}"

    def snapshot(self) -> dict[str, Any]:
        """On/off, a face count, and a bounded bearing. Never an image or an identity."""
        return {
            "enabled": self.enabled,
            "tracking": self.active,
            "weight": self.weight,
            "aims": self.aims,
            "refused": self.refused,
            "errors": self.errors,
            "last_error": self.last_error,
            "camera": self.camera.describe(),
            "detector": self.detector.describe(),
            **self.controller.snapshot(),
        }


__all__ = [
    "Aim",
    "CameraPort",
    "DEFAULT_RATE_HZ",
    "FaceBox",
    "FaceDetectorPort",
    "FaceTrackingController",
    "FaceTrackingService",
    "FakeCamera",
    "FakeFaceDetector",
    "Intrinsics",
    "MAX_RATE_HZ",
    "default_intrinsics",
]
