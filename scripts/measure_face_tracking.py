#!/usr/bin/env python3
"""Measure the app-side face-tracking path on the Pi: CPU, detection rate, latency, motion.

Usage (on the Pi, inside the app venv, with the daemon running and the
learning-buddy service either stopped or idle):

  .venv/bin/python scripts/measure_face_tracking.py --seconds 600 --model ~/.local/share/reachy-learning-buddy/models/face_detection_yunet_2026may.onnx [--mode mjpeg|yuyv] [--steer]

Without `--steer` it only reads the camera and detects (no motion). With
`--steer` it drives the head through the same controller, arbiter, and
adapter the service uses, at most 5 updates per second, inside the profile's
tracking limits. It prints one summary line per 30 s and a final JSON block
with CPU (this process, from /proc), detection rate, detector latency, frame
rate, the largest bearing seen, and the largest commanded offset. No frame is
stored and no face detail beyond a count and a bearing is printed.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from reachy_learning.robot.arbiter import HeadArbiter  # noqa: E402
from reachy_learning.robot.camera import GStreamerCamera, YuNetFaceDetector  # noqa: E402
from reachy_learning.robot.tracking import FaceTrackingController, FaceTrackingService, default_intrinsics  # noqa: E402


def cpu_seconds() -> float:
    with open("/proc/self/stat", encoding="utf-8") as handle:
        fields = handle.read().rsplit(")", 1)[1].split()
    ticks = os.sysconf("SC_CLK_TCK")
    return (int(fields[11]) + int(fields[12])) / ticks


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seconds", type=float, default=600.0)
    parser.add_argument("--model", required=True)
    parser.add_argument("--mode", default="mjpeg", choices=("mjpeg", "yuyv"))
    parser.add_argument("--fps", type=int, default=5)
    parser.add_argument("--steer", action="store_true", help="move the head (needs the daemon on loopback)")
    parser.add_argument("--profile", default="default", choices=("default", "expressive"))
    args = parser.parse_args()

    camera = GStreamerCamera(fps=args.fps, mode=args.mode)
    detector = YuNetFaceDetector(Path(args.model).expanduser())
    controller = FaceTrackingController(intrinsics=default_intrinsics(camera.size), profile=args.profile, rate_hz=float(args.fps))
    arbiter = HeadArbiter()
    robot = None
    if args.steer:
        from reachy_learning.robot.reachy import ReachyMiniRobot

        robot = ReachyMiniRobot(motion_profile=args.profile)
        aim = robot.aim
    else:
        aim = lambda yaw, pitch, duration: True  # noqa: E731
    service = FaceTrackingService(camera=camera, detector=detector, controller=controller, arbiter=arbiter, aim=aim, allowed=lambda: True)
    service.enabled = True

    started = time.monotonic()
    cpu_start = cpu_seconds()
    last_report = started
    frames = 0
    detections = 0
    latencies: list[float] = []
    max_bearing = (0.0, 0.0)
    max_offset = (0.0, 0.0)
    report_frames = report_detections = 0
    try:
        while time.monotonic() - started < args.seconds:
            frame = camera.read(0.5)
            if frame is None:
                continue
            frames += 1
            report_frames += 1
            before = time.monotonic()
            service.tick(frame)
            latencies.append(time.monotonic() - before)
            if controller.bearing is not None:
                detections += 1
                report_detections += 1
                max_bearing = (max(max_bearing[0], abs(controller.bearing[0])), max(max_bearing[1], abs(controller.bearing[1])))
            max_offset = (max(max_offset[0], abs(controller.yaw)), max(max_offset[1], abs(controller.pitch)))
            now = time.monotonic()
            if now - last_report >= 30.0:
                elapsed = now - started
                cpu = (cpu_seconds() - cpu_start) / elapsed * 100.0
                print(
                    f"t={elapsed:5.0f}s frames={report_frames} faces_seen={report_detections} "
                    f"cpu={cpu:4.1f}% detector_ms={detector.describe()['mean_ms']} offset=({controller.yaw:.1f},{controller.pitch:.1f}) "
                    f"tracking={'on' if service.active else 'off'}",
                    flush=True,
                )
                last_report = now
                report_frames = report_detections = 0
    finally:
        elapsed = max(1e-6, time.monotonic() - started)
        cpu = (cpu_seconds() - cpu_start) / elapsed * 100.0
        latencies.sort()
        summary = {
            "mode": args.mode,
            "fps_requested": args.fps,
            "seconds": round(elapsed, 1),
            "frames": frames,
            "frame_rate": round(frames / elapsed, 2),
            "frames_with_face": detections,
            "detection_rate": round(detections / frames, 3) if frames else None,
            "process_cpu_percent_of_one_core": round(cpu, 1),
            "detector_mean_ms": detector.describe()["mean_ms"],
            "tick_p50_ms": round(1000 * latencies[len(latencies) // 2], 1) if latencies else None,
            "tick_p95_ms": round(1000 * latencies[int(len(latencies) * 0.95)], 1) if latencies else None,
            "max_bearing_degrees": {"yaw": round(max_bearing[0], 1), "pitch": round(max_bearing[1], 1)},
            "max_commanded_offset_degrees": {"yaw": round(max_offset[0], 1), "pitch": round(max_offset[1], 1)},
            "aims": service.aims,
            "refused": service.refused,
            "errors": service.errors,
            "last_error": service.last_error,
            "camera": camera.describe(),
        }
        print(json.dumps(summary, indent=1))
        camera.close()
        if robot is not None:
            robot.close()


if __name__ == "__main__":
    main()
