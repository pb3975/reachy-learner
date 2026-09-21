from __future__ import annotations

from array import array
from collections import deque
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
import sys
import tempfile
import threading
import time
from typing import Any, Callable
import wave

from reachy_learning.audio.cues import SilentSoundCues, SoundCuePort, prepend_cue
from reachy_learning.audio.ports import (
    AudioCaptureError,
    AudioCapturePort,
    AudioPlaybackError,
    AudioPlaybackPort,
    AudioStreamPort,
    AudioTurnLock,
    TextToSpeechError,
    TextToSpeechPort,
)

from reachy_learning.robot.behaviors import RobotBehavior

from .output import SpeechOutputPort
from .provider import SpeechGateway
from .stt import SpeechToTextError, SpeechToTextPort, Transcript


MAX_HISTORY = 32
MAX_TEXT = 320
# Two consecutive synthesis/playback failures mark the speaker degraded; while
# degraded, new events fail immediately (releasing learner input) and one real
# attempt is retried after this many seconds so a recovered speaker clears it.
DEGRADED_AFTER_FAILURES = 2
DEGRADED_RETRY_SECONDS = 30.0
SPEAKER_UNAVAILABLE = "Reachy speaker is unavailable; the lesson continues without sound"
MICROPHONE_SILENCE = "Microphone delivered silence: check the Reachy microphone"
NO_SPEECH = "No speech was detected. Please try again."
MICROPHONE_MODES = ("file", "stream")
Dispatch = Callable[[Callable[[], None]], None]
TransitionHandler = Callable[[int, str, str | None], dict[str, Any]]


class ReachySpeakerState(StrEnum):
    IDLE = "idle"
    QUEUED = "queued"
    SPEAKING = "speaking"
    PAUSED = "paused"
    COMPLETED = "completed"
    INTERRUPTED = "interrupted"
    ERROR = "error"
    TIMEOUT = "timeout"


@dataclass(frozen=True, slots=True)
class SpeakerRecord:
    revision: int
    state: ReachySpeakerState
    text: str
    detail: str | None = None


@dataclass(slots=True)
class _Job:
    revision: int
    text: str
    behavior: RobotBehavior | None = None
    cancelled: bool = False


