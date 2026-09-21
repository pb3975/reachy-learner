"""Reachy Mini audio board (XMOS XVF3800) health and deliberate soft reboot.

The board can halt its DSP while it still enumerates on USB: capture becomes
digital silence and every AEC/audio-manager control read fails. A USB port
reset or a power cycle does not help (the board is bus-powered), the
firmware's own `REBOOT` control write does, in about twelve seconds.

`AudioBoardMonitor` answers two honest questions without pretending: does the
DSP respond to control reads (probed at most every `probe_interval_seconds`,
`None` when the SDK or the device is unavailable), and how many consecutive
silent captures the microphone has seen. `reset()` performs the soft reboot
and waits for the DSP to answer again; it is only ever called from the parent
console behind a confirmation, never automatically.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable


PROBE_PARAMETERS = ("AUDIO_MGR_MIC_GAIN", "AEC_NUM_MICS", "PP_AGCONOFF")
OUTCOMES = ("healthy", "rebooted", "still_halted", "unavailable")
DEFAULT_SETTLE_SECONDS = 12.0
DEFAULT_PROBE_INTERVAL_SECONDS = 30.0
DEFAULT_WATCHDOG_INTERVAL_SECONDS = 60.0
DEFAULT_WATCHDOG_COOLDOWN_SECONDS = 600.0
Opener = Callable[[], Any]


def sdk_opener() -> Opener | None:
    """The official SDK's USB control opener, or None when the SDK is not installed."""
    try:
        from reachy_mini.media.audio_control_utils import init_respeaker_usb
    except Exception:  # noqa: BLE001 - optional hardware extra
        return None
    return init_respeaker_usb


def dsp_responding(device: Any) -> bool:
    for name in PROBE_PARAMETERS:
        try:
            device.read(name)
        except Exception:  # noqa: BLE001 - any control failure counts as halted
            return False
    return True


def _close(device: Any) -> None:
    try:
        device.close()
    except Exception:  # noqa: BLE001 - the board drops off the bus on reboot
        pass


