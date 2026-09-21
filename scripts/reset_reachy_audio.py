#!/usr/bin/env python3
"""Deliberately soft-reboot a halted Reachy Mini audio board (XMOS XVF3800).

Failure signature observed on the Pi: the USB device enumerates and its
device-information block answers, but every AEC / audio-manager /
post-processing control read fails and captured audio is digital silence.
Neither a USB port reset nor a robot power cycle restarts the DSP (the board
is bus-powered), while the firmware's own REBOOT control command does.

This tool changes no firmware, DSP or AEC parameter and saves nothing on the
board. It refuses to act unless the failure signature is present, asks for an
explicit confirmation, and verifies the DSP answers afterwards.
"""

from __future__ import annotations

import sys
import time
from typing import Any, Callable

PROBE_PARAMETERS = ("AUDIO_MGR_MIC_GAIN", "AEC_NUM_MICS", "PP_AGCONOFF")


def dsp_responding(device: Any) -> bool:
    for name in PROBE_PARAMETERS:
        try:
            device.read(name)
        except Exception:  # noqa: BLE001 - any control failure counts as halted
            return False
    return True


def recover(
    open_device: Callable[[], Any],
    *,
    confirm: Callable[[str], str] = input,
    sleep: Callable[[float], None] = time.sleep,
    settle_seconds: float = 12.0,
) -> str:
    """Return one of: healthy, cancelled, rebooted, still_halted, unreachable, missing."""
    device = open_device()
    if device is None:
        return "missing"
    try:
        if dsp_responding(device):
            return "healthy"
        if confirm("Audio DSP is halted. Type REBOOT to soft-reboot the audio board: ") != "REBOOT":
            return "cancelled"
        try:
            device.write("REBOOT", [1])
        except Exception:  # noqa: BLE001 - the control endpoint itself is dead
            return "unreachable"
    finally:
        try:
            device.close()
        except Exception:  # noqa: BLE001 - the board drops off the bus on reboot
            pass
    sleep(settle_seconds)
    device = open_device()
    if device is None:
        return "still_halted"
    try:
        return "rebooted" if dsp_responding(device) else "still_halted"
    finally:
        device.close()


def main() -> None:
    try:
        from reachy_mini.media.audio_control_utils import init_respeaker_usb
    except ImportError:
        raise SystemExit("Install the Reachy SDK (`uv sync --extra reachy-hardware`) first")
    outcome = recover(init_respeaker_usb)
    messages = {
        "healthy": "Audio DSP is responding; nothing was changed.",
        "cancelled": "Cancelled; nothing was changed.",
        "rebooted": "Audio board rebooted and its DSP is responding again.",
        "still_halted": "Audio board still does not respond; unplug the robot USB cable and retry, then contact Pollen support.",
        "unreachable": "Audio board rejects even its reboot request; unplug and re-plug the robot USB cable, then run this tool again.",
        "missing": "No Reachy Mini Audio USB device was found.",
    }
    print(messages[outcome])
    if outcome in {"still_halted", "unreachable", "missing"}:
        sys.exit(1)


if __name__ == "__main__":
    main()