class ReachySpeaker(SpeechOutputPort):
    """Presentation owner that renders each event once and plays it on Reachy.

    The coordinator enqueues text with its revision; a worker synthesizes it
    offline, reports `start` through the presentation acknowledgement path,
    plays the clip on the named Reachy output, and reports `complete`, `error`
    or a bounded `timeout`. Parent/coordinator transitions (pause, resume,
    interrupt) drive the playback device directly. A newer revision cancels
    anything queued or playing, so speech is never doubled.
    """

    CLIENT_ID = "reachy-speaker"

    def __init__(
        self,
        *,
        tts: TextToSpeechPort,
        playback: AudioPlaybackPort,
        turn_lock: AudioTurnLock,
        clock: Callable[[], float] = time.monotonic,
        ack_timeout_seconds: float = 5.0,
        turn_wait_seconds: float = 2.0,
        degraded_retry_seconds: float = DEGRADED_RETRY_SECONDS,
        cues: SoundCuePort | None = None,
    ) -> None:
        if not 1.0 <= float(degraded_retry_seconds) <= 600.0:
            raise ValueError("degraded_retry_seconds must be between 1 and 600 seconds")
        self.tts = tts
        self.cues: SoundCuePort = cues or SilentSoundCues()
        self.cues_played = 0
        self.turn_wait_seconds = turn_wait_seconds
        self.degraded_retry_seconds = float(degraded_retry_seconds)
        self.consecutive_failures = 0
        self.degraded = False
        self.last_failure_at: float | None = None
        self.playback = playback
        self.turn_lock = turn_lock
        self.clock = clock
        self.ack_timeout_seconds = ack_timeout_seconds
        self.on_transition: TransitionHandler | None = None
        self.dispatch: Dispatch = lambda callback: callback()
        self.history: deque[SpeakerRecord] = deque(maxlen=MAX_HISTORY)
        self.state = ReachySpeakerState.IDLE
        self.latest_text = ""
        self.revision = 0
        self.last_error: str | None = None
        self._cancel_capture: Callable[[], None] | None = None
        self._job: _Job | None = None
        self._condition = threading.Condition()
        self._closed = False
        self._worker = threading.Thread(target=self._run, name="reachy-speaker", daemon=True)
        self._worker.start()

    # ---- SpeechOutputPort -------------------------------------------------
    @property
    def active(self) -> bool:
        return self.state in {
            ReachySpeakerState.QUEUED,
            ReachySpeakerState.SPEAKING,
            ReachySpeakerState.PAUSED,
        }

    def set_capture_canceller(self, callback: Callable[[], None]) -> None:
        self._cancel_capture = callback

    def speak(self, text: str, *, revision: int | None = None, behavior: RobotBehavior | None = None) -> None:
        cleaned = text.strip()
        if not cleaned or len(cleaned) > MAX_TEXT:
            raise ValueError(f"Reachy speaker text must be 1-{MAX_TEXT} characters")
        if behavior is not None and not isinstance(behavior, RobotBehavior):
            raise ValueError("Reachy speaker behavior must be a named RobotBehavior")
        if revision is None or isinstance(revision, bool) or revision < 1:
            raise ValueError("Reachy speaker requires the presentation revision")
        with self._condition:
            if self._closed:
                raise RuntimeError("Reachy speaker is closed")
            if self._job is not None and not self._job.cancelled:
                self._job.cancelled = True
                self.playback.stop()
                if self.active:
                    self._record(ReachySpeakerState.INTERRUPTED, "replaced_by_new_revision")
            if self._cancel_capture is not None:
                self._cancel_capture()
            self.revision = revision
            self.latest_text = cleaned
            self._job = _Job(revision=revision, text=cleaned, behavior=behavior)
            self._record(ReachySpeakerState.QUEUED)
            self._condition.notify_all()

    def presentation_transition(self, action: str, detail: str | None = None) -> bool:
        with self._condition:
            job = self._job
            if action == "start":
                if self.state is not ReachySpeakerState.QUEUED or job is None or job.cancelled:
                    return False
                self._record(ReachySpeakerState.SPEAKING)
                return True
            if action == "pause":
                if self.state is not ReachySpeakerState.SPEAKING:
                    return False
                self.playback.pause()
                self._record(ReachySpeakerState.PAUSED)
                return True
            if action == "resume":
                if self.state is not ReachySpeakerState.PAUSED:
                    return False
                self.playback.resume()
                self._record(ReachySpeakerState.SPEAKING)
                return True
            if action == "complete":
                if self.state is not ReachySpeakerState.SPEAKING:
                    return False
                self._finish_job(ReachySpeakerState.COMPLETED, None)
                return True
            if action in {"interrupt", "error", "timeout"}:
                if not self.active:
                    return False
                target = {
                    "interrupt": ReachySpeakerState.INTERRUPTED,
                    "error": ReachySpeakerState.ERROR,
                    "timeout": ReachySpeakerState.TIMEOUT,
                }[action]
                self._finish_job(target, detail)
                return True
            raise ValueError(f"Unknown Reachy speaker action: {action}")

    def snapshot(self) -> dict[str, Any]:
        with self._condition:
            return {
                "text": self.latest_text,
                "revision": self.revision,
                "state": self.state.value,
                "last_error": self.last_error,
                "degraded": self.degraded,
                "consecutive_failures": self.consecutive_failures,
                "diagnostic": SPEAKER_UNAVAILABLE if self.degraded else None,
                "engine": self.tts.describe(),
                "device": self.playback.describe(),
                "cues": {**self.cues.describe(), "played": self.cues_played},
                "history": [asdict(item) for item in self.history],
            }

    def close(self) -> None:
        with self._condition:
            if self._closed:
                return
            self._closed = True
            if self._job is not None:
                self._job.cancelled = True
            self._condition.notify_all()
        self.playback.stop()
        self.turn_lock.release(AudioTurnLock.SPEAKER)
        self._worker.join(timeout=3.0)
        self.playback.close()

    # ---- internals --------------------------------------------------------
    def _record(self, state: ReachySpeakerState, detail: str | None = None) -> None:
        self.state = state
        if state in {ReachySpeakerState.ERROR, ReachySpeakerState.TIMEOUT}:
            self.last_error = (detail or state.value)[:160]
        self.history.append(
            SpeakerRecord(self.revision, state, self.latest_text, (detail or "")[:160] or None)
        )

    def _finish_job(self, state: ReachySpeakerState, detail: str | None) -> None:
        """Caller holds the condition."""
        if self._job is not None:
            self._job.cancelled = True
        self.playback.stop()
        self.turn_lock.release(AudioTurnLock.SPEAKER)
        self._record(state, detail)

    def _report(self, revision: int, action: str, detail: str | None) -> dict[str, Any]:
        """Run the coordinator acknowledgement on the lesson thread and wait for it."""
        handler = self.on_transition
        if handler is None:
            return {"accepted": False, "duplicate": False, "stale": True}
        done = threading.Event()
        result: dict[str, Any] = {"accepted": False, "duplicate": False, "stale": True}

        def callback() -> None:
            try:
                outcome = handler(revision, action, detail)
                if isinstance(outcome, dict):
                    result.update(outcome)
            except Exception as exc:  # noqa: BLE001 - never let the worker die
                result["error"] = str(exc)[:160]
            finally:
                done.set()

        self.dispatch(callback)
        done.wait(self.ack_timeout_seconds)
        return result

    def _run(self) -> None:
        try:
            self.tts.warm_up()
        except Exception as exc:  # noqa: BLE001 - reported again on first use
            self.last_error = f"Speech engine warm-up failed: {str(exc)[:120]}"
        while True:
            with self._condition:
                while self._job is None or self._job.cancelled or self.state is not ReachySpeakerState.QUEUED:
                    if self._closed:
                        return
                    self._condition.wait(timeout=0.25)
                    if self._closed:
                        return
                job = self._job
            self._process(job)

    def _note_failure(self) -> None:
        """Caller holds the condition."""
        self.consecutive_failures += 1
        self.last_failure_at = self.clock()
        if self.consecutive_failures >= DEGRADED_AFTER_FAILURES:
            self.degraded = True

    def _note_success(self) -> None:
        """Caller holds the condition."""
        self.consecutive_failures = 0
        self.degraded = False

    def _should_skip_degraded(self) -> bool:
        with self._condition:
            if not self.degraded:
                return False
            retry_due = (
                self.last_failure_at is None
                or self.clock() - self.last_failure_at >= self.degraded_retry_seconds
            )
            return not retry_due

    def _process(self, job: _Job) -> None:
        if self._should_skip_degraded():
            self._fail(job, SPEAKER_UNAVAILABLE, count=False)
            return
        try:
            clip = self.tts.synthesize(job.text)
        except (TextToSpeechError, ValueError) as exc:
            self._fail(job, f"Speech synthesis failed: {str(exc)[:120]}")
            return
        cue = self.cues.cue_for(job.behavior) if job.behavior is not None else None
        if cue is not None:
            try:
                clip = prepend_cue(cue, clip)
                self.cues_played += 1
            except ValueError:
                pass  # a malformed cue never blocks speech
        if job.cancelled:
            return
        if not self._acquire_turn(job):
            if not job.cancelled:
                self._fail(job, "Reachy audio is busy", count=False)
            return
        started = self._report(job.revision, "start", None)
        if not started.get("accepted"):
            self.turn_lock.release(AudioTurnLock.SPEAKER)
            with self._condition:
                if self._job is job and not job.cancelled:
                    job.cancelled = True
                    self._record(ReachySpeakerState.INTERRUPTED, "start_not_accepted")
            return
        if job.cancelled:
            self.turn_lock.release(AudioTurnLock.SPEAKER)
            return

        def finished(detail: str | None) -> None:
            if job.cancelled:
                return
            with self._condition:
                if detail is None:
                    self._note_success()
                else:
                    self._note_failure()
                    if self.degraded:
                        detail = f"{SPEAKER_UNAVAILABLE} ({detail[:80]})"
            if detail is None:
                self._report(job.revision, "complete", None)
            else:
                self._report(job.revision, "error", detail)
            with self._condition:
                if self._job is job and self.active:
                    # The coordinator did not synchronize us (stale revision); settle locally.
                    self._finish_job(
                        ReachySpeakerState.COMPLETED if detail is None else ReachySpeakerState.ERROR,
                        detail,
                    )

        try:
            self.playback.play(clip, finished)
        except AudioPlaybackError as exc:
            finished(f"Speaker playback failed: {str(exc)[:120]}")

    def _acquire_turn(self, job: _Job) -> bool:
        """Wait briefly for a cancelled microphone turn to release the device."""
        deadline = self.clock() + self.turn_wait_seconds
        while not job.cancelled:
            if self.turn_lock.acquire(AudioTurnLock.SPEAKER):
                return True
            if self.clock() >= deadline:
                return False
            time.sleep(0.01)
        return False

    def _fail(self, job: _Job, detail: str, *, count: bool = True) -> None:
        if job.cancelled:
            return
        if count:
            with self._condition:
                self._note_failure()
                if self.degraded:
                    detail = f"{SPEAKER_UNAVAILABLE} ({detail[:80]})"
        self._report(job.revision, "error", detail)
        with self._condition:
            if self._job is job and self.active:
                self._finish_job(ReachySpeakerState.ERROR, detail)


