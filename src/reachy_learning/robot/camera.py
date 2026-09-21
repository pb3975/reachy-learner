"""Reachy camera frames and YuNet face detection for app-side tracking (hardware only).

The camera is opened by USB identity (`/dev/v4l/by-id/*<fragment>*-video-index0`),
never by `/dev/video<N>` number, through a small GStreamer pipeline that
delivers 320x180 BGR frames at a bounded rate to an appsink. Frames live in
memory for one detection and are never written anywhere.

The default mode is the camera's raw YUYV 1920x1080 at 5 fps: no JPEG decode,
and exactly the tracking rate (measured on the Pi on 2026-09-05: 4.5 frames/s,
6 % of one core including detection). The MJPEG 60 fps mode with frame
dropping is kept as an option but stalled after a few seconds on the Pi.

`YuNetFaceDetector` runs the pinned YuNet ONNX model (shipped to the Pi,
verified by hash, never downloaded at runtime) on ONNX Runtime with one CPU
thread, reusing the official SDK's decoding so detections match the daemon's
own tracker. Both classes import their heavy dependencies lazily so the
default application, the tests, and CI never need GStreamer, NumPy, or the SDK.
"""
from __future__ import annotations

import glob
import hashlib
from pathlib import Path
import threading
import time
from typing import Any

from .tracking import DEFAULT_TRACKING_SIZE, CameraPort, FaceBox, FaceDetectorPort


DEFAULT_CAMERA_ID = "Reachy_Mini_Camera"
DEFAULT_SOURCE = (1920, 1080)
CAMERA_MODES = ("mjpeg", "yuyv")


def find_camera_device(identity: str = DEFAULT_CAMERA_ID) -> Path:
    """The capture node of the camera whose USB identity contains `identity`."""
    matches = sorted(glob.glob(f"/dev/v4l/by-id/*{glob.escape(identity)}*-video-index0"))
    if len(matches) != 1:
        raise RuntimeError(f"Expected exactly one camera matching {identity!r}; found {len(matches)}")
    return Path(matches[0]).resolve()


def _gst() -> Any:
    try:
        import gi

        gi.require_version("Gst", "1.0")
        gi.require_version("GstApp", "1.0")
        from gi.repository import Gst, GstApp  # noqa: F401 - installs appsink.try_pull_sample
    except (ImportError, ValueError) as exc:  # pragma: no cover - hardware only
        raise RuntimeError("GStreamer Python bindings are not installed") from exc
    if not Gst.is_initialized():
        Gst.init(None)
    return Gst


