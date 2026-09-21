from __future__ import annotations

import hashlib
from pathlib import Path
import runpy

import pytest


RESTORE = runpy.run_path("scripts/restore_factory_esp32.py")
FLASH = runpy.run_path("scripts/flash_esp32.py")


def test_factory_restore_requires_exact_size_and_matching_sidecar(
    tmp_path: Path,
) -> None:
    verified_backup = RESTORE["verified_backup"]
    verified_backup.__globals__["FLASH_BYTES"] = 16
    backup = tmp_path / "factory.bin"
    backup.write_bytes(b"0123456789abcdef")

    with pytest.raises(RuntimeError, match="sidecar is missing"):
        verified_backup(backup)
    sidecar = tmp_path / "factory.bin.sha256"
    sidecar.write_text("", encoding="utf-8")
    with pytest.raises(RuntimeError, match="sidecar is empty"):
        verified_backup(backup)
    sidecar.write_text("0" * 64 + "  factory.bin\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="does not match"):
        verified_backup(backup)

    expected = hashlib.sha256(backup.read_bytes()).hexdigest()
    sidecar.write_text(f"{expected}  factory.bin\n", encoding="utf-8")
    assert verified_backup(backup) == expected


@pytest.mark.parametrize("script", [RESTORE, FLASH])
def test_flash_and_restore_refuse_ambiguous_targets(
    monkeypatch: pytest.MonkeyPatch, script: dict[str, object]
) -> None:
    monkeypatch.setattr(script["glob"], "glob", lambda _: [])  # type: ignore[index]
    with pytest.raises(RuntimeError, match="exactly one"):
        script["resolve_one_serial_device"]()  # type: ignore[operator]
    monkeypatch.setattr(
        script["glob"],  # type: ignore[index]
        "glob",
        lambda _: [
            "/dev/serial/by-id/usb-Espressif_one",
            "/dev/serial/by-id/usb-Espressif_two",
        ],
    )
    with pytest.raises(RuntimeError, match="found 2"):
        script["resolve_one_serial_device"]()  # type: ignore[operator]


def test_audio_board_recovery_only_reboots_a_halted_dsp() -> None:
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "reset_reachy_audio", Path(__file__).resolve().parents[1] / "scripts" / "reset_reachy_audio.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)

    class Board:
        def __init__(self, halted: bool) -> None:
            self.halted = halted
            self.writes: list[tuple[str, list[int]]] = []
            self.closed = 0

        def read(self, name: str):
            if self.halted:
                raise RuntimeError("Read attempt exceeds 100 times")
            return [0, 1]

        def write(self, name: str, values) -> None:
            self.writes.append((name, list(values)))
            self.halted = False

        def close(self) -> None:
            self.closed += 1

    healthy = Board(halted=False)
    assert module.recover(lambda: healthy, confirm=lambda _: "REBOOT", sleep=lambda _: None) == "healthy"
    assert healthy.writes == [] and healthy.closed == 1

    halted = Board(halted=True)
    assert module.recover(lambda: halted, confirm=lambda _: "no", sleep=lambda _: None) == "cancelled"
    assert halted.writes == []

    slept: list[float] = []
    assert module.recover(lambda: halted, confirm=lambda _: "REBOOT", sleep=slept.append) == "rebooted"
    assert halted.writes == [("REBOOT", [1])] and slept == [12.0]

    stubborn = Board(halted=True)
    stubborn.write = lambda name, values: None  # type: ignore[method-assign]
    assert module.recover(lambda: stubborn, confirm=lambda _: "REBOOT", sleep=lambda _: None) == "still_halted"
    assert module.recover(lambda: None, confirm=lambda _: "REBOOT", sleep=lambda _: None) == "missing"

    dead = Board(halted=True)

    def failing_write(name, values):
        raise OSError(5, "Input/Output Error")

    dead.write = failing_write  # type: ignore[method-assign]
    assert module.recover(lambda: dead, confirm=lambda _: "REBOOT", sleep=lambda _: None) == "unreachable"