def _pcm_peak(chunk: bytes) -> int:
    samples = array("h", chunk[: len(chunk) - (len(chunk) % 2)])
    if sys.byteorder == "big":
        samples.byteswap()
    return max((abs(sample) for sample in samples), default=0)


def _wav_peak(path: Path) -> int | None:
    """Largest absolute 16-bit sample, or None when the file cannot be read."""
    try:
        with wave.open(str(path), "rb") as audio:
            if audio.getsampwidth() != 2:
                return None
            samples = array("h", audio.readframes(audio.getnframes()))
    except (EOFError, OSError, wave.Error):
        return None
    if sys.byteorder == "big":
        samples.byteswap()
    return max((abs(sample) for sample in samples), default=0)


class ReachyMicrophoneState(StrEnum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"
    READY = "ready"
    CANCELLED = "cancelled"
    ERROR = "error"


class _SilentCapture(RuntimeError):
    """Digital silence (peak 0) from the capture device; distinct from no-speech."""


class ReachyMicrophone:
    """Server-driven push-to-talk on the named Reachy input device.

    Capture is bounded in seconds, normalized to 16 kHz mono WAV, transcribed
    locally, and deleted whether or not transcription succeeds. The transcript
    waits for explicit confirmation; nothing here can score an answer.
    """

    def __init__(
        self,
        *,
        capture: AudioCapturePort,
        stt: SpeechToTextPort,
        turn_lock: AudioTurnLock,
        speaker_active: Callable[[], bool],
        max_seconds: float = 8.0,
        clock: Callable[[], float] = time.monotonic,
        mode: str = "file",
        stream: AudioStreamPort | None = None,
        gateway: SpeechGateway | None = None,
    ) -> None:
        if not 1.0 <= max_seconds <= 12.0:
            raise ValueError("Microphone capture must be bounded between 1 and 12 seconds")
        if mode not in MICROPHONE_MODES:
            raise ValueError("Microphone mode must be file or stream")
        if mode == "stream" and (stream is None or gateway is None):
            raise ValueError("Stream mode needs a live audio stream and a speech gateway")
        self.capture = capture
        self.stt = stt
        self.turn_lock = turn_lock
        self.speaker_active = speaker_active
        self.max_seconds = max_seconds
        self.clock = clock
        self.mode = mode
        self.stream = stream
        self.gateway = gateway
        self.partial_text = ""
        self.stream_chunks = 0
        self.state = ReachyMicrophoneState.IDLE
        self.pending_transcript: Transcript | None = None
        self.last_error: str | None = None
        self.started_at: float | None = None
        self.captures = 0
        self.silent_captures = 0
        self.consecutive_silent = 0
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._cancel_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._generation = 0
        self.turn_generation = 0
        # Called on the capture thread once a turn settles (ready, error, or
        # cancelled) so a voice-turn loop can consume the proposal at once.
        self.on_turn_finished: Callable[[dict[str, Any]], None] | None = None

    @property
    def active(self) -> bool:
        return self.state in {ReachyMicrophoneState.LISTENING, ReachyMicrophoneState.PROCESSING}

    def start(self) -> None:
        with self._lock:
            if self.speaker_active():
                raise RuntimeError("Reachy microphone cannot listen while Reachy is speaking")
            if self.active:
                raise RuntimeError(f"Reachy microphone is already {self.state.value}")
            session_id: str | None = None
            if self.mode == "stream":
                assert self.gateway is not None
                # The gateway owns the microphone side of the audio turn for a streamed session.
                session_id = self.gateway.open_session().session_id
            elif not self.turn_lock.acquire(AudioTurnLock.MICROPHONE):
                raise RuntimeError("Reachy audio is busy")
            self._generation += 1
            generation = self._generation
            self._stop_event = threading.Event()
            self._cancel_event = threading.Event()
            self.pending_transcript = None
            self.last_error = None
            self.partial_text = ""
            self.state = ReachyMicrophoneState.LISTENING
            self.started_at = self.clock()
            self.captures += 1
            self.turn_generation = generation
            stop_event, cancel_event = self._stop_event, self._cancel_event
            if session_id is not None:
                target, args = self._run_stream, (generation, session_id, stop_event, cancel_event)
            else:
                target, args = self._run, (generation, stop_event, cancel_event)
            self._thread = threading.Thread(target=target, args=args, name="reachy-microphone", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """Finish early and transcribe what was captured."""
        with self._lock:
            if self.state is ReachyMicrophoneState.LISTENING:
                self._stop_event.set()

    def cancel(self) -> None:
        """Abort capture or discard an unconsumed transcript; never scores."""
        with self._lock:
            if self.active:
                self._cancel_event.set()
                self._stop_event.set()
                self.state = ReachyMicrophoneState.CANCELLED
            self.pending_transcript = None
            self.partial_text = ""
        if self.mode == "stream" and self.gateway is not None:
            self.gateway.cancel()

    def consume(self) -> Transcript | None:
        with self._lock:
            transcript, self.pending_transcript = self.pending_transcript, None
            if self.state is ReachyMicrophoneState.READY:
                self.state = ReachyMicrophoneState.IDLE
            return transcript

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            elapsed = (
                round(self.clock() - self.started_at, 3)
                if self.started_at is not None and self.active
                else None
            )
            return {
                "state": self.state.value,
                "mode": self.mode,
                "partial_text": self.partial_text if self.active else "",
                "active": self.active,
                "has_pending_transcript": self.pending_transcript is not None,
                "last_error": self.last_error,
                "max_seconds": self.max_seconds,
                "elapsed_seconds": elapsed,
                "captures": self.captures,
                "silent_captures": self.silent_captures,
                "degraded": self.consecutive_silent >= DEGRADED_AFTER_FAILURES,
                "diagnostic": (
                    MICROPHONE_SILENCE if self.consecutive_silent >= DEGRADED_AFTER_FAILURES else None
                ),
                "device": self.stream.describe() if self.mode == "stream" and self.stream else self.capture.describe(),
            }

    def close(self) -> None:
        self.cancel()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=3.0)
        self.turn_lock.release(AudioTurnLock.MICROPHONE)
        self.capture.close()
        if self.stream is not None:
            self.stream.close()

    def _run_stream(
        self, generation: int, session_id: str, stop_event: threading.Event, cancel_event: threading.Event
    ) -> None:
        """Feed live chunks to the gateway; the provider's endpointing ends the turn."""
        gateway = self.gateway
        stream = self.stream
        assert gateway is not None and stream is not None
        peak = 0
        error: str | None = None
        transcript: Transcript | None = None

        def on_chunk(chunk: bytes) -> None:
            nonlocal peak
            if cancel_event.is_set():
                raise AudioCaptureError("capture cancelled")
            if self.speaker_active():
                cancel_event.set()
                raise AudioCaptureError("capture cancelled")
            peak = max(peak, _pcm_peak(chunk))
            try:
                session = gateway.send_audio(session_id, chunk)
            except RuntimeError as exc:
                raise AudioCaptureError(f"speech session ended: {exc}") from exc
            self.stream_chunks += 1
            for event in gateway.drain_events(session_id):
                if event["type"] == "partial_transcript" and event.get("text"):
                    with self._lock:
                        self.partial_text = str(event["text"])[:160]
            if session.proposed is not None or not session.active:
                stop_event.set()  # endpointing finished the turn; stop feeding audio

        try:
            stream.stream(
                on_chunk,
                max_seconds=self.max_seconds,
                stop_event=stop_event,
                cancel_event=cancel_event,
                chunk_bytes=2048,
            )
            if cancel_event.is_set():
                raise AudioCaptureError("capture cancelled")
            with self._lock:
                if self._generation == generation and self.state is ReachyMicrophoneState.LISTENING:
                    self.state = ReachyMicrophoneState.PROCESSING
            session = gateway.end_audio(session_id)
            transcript = gateway.consume_proposal()
            with self._lock:
                if peak == 0:
                    self.silent_captures += 1
                    self.consecutive_silent += 1
                else:
                    self.consecutive_silent = 0
            if transcript is None:
                error = MICROPHONE_SILENCE if peak == 0 else (session.last_error or NO_SPEECH)
        except AudioCaptureError as exc:
            error = None if cancel_event.is_set() else f"Microphone capture failed: {str(exc)[:120]}"
        except Exception as exc:  # noqa: BLE001 - keep the device released
            error = f"Microphone turn failed: {str(exc)[:120]}"
        finally:
            # Only touch our own session: a cancelled turn may already have been
            # followed by a new one, which must not be cancelled or closed here.
            current = gateway.session
            if current is not None and current.session_id == session_id:
                if cancel_event.is_set():
                    gateway.cancel()
                else:
                    gateway.close_session(session_id)
        with self._lock:
            self.partial_text = ""
            if self._generation != generation or cancel_event.is_set():
                if self._generation == generation and self.state in {
                    ReachyMicrophoneState.LISTENING,
                    ReachyMicrophoneState.PROCESSING,
                }:
                    self.state = ReachyMicrophoneState.CANCELLED
                settled = self._generation == generation
            elif error is not None:
                self.state = ReachyMicrophoneState.ERROR
                self.last_error = error[:160]
                self.pending_transcript = None
                settled = True
            else:
                self.pending_transcript = transcript
                self.state = ReachyMicrophoneState.READY
                settled = True
        if settled:
            self._notify_finished(generation)

    def _run(self, generation: int, stop_event: threading.Event, cancel_event: threading.Event) -> None:
        transcript: Transcript | None = None
        error: str | None = None
        try:
            with tempfile.TemporaryDirectory(prefix="reachy-mic-") as directory:
                recording = Path(directory) / "capture.wav"
                self.capture.record(
                    recording,
                    max_seconds=self.max_seconds,
                    stop_event=stop_event,
                    cancel_event=cancel_event,
                )
                if cancel_event.is_set():
                    raise AudioCaptureError("capture cancelled")
                with self._lock:
                    if self._generation == generation and self.state is ReachyMicrophoneState.LISTENING:
                        self.state = ReachyMicrophoneState.PROCESSING
                peak = _wav_peak(recording)
                with self._lock:
                    if peak == 0:
                        self.silent_captures += 1
                        self.consecutive_silent += 1
                    elif peak is not None:
                        self.consecutive_silent = 0
                if peak == 0:
                    raise _SilentCapture(MICROPHONE_SILENCE)
                transcript = self.stt.transcribe(recording)
        except _SilentCapture as exc:
            error = str(exc)
        except AudioCaptureError as exc:
            error = None if cancel_event.is_set() else f"Microphone capture failed: {str(exc)[:120]}"
        except SpeechToTextError as exc:
            error = str(exc)[:160]
        except Exception as exc:  # noqa: BLE001 - keep the device released
            error = f"Microphone turn failed: {str(exc)[:120]}"
        finally:
            self.turn_lock.release(AudioTurnLock.MICROPHONE)
        with self._lock:
            if self._generation != generation or cancel_event.is_set():
                if self.state is ReachyMicrophoneState.PROCESSING:
                    self.state = ReachyMicrophoneState.CANCELLED
                settled = self._generation == generation
            elif error is not None:
                self.state = ReachyMicrophoneState.ERROR
                self.last_error = error
                self.pending_transcript = None
                settled = True
            else:
                self.pending_transcript = transcript
                self.state = ReachyMicrophoneState.READY
                settled = True
        if settled:
            self._notify_finished(generation)

    def _notify_finished(self, generation: int) -> None:
        callback = self.on_turn_finished
        if callback is None:
            return
        with self._lock:
            outcome = {
                "generation": generation,
                "state": self.state.value,
                "has_transcript": self.pending_transcript is not None,
                "error": self.last_error if self.state is ReachyMicrophoneState.ERROR else None,
                "silent": self.state is ReachyMicrophoneState.ERROR and self.last_error == MICROPHONE_SILENCE,
            }
        try:
            callback(outcome)
        except Exception:  # noqa: BLE001 - the capture thread must always release cleanly
            pass