class GStreamerCamera(CameraPort):
    """`v4l2src → (videorate) → decode → scale → BGR appsink`, at most `fps` frames per second."""

    def __init__(
        self,
        *,
        identity: str = DEFAULT_CAMERA_ID,
        size: tuple[int, int] = DEFAULT_TRACKING_SIZE,
        fps: int = 5,
        mode: str = "yuyv",
        source: tuple[int, int] = DEFAULT_SOURCE,
    ) -> None:
        if mode not in CAMERA_MODES:
            raise ValueError("Camera mode must be mjpeg or yuyv")
        if not 1 <= int(fps) <= 10:
            raise ValueError("Camera rate must be between 1 and 10 frames per second")
        self.identity = identity
        self._size = (int(size[0]), int(size[1]))
        self.fps = int(fps)
        self.mode = mode
        self.source = source
        self.device: Path | None = None
        self._pipeline: Any = None
        self._sink: Any = None
        self._lock = threading.Lock()
        self.frames = 0
        self.last_error: str | None = None
        self._numpy: Any = None

    @property
    def size(self) -> tuple[int, int]:
        return self._size

    def _open(self) -> None:
        Gst = _gst()
        import numpy

        self._numpy = numpy
        self.device = find_camera_device(self.identity)
        width, height = self._size
        src_w, src_h = self.source
        if self.mode == "mjpeg":
            # The Lite camera offers MJPEG at 60 fps only; drop before decoding so
            # the CPU pays for `fps` JPEG decodes per second, not sixty.
            description = (
                f"v4l2src device={self.device} ! image/jpeg,width={src_w},height={src_h},framerate=60/1 "
                f"! videorate drop-only=true ! image/jpeg,framerate={self.fps}/1 ! jpegdec "
                f"! videoscale ! videoconvert ! video/x-raw,format=BGR,width={width},height={height} "
                "! appsink name=sink drop=true max-buffers=1 sync=false"
            )
        else:
            description = (
                f"v4l2src device={self.device} ! video/x-raw,format=YUY2,width={src_w},height={src_h},framerate={self.fps}/1 "
                f"! videoscale ! videoconvert ! video/x-raw,format=BGR,width={width},height={height} "
                "! appsink name=sink drop=true max-buffers=1 sync=false"
            )
        pipeline = Gst.parse_launch(description)
        sink = pipeline.get_by_name("sink")
        if pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            pipeline.set_state(Gst.State.NULL)
            raise RuntimeError("Could not start the Reachy camera pipeline")
        self._pipeline, self._sink = pipeline, sink

    def read(self, timeout_seconds: float) -> Any | None:
        Gst = _gst()
        with self._lock:
            if self._pipeline is None:
                try:
                    self._open()
                except Exception as exc:  # noqa: BLE001
                    self.last_error = str(exc)[:120]
                    raise
            sink = self._sink
        sample = sink.emit("try-pull-sample", int(timeout_seconds * Gst.SECOND))
        if sample is None:
            message = self._pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR)
            if message is not None:
                error, _ = message.parse_error()
                self.last_error = f"camera error: {str(error.message)[:100]}"
                self.close()
                raise RuntimeError(self.last_error)
            return None
        structure = sample.get_caps().get_structure(0)
        width, height = structure.get_value("width"), structure.get_value("height")
        buffer = sample.get_buffer()
        data = buffer.extract_dup(0, buffer.get_size())
        self.frames += 1
        return self._numpy.frombuffer(data, dtype=self._numpy.uint8).reshape((height, width, 3))

    def describe(self) -> dict[str, Any]:
        return {
            "backend": "gstreamer-v4l2",
            "identity": self.identity,
            "resolved": self.device is not None,
            "mode": self.mode,
            "fps": self.fps,
            "size": list(self._size),
            "frames": self.frames,
            "last_error": self.last_error,
        }

    def close(self) -> None:
        with self._lock:
            pipeline, self._pipeline, self._sink = self._pipeline, None, None
        if pipeline is not None:
            try:
                pipeline.set_state(_gst().State.NULL)
            except Exception:  # noqa: BLE001
                pass


class YuNetFaceDetector(FaceDetectorPort):
    """The pinned YuNet model from a local file, decoded by the SDK's own routine."""

    MODEL_SHA256 = "ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0"

    def __init__(self, model_path: Path, *, score_threshold: float = 0.6, verify_hash: bool = True) -> None:
        self.model_path = Path(model_path)
        if not self.model_path.is_file():
            raise RuntimeError("The YuNet face model file is missing")
        digest = hashlib.sha256(self.model_path.read_bytes()).hexdigest()
        if verify_hash and digest != self.MODEL_SHA256:
            raise RuntimeError("The YuNet face model does not match the pinned hash")
        self.sha256 = digest
        try:
            import onnxruntime as ort
            from reachy_mini.vision.face_detector import FaceDetector
        except ImportError as exc:  # pragma: no cover - hardware only
            raise RuntimeError("ONNX Runtime and the Reachy SDK are required for face detection") from exc
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        options.log_severity_level = 3
        # Same decoder as the daemon's tracker, from a shipped file instead of a download.
        detector = FaceDetector.__new__(FaceDetector)
        detector._session = ort.InferenceSession(str(self.model_path), options, providers=["CPUExecutionProvider"])
        detector._input_name = detector._session.get_inputs()[0].name
        detector._output_names = [output.name for output in detector._session.get_outputs()]
        detector._score_threshold = float(score_threshold)
        detector._nms_threshold = 0.3
        self._detector = detector
        self.calls = 0
        self.total_seconds = 0.0

    def detect(self, frame: Any) -> list[FaceBox]:
        started = time.monotonic()
        faces = self._detector.detect(frame)
        self.total_seconds += time.monotonic() - started
        self.calls += 1
        return [
            FaceBox(
                x=float(face.bbox[0]),
                y=float(face.bbox[1]),
                width=float(face.bbox[2]),
                height=float(face.bbox[3]),
                nose_x=float(face.nose[0]),
                nose_y=float(face.nose[1]),
            )
            for face in faces
        ]

    def describe(self) -> dict[str, Any]:
        return {
            "backend": "yunet-onnxruntime",
            "model": self.model_path.name,
            "sha256": self.sha256[:12],
            "calls": self.calls,
            "mean_ms": round(1000.0 * self.total_seconds / self.calls, 1) if self.calls else None,
        }


__all__ = ["CAMERA_MODES", "DEFAULT_CAMERA_ID", "GStreamerCamera", "YuNetFaceDetector", "find_camera_device"]
