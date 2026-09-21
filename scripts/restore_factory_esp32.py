#!/usr/bin/env python3
"""Deliberately restore one verified 16 MiB factory backup to one ESP32."""

from __future__ import annotations

import argparse
import glob
import hashlib
from pathlib import Path
import subprocess
import sys


FLASH_BYTES = 16 * 1024 * 1024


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


def verified_backup(path: Path) -> str:
    if not path.is_file() or path.stat().st_size != FLASH_BYTES:
        raise RuntimeError("Factory backup must be an exact 16 MiB regular file")
    sidecar = path.with_name(path.name + ".sha256")
    if not sidecar.is_file():
        raise RuntimeError("Factory backup SHA-256 sidecar is missing")
    fields = sidecar.read_text(encoding="utf-8").split()
    if not fields:
        raise RuntimeError("Factory backup SHA-256 sidecar is empty")
    expected = fields[0].lower()
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    actual = digest.hexdigest()
    if len(expected) != 64 or expected != actual:
        raise RuntimeError("Factory backup SHA-256 does not match its sidecar")
    return actual


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "backup",
        type=Path,
        help="gitignored 16 MiB backup with an adjacent .sha256 sidecar",
    )
    arguments = parser.parse_args()
    digest = verified_backup(arguments.backup)
    port = resolve_one_serial_device()
    print("Verified one 16 MiB factory image and exactly one Espressif target.")
    print(f"Backup SHA-256: {digest}")
    if input("Type RESTORE to overwrite the device flash: ") != "RESTORE":
        raise SystemExit("Restore cancelled")
    base = [
        sys.executable, "-m", "esptool", "--chip", "esp32s3",
        "--port", port, "--baud", "921600",
        "--before", "default_reset", "--after", "hard_reset",
    ]
    subprocess.run(
        [*base, "write_flash", "--flash_size", "16MB", "0x0", str(arguments.backup)],
        check=True,
    )
    subprocess.run(
        [*base, "verify_flash", "0x0", str(arguments.backup)],
        check=True,
    )
    print("Factory restore completed and the full image digest matched the device.")


if __name__ == "__main__":
    main()
