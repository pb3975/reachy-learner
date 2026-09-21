from __future__ import annotations

from collections import deque
import threading
import time
from typing import Any, Callable

from .base import RobotPort
from .behaviors import RobotBehavior
from .motions import (
    DEFAULT_MOTION_PROFILE,
    INIT_ANTENNAS_RAD,
    MAX_IDLE_STEP_SECONDS,
    MOTION_PROFILES,
    BehaviorMotion,
    IdleStep,
    motion_for,
    tracking_limits,
)
from .moves import MoveEntry, MoveFinished, MovePort


MAX_HISTORY = 32
# Recorded moves ease into their first frame over this long instead of jumping.
MOVE_LEAD_IN_SECONDS = 0.3
# After a recorded move or an idle sequence the head settles back on the
# current behavior's pose in this long.
SETTLE_SECONDS = 0.4
MIN_AIM_SECONDS = 0.1
MAX_AIM_SECONDS = 1.0


class ReachyMiniRobot(RobotPort, MovePort):
    """Physical Reachy Mini Lite through the local official daemon.

    Lesson code still only names behaviors. Motions are executed on a worker
    thread so a slow serial link never stalls the lesson loop; only the newest
    requested behavior is kept when several arrive while one is in progress.
    The daemon connection is localhost-only, media-free, lazily established,
    and retried with bounded backoff; failures are diagnostics, not lesson
    errors. Closing returns the robot to the neutral pose before disconnecting.

    Presence additions (all adapter concerns, never visible to lesson code):

    - `play_move` plays one allowlisted recorded move through the SDK with
      `sound=False`; the app plays sounds itself. A named behavior arriving
      mid-move cancels it (`cancel_move`) within one playback iteration.
    - `aim` composes a bounded face-tracking yaw/pitch offset on top of the
      current behavior's pose; `play_idle` runs a short procedural sequence.
      Both are dropped the moment a behavior is pending, so a lesson action is
      never delayed by more than one short goto.
    """

    def __init__(
        self,
        *,
        port: int = 8000,
        duration_seconds: float = 0.6,
        motion_scale: float = 1.0,
        motion_profile: str = DEFAULT_MOTION_PROFILE,
        client_factory: Callable[[], Any] | None = None,
        pose_factory: Callable[[BehaviorMotion], Any] | None = None,
        move_factory: Callable[[dict[str, Any]], Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not 0.2 <= duration_seconds <= 3.0:
            raise ValueError("Motion duration must be between 0.2 and 3 seconds")
        if not 0.0 <= motion_scale <= 1.0:
            raise ValueError("Motion scale must be between 0 and 1")
        if motion_profile not in MOTION_PROFILES:
            raise ValueError(f"Unknown motion profile: {motion_profile}")
        self.port = port
        self.duration_seconds = duration_seconds
        self.motion_scale = motion_scale
        self.motion_profile = motion_profile
        self._client_factory = client_factory or self._default_client_factory
        self._pose_factory = pose_factory or self._default_pose_factory
        self._move_factory = move_factory or self._default_move_factory
        self._clock = clock
        self._sleep = sleep
        self._current_behavior = RobotBehavior.IDLE
        self._mini: Any = None
        self._pending: RobotBehavior | None = None
        self._pending_move: tuple[MoveEntry, dict[str, Any], MoveFinished, RobotBehavior | None] | None = None
        self._pending_aim: tuple[float, float, float] | None = None
        self._pending_idle: tuple[str, tuple[IdleStep, ...], MoveFinished] | None = None
        self._playing_move: str | None = None
        self._move_cancel_requested = False
        # Where face tracking has turned the head (yaw, pitch degrees). Behavior
        # gotos and idle steps compose on it so a nod keeps facing the child;
        # recorded moves and a lost face clear it.
        self._tracking_offset = (0.0, 0.0)
        self._condition = threading.Condition()
        self._closed = False
        self.connected = False
        self.last_error: str | None = None
        self.performed: deque[str] = deque(maxlen=MAX_HISTORY)
        self.moves_played = 0
        self.moves_cancelled = 0
        self.aims = 0
        self.idles_played = 0
        self._retry_at = 0.0
        self._retry_delay = 2.0
        self._worker = threading.Thread(target=self._run, name="reachy-motion", daemon=True)
        self._worker.start()

    def _default_client_factory(self) -> Any:
        try:
            from reachy_mini import ReachyMini
        except ImportError as exc:
            raise RuntimeError(
                "Install the Reachy SDK with `uv sync --extra reachy-hardware`."
            ) from exc
        return ReachyMini(
            connection_mode="localhost_only",
            port=self.port,
            media_backend="no_media",
            timeout=3.0,
        )

    @staticmethod
    def _default_pose_factory(motion: BehaviorMotion) -> Any:
        from reachy_mini.utils import create_head_pose

        return create_head_pose(
            z=motion.head_z_mm,
            roll=motion.head_roll_degrees,
            pitch=motion.head_pitch_degrees,
            yaw=motion.head_yaw_degrees,
            mm=True,
            degrees=True,
        )

    @staticmethod
    def _default_move_factory(trajectory: dict[str, Any]) -> Any:
        from reachy_mini.motion.recorded_move import RecordedMove

        return RecordedMove(trajectory, sound_path=None)

    @property
    def current_behavior(self) -> RobotBehavior:
        return self._current_behavior

    def perform(self, behavior: RobotBehavior) -> None:
        if not isinstance(behavior, RobotBehavior):
            raise ValueError("Physical robot requires a named RobotBehavior")
        with self._condition:
            if self._closed:
                return
            self._pending = behavior
            # A behavior always wins: whatever else was waiting is dropped and
            # a move in flight is told to stop at its next iteration.
            self._drop_pending_move("cancelled by behavior")
            self._drop_pending_idle("cancelled by behavior")
            self._pending_aim = None
            self._request_move_cancel()
            self._condition.notify_all()

    # ---- MovePort ----------------------------------------------------------------
    def play_move(
        self,
        entry: MoveEntry,
        trajectory: dict[str, Any],
        on_finished: MoveFinished,
        *,
        behavior: RobotBehavior | None = None,
    ) -> bool:
        if behavior is not None and not isinstance(behavior, RobotBehavior):
            raise ValueError("Move behavior must be a named RobotBehavior")
        with self._condition:
            if self._closed or self._pending_move is not None:
                return False
            if self._pending is not None:
                if behavior is None:
                    return False  # a lesson behavior is waiting; a bare move never jumps the queue
                # The move stands in for a newer behavior, which supersedes the
                # one still waiting (typically THINKING right before feedback).
                self._pending = None
            if self._playing_move is not None:
                self._request_move_cancel()  # only the newest move is kept
            self._pending_move = (entry, trajectory, on_finished, behavior)
            self._pending_idle = None
            self._pending_aim = None
            self._condition.notify_all()
            return True

    def cancel_move(self) -> None:
        with self._condition:
            self._drop_pending_move("cancelled")
            self._request_move_cancel()

    @property
    def move_playing(self) -> bool:
        return self._playing_move is not None

    def _drop_pending_move(self, detail: str) -> None:
        """Caller holds the condition."""
        pending, self._pending_move = self._pending_move, None
        if pending is not None:
            self.moves_cancelled += 1
            self._finish_later(pending[2], detail)

    def _drop_pending_idle(self, detail: str) -> None:
        pending, self._pending_idle = self._pending_idle, None
        if pending is not None:
            self._finish_later(pending[2], detail)

    def _request_move_cancel(self) -> None:
        if self._playing_move is not None and self._mini is not None:
            try:
                self._mini.cancel_move()
            except Exception:  # noqa: BLE001 - the worker reports the move's outcome
                pass
            self._move_cancel_requested = True

    @staticmethod
    def _finish_later(callback: MoveFinished, detail: str | None) -> None:
        threading.Thread(target=lambda: callback(detail), name="reachy-move-callback", daemon=True).start()

    # ---- tracking and idle -------------------------------------------------------
    def aim(self, yaw_degrees: float, pitch_degrees: float, duration_seconds: float) -> bool:
        """Turn the head by a bounded offset from the current behavior's pose."""
        limits = tracking_limits(self.motion_profile)
        if abs(yaw_degrees) > limits.yaw_degrees + 1e-6 or abs(pitch_degrees) > limits.pitch_degrees + 1e-6:
            raise ValueError("Tracking aim exceeds the profile's limits")
        if not MIN_AIM_SECONDS <= float(duration_seconds) <= MAX_AIM_SECONDS:
            raise ValueError("Tracking aim duration is out of range")
        with self._condition:
            if self._closed or self._pending is not None or self._pending_move is not None or self._playing_move is not None:
                return False
            self._pending_aim = (float(yaw_degrees), float(pitch_degrees), float(duration_seconds))
            self._condition.notify_all()
            return True

    def play_idle(self, name: str, steps: tuple[IdleStep, ...], on_finished: MoveFinished) -> bool:
        for _, seconds in steps:
            if not 0.0 < seconds <= MAX_IDLE_STEP_SECONDS:
                raise ValueError("Idle step is too long")
        with self._condition:
            if self._closed or self._pending is not None or self._pending_move is not None or self._playing_move is not None or self._pending_idle is not None:
                return False
            self._pending_idle = (name, steps, on_finished)
            self._condition.notify_all()
            return True

    # ---- connection --------------------------------------------------------------
    def _connect(self) -> bool:
        if self._mini is not None:
            return True
        now = self._clock()
        if now < self._retry_at:
            return False
        try:
            self._mini = self._client_factory()
        except Exception as exc:  # noqa: BLE001 - hardware/daemon failures are diagnostics
            self.connected = False
            self.last_error = f"daemon unavailable: {str(exc)[:120]}"
            self._retry_at = now + self._retry_delay
            self._retry_delay = min(self._retry_delay * 2, 30.0)
            return False
        self.connected = True
        self.last_error = None
        self._retry_delay = 2.0
        return True

    def _disconnect(self) -> None:
        mini, self._mini = self._mini, None
        self.connected = False
        if mini is not None:
            try:
                mini.__exit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass

    def _base_motion(self) -> BehaviorMotion:
        return motion_for(self._current_behavior, scale=self.motion_scale, profile=self.motion_profile)

    @property
    def tracking_offset(self) -> tuple[float, float]:
        return self._tracking_offset

    def reset_tracking_offset(self) -> None:
        """Forget the tracking turn; the next behavior goto re-centres the head."""
        self._tracking_offset = (0.0, 0.0)

    def drop_connection(self) -> None:
        """Forget a daemon connection that is known to be dead (the daemon restarted)."""
        with self._condition:
            self._disconnect()
            self._retry_at = 0.0
            self._retry_delay = 2.0

    def _with_tracking(self, motion: BehaviorMotion) -> BehaviorMotion:
        yaw, pitch = self._tracking_offset
        if yaw == 0.0 and pitch == 0.0:
            return motion
        return BehaviorMotion(
            head_z_mm=motion.head_z_mm,
            head_roll_degrees=motion.head_roll_degrees,
            head_pitch_degrees=motion.head_pitch_degrees + pitch,
            antennas_rad=motion.antennas_rad,
            head_yaw_degrees=motion.head_yaw_degrees + yaw,
        )

    def _goto_motion(self, motion: BehaviorMotion, duration: float, *, antennas: bool = True) -> None:
        from_init = self._antenna_offset()
        self._mini.goto_target(
            head=self._pose_factory(motion),
            antennas=[from_init[0] + motion.antennas_rad[0], from_init[1] + motion.antennas_rad[1]] if antennas else None,
            duration=duration,
        )

    def _goto(self, behavior: RobotBehavior) -> None:
        motion = motion_for(behavior, scale=self.motion_scale, profile=self.motion_profile)
        # The behavior shows on top of the tracking turn, so the head keeps
        # facing the child while it nods, tilts, or lifts.
        self._goto_motion(self._with_tracking(motion), self.duration_seconds)

    @staticmethod
    def _antenna_offset() -> tuple[float, float]:
        return INIT_ANTENNAS_RAD

    # ---- worker ------------------------------------------------------------------
    def _run(self) -> None:
        while True:
            with self._condition:
                while (
                    self._pending is None
                    and self._pending_move is None
                    and self._pending_aim is None
                    and self._pending_idle is None
                    and not self._closed
                ):
                    self._condition.wait(timeout=0.5)
                if self._closed:
                    self._drop_pending_move("closed")
                    self._drop_pending_idle("closed")
                    return
                behavior, self._pending = self._pending, None
                move = aim = idle = None
                if behavior is None:
                    move, self._pending_move = self._pending_move, None
                    if move is None:
                        aim, self._pending_aim = self._pending_aim, None
                        if aim is None:
                            idle, self._pending_idle = self._pending_idle, None
            if not self._connect():
                with self._condition:
                    if behavior is not None and self._pending is None and not self._closed:
                        self._pending = behavior
                if move is not None:
                    move[2]("daemon unavailable")
                if idle is not None:
                    idle[2]("daemon unavailable")
                self._sleep(0.25)
                continue
            try:
                if behavior is not None:
                    self._goto(behavior)
                    self._current_behavior = behavior
                    self.performed.append(behavior.value)
                elif move is not None:
                    self._play_move_now(*move)
                elif aim is not None:
                    self._aim_now(*aim)
                elif idle is not None:
                    self._play_idle_now(*idle)
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"motion failed: {str(exc)[:120]}"
                self._disconnect()
                self._retry_at = self._clock() + self._retry_delay

    def _play_move_now(
        self,
        entry: MoveEntry,
        trajectory: dict[str, Any],
        on_finished: MoveFinished,
        behavior: RobotBehavior | None,
    ) -> None:
        detail: str | None = None
        self._move_cancel_requested = False
        with self._condition:
            self._playing_move = entry.name
        if behavior is not None:
            # The move stands in for this behavior: report it and settle on its pose.
            self._current_behavior = behavior
            self.performed.append(behavior.value)
        try:
            move = self._move_factory(trajectory)
            self._mini.play_move(move, initial_goto_duration=MOVE_LEAD_IN_SECONDS, sound=False)
            if self._move_cancel_requested:
                detail = "cancelled"
                self.moves_cancelled += 1
            else:
                self.moves_played += 1
                self.performed.append(f"move:{entry.name}")
        except Exception as exc:  # noqa: BLE001
            detail = f"move failed: {str(exc)[:100]}"
            raise
        finally:
            with self._condition:
                self._playing_move = None
            self._tracking_offset = (0.0, 0.0)  # the move turned the head freely
            if detail is None or detail == "cancelled":
                # Settle back on the current behavior's pose unless a behavior is
                # already waiting to do exactly that.
                if self._pending is None:
                    try:
                        self._goto_motion(self._base_motion(), SETTLE_SECONDS)
                    except Exception:  # noqa: BLE001 - reported through last_error on the next command
                        pass
            on_finished(detail)

    def _aim_now(self, yaw: float, pitch: float, duration: float) -> None:
        base = self._base_motion()
        self._tracking_offset = (yaw, pitch)
        composed = BehaviorMotion(
            head_z_mm=base.head_z_mm,
            head_roll_degrees=base.head_roll_degrees,
            head_pitch_degrees=base.head_pitch_degrees + pitch,
            antennas_rad=base.antennas_rad,
            head_yaw_degrees=yaw,
        )
        self._goto_motion(composed, duration, antennas=False)
        self.aims += 1

    def _play_idle_now(self, name: str, steps: tuple[IdleStep, ...], on_finished: MoveFinished) -> None:
        detail: str | None = None
        base = self._base_motion()
        try:
            for motion, seconds in steps:
                if self._pending is not None or self._pending_move is not None or self._closed:
                    detail = "cancelled"
                    break
                composed = BehaviorMotion(
                    head_z_mm=base.head_z_mm + motion.head_z_mm,
                    head_roll_degrees=base.head_roll_degrees + motion.head_roll_degrees,
                    head_pitch_degrees=base.head_pitch_degrees + motion.head_pitch_degrees,
                    antennas_rad=(base.antennas_rad[0] + motion.antennas_rad[0], base.antennas_rad[1] + motion.antennas_rad[1]),
                    head_yaw_degrees=motion.head_yaw_degrees,
                )
                self._goto_motion(self._with_tracking(composed), seconds)
            else:
                self.idles_played += 1
                self.performed.append(f"idle:{name}")
        except Exception as exc:  # noqa: BLE001
            detail = f"idle failed: {str(exc)[:100]}"
            raise
        finally:
            on_finished(detail)

    def diagnostics(self) -> dict[str, Any]:
        return {
            "adapter": "reachy",
            "connected": self.connected,
            "current_behavior": self._current_behavior.value,
            "motion_scale": self.motion_scale,
            "motion_profile": self.motion_profile,
            "duration_seconds": self.duration_seconds,
            "last_error": self.last_error,
            "performed": list(self.performed),
            "move_playing": self._playing_move,
            "moves_played": self.moves_played,
            "moves_cancelled": self.moves_cancelled,
            "aims": self.aims,
            "idles_played": self.idles_played,
            "tracking_offset": {"yaw_degrees": round(self._tracking_offset[0], 1), "pitch_degrees": round(self._tracking_offset[1], 1)},
        }

    def close(self) -> None:
        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._pending = None
            self._pending_aim = None
            self._drop_pending_move("closed")
            self._drop_pending_idle("closed")
            self._request_move_cancel()
            self._condition.notify_all()
        self._worker.join(timeout=self.duration_seconds + 3.0)
        self._tracking_offset = (0.0, 0.0)
        if self._mini is not None:
            try:
                self._goto(RobotBehavior.IDLE)
                self._current_behavior = RobotBehavior.IDLE
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"neutral return failed: {str(exc)[:120]}"
        self._disconnect()
