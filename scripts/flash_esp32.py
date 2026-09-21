#!/usr/bin/env python3
"""Flash the built application to exactly one runtime-discovered ESP32."""

from __future__ import annotations

import glob
from pathlib import Path
import shutil
import subprocess


ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "firmware" / "esp32"


def resolve_one_serial_device() -> str:
    devices = sorted(
        path
        for path in glob.glob("/dev/serial/by-id/*")
        if "Espressif" in Path(path).name
    )
    if len(devices) != 1:
        raise RuntimeError(
            f"Expected exactly one attached Espressif serial device; found {len(devices)}"
        )
    return devices[0]


def main() -> None:
    idf = shutil.which("idf.py")
    if idf is None:
        raise SystemExit("Activate the pinned ESP-IDF environment first")
    if not (PROJECT / "build" / "reachy_learning_display.bin").is_file():
        raise SystemExit("Build firmware/esp32 before flashing")
    port = resolve_one_serial_device()
    subprocess.run(
        [idf, "-C", str(PROJECT), "-p", port, "-b", "921600", "flash"],
        check=True,
    )
    print("Application flash completed with esptool segment hash verification.")


if __name__ == "__main__":
    main()