class AudioBoardMonitor:
    def __init__(
        self,
        open_device: Opener | None,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        settle_seconds: float = DEFAULT_SETTLE_SECONDS,
        probe_interval_seconds: float = DEFAULT_PROBE_INTERVAL_SECONDS,
        silent_streak: Callable[[], int] = lambda: 0,
    ) -> None:
        if not 1.0 <= float(settle_seconds) <= 60.0:
            raise ValueError("settle_seconds must be between 1 and 60 seconds")
        if not 1.0 <= float(probe_interval_seconds) <= 600.0:
            raise ValueError("probe_interval_seconds must be between 1 and 600 seconds")
        self.open_device = open_device
        self.clock = clock
        self.sleep = sleep
        self.settle_seconds = float(settle_seconds)
        self.probe_interval_seconds = float(probe_interval_seconds)
        self.silent_streak = silent_streak
        self._lock = threading.Lock()
        self._responding: bool | None = None
        self._probed_at: float | None = None
        self.last_probe_error: str | None = None
        self.probes = 0
        self.resets = 0
        self.last_reset: dict[str, Any] | None = None
        self.resetting = False
        self._watchdog: threading.Thread | None = None
        self._stop_watchdog = threading.Event()
        self.watchdog_interval_seconds: float | None = None
        self.watchdog_cooldown_seconds = DEFAULT_WATCHDOG_COOLDOWN_SECONDS
        self.watchdog_checks = 0
        self.watchdog_resets = 0
        self.last_watchdog_reset_at: float | None = None
        self.last_watchdog_outcome: str | None = None
        self.watchdog_busy: Callable[[], bool] = lambda: False
        # Called after a reset that brought the DSP back (console or watchdog).
        self.on_recovered: Callable[[], None] | None = None

    @property
    def available(self) -> bool:
        return self.open_device is not None

    def probe(self, *, force: bool = False) -> bool | None:
        """Refresh the cached DSP answer when it is stale; None when no board can be opened."""
        with self._lock:
            if self.resetting:
                return self._responding
            fresh = self._probed_at is not None and self.clock() - self._probed_at < self.probe_interval_seconds
            if fresh and not force:
                return self._responding
            self._responding = self._probe_now()
            self._probed_at = self.clock()
            return self._responding

    def _probe_now(self) -> bool | None:
        self.probes += 1
        if self.open_device is None:
            self.last_probe_error = "audio control SDK is not installed"
            return None
        try:
            device = self.open_device()
        except Exception as exc:  # noqa: BLE001 - USB enumeration problems are diagnostics
            self.last_probe_error = f"could not open the audio board: {str(exc)[:100]}"
            return None
        if device is None:
            self.last_probe_error = "no Reachy Mini Audio USB device was found"
            return None
        try:
            responding = dsp_responding(device)
        finally:
            _close(device)
        self.last_probe_error = None if responding else "DSP control reads fail"
        return responding

    def dsp_responding(self) -> bool | None:
        return self.probe()

    def ready(self) -> bool:
        """Auto-listen may start unless the board is known to be halted."""
        return self.probe() is not False

    def reset(self) -> str:
        """Soft-reboot a halted board and wait for its DSP; one of `OUTCOMES`."""
        with self._lock:
            if self.resetting:
                return "unavailable"
            self.resetting = True
        started = self.clock()
        try:
            outcome = self._reset_now()
        finally:
            with self._lock:
                self.resetting = False
                self.resets += 1
                self.last_reset = {
                    "outcome": outcome,
                    "seconds": round(self.clock() - started, 1),
                    "at_seconds_ago": 0.0,
                    "at": self.clock(),
                }
                self._probed_at = self.clock()
                self._responding = outcome in {"healthy", "rebooted"}
                self.last_probe_error = None if self._responding else "DSP control reads fail"
        if outcome == "rebooted" and self.on_recovered is not None:
            try:
                self.on_recovered()
            except Exception:  # noqa: BLE001 - recovery hooks never break the reset result
                pass
        return outcome

    def _reset_now(self) -> str:
        if self.open_device is None:
            return "unavailable"
        try:
            device = self.open_device()
        except Exception:  # noqa: BLE001
            return "unavailable"
        if device is None:
            return "unavailable"
        try:
            if dsp_responding(device):
                return "healthy"
            try:
                device.write("REBOOT", [1])
            except Exception:  # noqa: BLE001 - the control endpoint itself is dead
                return "unavailable"
        finally:
            _close(device)
        self.sleep(self.settle_seconds)
        try:
            device = self.open_device()
        except Exception:  # noqa: BLE001
            return "still_halted"
        if device is None:
            return "still_halted"
        try:
            return "rebooted" if dsp_responding(device) else "still_halted"
        finally:
            _close(device)

    # ---- watchdog (owner request 2026-09-05): reset a halted board by itself ----
    def start_watchdog(
        self,
        *,
        interval_seconds: float = DEFAULT_WATCHDOG_INTERVAL_SECONDS,
        cooldown_seconds: float = DEFAULT_WATCHDOG_COOLDOWN_SECONDS,
        busy: Callable[[], bool] | None = None,
    ) -> None:
        """Probe the DSP every `interval_seconds` while Reachy's audio is idle and
        soft-reboot a halted board, at most once per `cooldown_seconds`.

        `busy` reports whether a lesson turn owns the audio (speaking or listening);
        the watchdog never probes or resets while it does, so a reset can only
        interrupt silence. Every check and reset is visible in `snapshot()`.
        """
        if not 5.0 <= float(interval_seconds) <= 3600.0:
            raise ValueError("watchdog interval must be between 5 and 3600 seconds")
        if not 30.0 <= float(cooldown_seconds) <= 86400.0:
            raise ValueError("watchdog cooldown must be between 30 seconds and one day")
        if self.open_device is None or self._watchdog is not None:
            return
        self.watchdog_interval_seconds = float(interval_seconds)
        self.watchdog_cooldown_seconds = float(cooldown_seconds)
        if busy is not None:
            self.watchdog_busy = busy
        self._stop_watchdog.clear()
        self._watchdog = threading.Thread(target=self._watch, name="reachy-audio-watchdog", daemon=True)
        self._watchdog.start()

    def stop_watchdog(self) -> None:
        self._stop_watchdog.set()
        thread, self._watchdog = self._watchdog, None
        if thread is not None:
            thread.join(timeout=2.0)

    def watchdog_check(self) -> str | None:
        """One watchdog cycle: returns the reset outcome when a reset ran, else None."""
        self.watchdog_checks += 1
        try:
            if self.watchdog_busy():
                return None
        except Exception:  # noqa: BLE001 - a broken busy probe must not stop the watchdog
            return None
        if self.probe(force=True) is not False:
            return None
        if self.last_watchdog_reset_at is not None and self.clock() - self.last_watchdog_reset_at < self.watchdog_cooldown_seconds:
            return None
        try:
            if self.watchdog_busy():
                return None
        except Exception:  # noqa: BLE001
            return None
        outcome = self.reset()
        with self._lock:
            self.watchdog_resets += 1
            self.last_watchdog_reset_at = self.clock()
            self.last_watchdog_outcome = outcome
        return outcome

    def _watch(self) -> None:
        interval = self.watchdog_interval_seconds or DEFAULT_WATCHDOG_INTERVAL_SECONDS
        while not self._stop_watchdog.wait(interval):
            try:
                self.watchdog_check()
            except Exception:  # noqa: BLE001 - the watchdog thread must survive anything
                pass

    def snapshot(self, *, probe: bool = True) -> dict[str, Any]:
        responding = self.probe() if probe else self._responding
        with self._lock:
            last_reset = dict(self.last_reset) if self.last_reset else None
            if last_reset is not None:
                last_reset["at_seconds_ago"] = round(self.clock() - float(last_reset.pop("at")), 1)
            return {
                "available": self.available,
                "dsp_responding": responding,
                "probed_seconds_ago": round(self.clock() - self._probed_at, 1) if self._probed_at is not None else None,
                "probe_interval_seconds": self.probe_interval_seconds,
                "last_probe_error": self.last_probe_error,
                "capture_silent_streak": int(self.silent_streak()),
                "resetting": self.resetting,
                "resets": self.resets,
                "last_reset": last_reset,
                "watchdog": {
                    "enabled": self._watchdog is not None,
                    "interval_seconds": self.watchdog_interval_seconds,
                    "cooldown_seconds": self.watchdog_cooldown_seconds,
                    "checks": self.watchdog_checks,
                    "resets": self.watchdog_resets,
                    "last_outcome": self.last_watchdog_outcome,
                    "last_reset_seconds_ago": (
                        round(self.clock() - self.last_watchdog_reset_at, 1) if self.last_watchdog_reset_at is not None else None
                    ),
                },
            }


__all__ = ["AudioBoardMonitor", "PROBE_PARAMETERS", "OUTCOMES", "DEFAULT_WATCHDOG_INTERVAL_SECONDS", "DEFAULT_WATCHDOG_COOLDOWN_SECONDS", "dsp_responding", "sdk_opener"]
