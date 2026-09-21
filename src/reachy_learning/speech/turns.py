"""Voice-first turn loop: Reachy listens by itself after a scored question.

After the question's presentation completes, the controller opens a streamed
microphone turn on its own (setting `auto_listen`), interprets what the child
meant with the rules-first `AnswerInterpreterPort`, and either echoes a
confident candidate ("I heard five!") before submitting it, or asks
("Did you say five?") and listens for yes/no. Every submission goes through
the ordinary `LessonEngine.submit_answer`, so the deterministic scorer stays
the only grader. In `tap` confirmation mode nothing is consumed here: the
proposal waits for the child page exactly as before.

Bounds: at most `max_turns` listens per question, one nudge when nothing
usable was heard, then the buttons are left in charge. The loop never starts
while a presentation is gated, while the microphone is silent or degraded,
while the audio board is not responding, or for an ASL card.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable

from reachy_learning.curriculum.shapes import answer_shape, question_forms
from reachy_learning.curriculum.utterances import VOICE_NUDGES, VOICE_RETRY, voice_confirm_line, voice_echo_line
from reachy_learning.lessons.state_machine import SessionState
from reachy_learning.robot.behaviors import RobotBehavior

from .interpret import AnswerInterpreterPort, Interpretation, interpret_yes_no
from .reachy import ReachyMicrophone


CONFIRMATION_MODES = ("tap", "voice")
MAX_TURNS_PER_QUESTION = 4
# Spelling arrives one letter per turn when the recognizer endpoints on every
# pause, so a spelled word may use a few more turns than a spoken number.
MAX_SPELLING_TURNS = 7
MIN_SPELLED_LETTERS = 3
MAX_SPELLED_LETTERS = 8
MAX_NUDGES = 1
QUESTION_KINDS = frozenset({"question", "review_question", "hint"})
PHASES = ("idle", "starting", "listening", "proposed", "nudged", "echoing", "asking_prompt", "asking", "retry", "done")
BUTTONS_STATUS = "Tap the microphone to try again, or type the answer."
Dispatch = Callable[[Callable[[], None]], None]


class VoiceTurnController:
    def __init__(
        self,
        *,
        engine: Any,
        microphone: ReachyMicrophone,
        interpreter: AnswerInterpreterPort,
        auto_listen: bool = False,
        confirmation: str = "tap",
        threshold: float = 0.8,
        audio_ready: Callable[[], bool] = lambda: True,
        dispatch: Dispatch | None = None,
        clock: Callable[[], float] = time.monotonic,
        max_turns: int = MAX_TURNS_PER_QUESTION,
    ) -> None:
        if confirmation not in CONFIRMATION_MODES:
            raise ValueError("Voice confirmation must be tap or voice")
        if isinstance(threshold, bool) or not 0.0 <= float(threshold) <= 1.0:
            raise ValueError("Voice confidence threshold must be between 0 and 1")
        if isinstance(max_turns, bool) or not 1 <= int(max_turns) <= 10:
            raise ValueError("max_turns must be between 1 and 10")
        self.engine = engine
        self.microphone = microphone
        self.interpreter = interpreter
        self.auto_listen = bool(auto_listen)
        self.confirmation = confirmation
        self.threshold = float(threshold)
        self.audio_ready = audio_ready
        self.dispatch: Dispatch = dispatch or (lambda callback: callback())
        self.clock = clock
        self.max_turns = int(max_turns)
        self._lock = threading.RLock()
        self.phase = "idle"
        self.question_id: str | None = None
        self.turns = 0
        self.nudges = 0
        self.status_text = ""
        self.pending: Interpretation | None = None
        self.pending_transcript: str | None = None
        self.spelling: str = ""  # letters heard so far for a CVC word, across turns
        self.spelling_transcripts: list[str] = []
        self.last_interpretation: dict[str, Any] | None = None
        self.last_error: str | None = None
        self.turns_started = 0
        self.answers_submitted = 0
        self.skips: dict[str, int] = {}
        self.history: list[dict[str, Any]] = []
        microphone.on_turn_finished = self.on_turn_finished
        engine.presentation.on_settled = self.on_presentation_settled

    # ---- presentation side --------------------------------------------------
    def on_presentation_settled(self, event: Any, reason: str) -> None:
        kind = str(getattr(event, "kind", ""))
        with self._lock:
            self._sync_question()
            if self.phase in {"listening", "asking"} and not self.microphone.active:
                self.phase = "idle"  # the turn was cancelled by this very speech
            if kind == "voice_echo" and self.phase == "echoing":
                # The echo failed or timed out? The answer still stands.
                self._submit("voice_echo")
                return
            if reason != "complete":
                return  # the child did not hear the line; leave the buttons
            if kind == "voice_confirm" and self.phase == "asking_prompt":
                self._start_listen(next_phase="asking")
            elif kind == "voice_nudge" and self.phase in {"nudged", "retry"}:
                self._start_listen(next_phase="listening")
            elif kind in QUESTION_KINDS and self.auto_listen and self.phase in {"idle", "proposed", "done"}:
                if self.phase == "done":
                    return
                self._start_listen(next_phase="listening")

    # ---- microphone side ----------------------------------------------------
    def on_turn_finished(self, outcome: dict[str, Any]) -> None:
        with self._lock:
            state = str(outcome.get("state"))
            if self.phase not in {"listening", "asking"}:
                if self.confirmation != "voice" or not self._question_active():
                    return
                self.phase = "listening"  # a manual "Talk to Reachy" turn in voice mode
            if state == "cancelled":
                self.phase = "idle"
                self.status_text = ""
                # Speech cancelled the turn; if that speech has already finished
                # (a short repeat), listen again now rather than never.
                if self.auto_listen and self._question_active() and not self.engine.presentation.input_gated:
                    self._start_listen(next_phase="listening")
                return
            if not outcome.get("has_transcript"):
                silent = bool(outcome.get("silent"))
                self.dispatch(lambda: self._handle_nothing(silent=silent))
                return
            if self.confirmation == "tap":
                self.phase = "proposed"
                self.status_text = ""
                return
            transcript = self.microphone.consume()
            if transcript is None:
                return
            text = transcript.text[:100]
            if self.phase == "asking":
                verdict = interpret_yes_no(text)
                interpretation = self._interpret(text)
                self.dispatch(lambda: self._handle_confirmation(text, verdict, interpretation))
                return
            interpretation = self._interpret(text)
            self.dispatch(lambda: self._handle_interpretation(text, interpretation))

    def resume(self) -> bool:
        """Listen again after the audio board recovered; the turn budget starts over."""
        with self._lock:
            self._sync_question()
            if not self._question_active():
                return False
            self.turns = 0
            self.nudges = 0
            self.pending = None
            self.pending_transcript = None
            self.spelling = ""
            self.spelling_transcripts = []
            self.phase = "idle"
            self.status_text = ""
            if self.auto_listen and not self.engine.presentation.input_gated and not self.microphone.active:
                self._start_listen(next_phase="listening")
            return True

    # ---- diagnostics ----------------------------------------------------------
    def public_state(self) -> dict[str, Any]:
        """Child-facing state: phase and the line Reachy is saying; never a vendor."""
        with self._lock:
            return {
                "auto_listen": self.auto_listen,
                "confirmation": self.confirmation,
                "phase": self.phase,
                "text": self.status_text,
                "turns": self.turns,
                "candidate": self.pending.candidate if self.pending is not None else None,
            }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                **self.public_state(),
                "threshold": self.threshold,
                "max_turns": self.max_turns,
                "question_id": self.question_id,
                "turns_started": self.turns_started,
                "answers_submitted": self.answers_submitted,
                "skips": dict(self.skips),
                "last_interpretation": self.last_interpretation,
                "last_error": self.last_error,
                "interpreter": self.interpreter.describe(),
                "history": list(self.history[-16:]),
            }

    # ---- internals ------------------------------------------------------------
    def _question(self) -> Any:
        session = getattr(self.engine, "session", None)
        return getattr(session, "question", None) if session is not None else None

    def _question_active(self) -> bool:
        return (
            self.engine.machine.state is SessionState.WAITING_FOR_ANSWER
            and self._question() is not None
            and self.engine.session.asl_card is None
        )

    def _sync_question(self) -> None:
        question = self._question()
        question_id = getattr(question, "question_id", None) if question is not None else None
        if question_id != self.question_id:
            self.question_id = question_id
            self.turns = 0
            self.nudges = 0
            self.phase = "idle"
            self.pending = None
            self.pending_transcript = None
            self.spelling = ""
            self.spelling_transcripts = []
            self.status_text = ""

    def _turn_limit(self) -> int:
        return MAX_SPELLING_TURNS if self._shape() == "cvc_word" else self.max_turns

    def _skip(self, reason: str) -> None:
        self.skips[reason] = self.skips.get(reason, 0) + 1

    def _start_listen(self, *, next_phase: str) -> None:
        """Caller holds the lock. Opens the streamed turn on a worker thread.

        Opening a session may connect to a remote recognizer, so it must not run
        on the lesson/event-loop thread that acknowledged the presentation.
        """
        if self.microphone.mode != "stream":
            self._skip("file_mode")
            return
        self.phase = "starting"
        self.status_text = ""
        worker = threading.Thread(target=self._start_listen_now, args=(next_phase,), name="voice-turn-start", daemon=True)
        worker.start()

    def _start_listen_now(self, next_phase: str) -> None:
        with self._lock:
            if self.phase != "starting":
                return
            self.phase = "idle"
            self._open_turn(next_phase)

    def _open_turn(self, next_phase: str) -> None:
        """Caller holds the lock. Starts a turn when every guard allows it."""
        if self.microphone.mode != "stream":
            self._skip("file_mode")
            return
        if not self._question_active():
            self._skip("no_scored_question")
            return
        if self.engine.presentation.input_gated:
            self._skip("gated")
            return
        if self.microphone.snapshot().get("degraded"):
            self._skip("microphone_degraded")
            self.phase = "done"
            self.status_text = BUTTONS_STATUS
            return
        try:
            ready = bool(self.audio_ready())
        except Exception:  # noqa: BLE001
            ready = False
        if not ready:
            self._skip("audio_board")
            self.phase = "done"
            self.status_text = BUTTONS_STATUS
            return
        if self.turns >= self._turn_limit():
            self._skip("turn_limit")
            self.phase = "done"
            self.status_text = BUTTONS_STATUS
            return
        try:
            self.microphone.start()
        except RuntimeError as exc:
            self._skip("busy")
            self.last_error = str(exc)[:160]
            return
        self.turns += 1
        self.turns_started += 1
        self.phase = next_phase
        self.status_text = ""

    def _interpret(self, text: str) -> Interpretation:
        question = self._question()
        shape = answer_shape(question) if question is not None else None
        if shape is None:
            return Interpretation("unclear")
        try:
            result = self.interpreter.interpret(text, shape, question_forms(question))
        except Exception as exc:  # noqa: BLE001 - interpretation must never break the turn
            self.last_error = str(exc)[:160]
            result = Interpretation("unclear")
        self.last_interpretation = result.public_dict()
        self.history.append({"phase": self.phase, **result.public_dict()})
        del self.history[:-32]
        return result

    def _shape(self) -> str | None:
        question = self._question()
        return answer_shape(question) if question is not None else None

    def _speak(self, kind: str, text: str, behavior: RobotBehavior) -> bool:
        try:
            self.engine.speak_voice_prompt(kind, text, behavior=behavior)
        except (RuntimeError, ValueError) as exc:
            self.last_error = str(exc)[:160]
            self.phase = "idle"
            return False
        self.status_text = text
        return True

    def _handle_nothing(self, *, silent: bool) -> None:
        with self._lock:
            self._sync_question()
            if not self._question_active():
                self.phase = "idle"
                return
            if self.nudges < MAX_NUDGES and not silent:
                self.nudges += 1
                shape = self._shape()
                line = VOICE_NUDGES.get(shape or "", VOICE_NUDGES["number_0_10"])
                self.phase = "nudged"
                self._speak("voice_nudge", line, RobotBehavior.NOTICE)
                return
            if self.nudges < MAX_NUDGES and silent:
                # Digital silence is a device fault, not a quiet child: one nudge, then the buttons.
                self.nudges += 1
                self.phase = "nudged"
                shape = self._shape()
                self._speak("voice_nudge", VOICE_NUDGES.get(shape or "", VOICE_NUDGES["number_0_10"]), RobotBehavior.NOTICE)
                return
            self.phase = "done"
            self.pending = None
            self.status_text = BUTTONS_STATUS

    def _handle_interpretation(self, text: str, interpretation: Interpretation) -> None:
        with self._lock:
            self._sync_question()
            if not self._question_active():
                self.phase = "idle"
                return
            shape = self._shape()
            if interpretation.intent == "repeat":
                self.phase = "idle"
                self.status_text = ""
                try:
                    self.engine.repeat()
                except RuntimeError as exc:
                    self.last_error = str(exc)[:160]
                return
            if interpretation.intent == "help":
                self.phase = "idle"
                self.status_text = ""
                try:
                    self.engine.hint()
                except RuntimeError as exc:
                    self.last_error = str(exc)[:160]
                return
            if interpretation.intent == "answer" and shape == "cvc_word":
                interpretation, text = self._accumulate_spelling(interpretation, text)
                if interpretation is None:
                    # More letters are still coming: keep listening without a prompt.
                    self.phase = "idle"
                    self._start_listen(next_phase="listening")
                    return
            if interpretation.intent == "answer" and shape is not None:
                self._propose(interpretation, text, shape)
                return
        self._handle_nothing(silent=False)

    def _propose(self, interpretation: Interpretation, text: str, shape: str) -> None:
        """Caller holds the lock. Echo a confident candidate, otherwise ask about it."""
        self.pending = interpretation
        self.pending_transcript = text
        if interpretation.confidence >= self.threshold:
            self.phase = "echoing"
            self._speak("voice_echo", voice_echo_line(interpretation.candidate, shape), RobotBehavior.LISTEN)
        else:
            self.phase = "asking_prompt"
            self._speak("voice_confirm", voice_confirm_line(interpretation.candidate, shape), RobotBehavior.LISTEN)

    def _accumulate_spelling(self, interpretation: Interpretation, text: str) -> tuple[Interpretation | None, str]:
        """Caller holds the lock. Join letters heard one turn at a time into one spelled word.

        The recognizer often ends a turn at the child's first pause, so "C"
        arrives alone, then "A", then "T". Letters accumulate until the word
        is at least MIN_SPELLED_LETTERS long or the child says a whole word;
        a partial word is never echoed or submitted on its own.
        """
        candidate = interpretation.candidate
        if len(candidate) >= MIN_SPELLED_LETTERS and not self.spelling:
            return interpretation, text
        self.spelling = (self.spelling + candidate)[:MAX_SPELLED_LETTERS]
        self.spelling_transcripts.append(text)
        if len(self.spelling) < MIN_SPELLED_LETTERS and self.turns < self._turn_limit():
            self.status_text = ""
            return None, text
        joined = Interpretation("answer", self.spelling, min(interpretation.confidence, 0.85), interpretation.source)
        transcript = " ".join(self.spelling_transcripts)[:100]
        self.spelling = ""
        self.spelling_transcripts = []
        return joined, transcript

    def _handle_confirmation(self, text: str, verdict: str, interpretation: Interpretation) -> None:
        with self._lock:
            self._sync_question()
            if not self._question_active() or self.pending is None:
                self.phase = "idle"
                return
            same_candidate = interpretation.intent == "answer" and interpretation.candidate == self.pending.candidate
            if verdict == "yes" or (verdict == "unclear" and same_candidate):
                self._submit("voice_yes", transcript=f"{self.pending_transcript} / {text}"[:100])
                return
            if verdict == "no":
                self.pending = None
                self.phase = "retry"
                self._speak("voice_nudge", VOICE_RETRY, RobotBehavior.NOTICE)
                return
            shape = self._shape()
            if interpretation.intent == "answer" and not same_candidate and shape is not None:
                # The child answered again with something else: echo it or ask about it.
                self._propose(interpretation, text, shape)
                return
        self._handle_nothing(silent=False)

    def _submit(self, confirmation: str, *, transcript: str | None = None) -> None:
        """Caller holds the lock. The candidate goes through the ordinary answer path only."""
        pending, self.pending = self.pending, None
        text = transcript if transcript is not None else self.pending_transcript
        self.pending_transcript = None
        self.phase = "idle"
        self.status_text = ""
        if pending is None:
            return
        try:
            self.engine.submit_answer(
                pending.candidate,
                transcript=(text or "")[:100] or None,
                candidate=pending.candidate,
                confidence=pending.confidence,
                interpreter_source=pending.source,
                confirmation=confirmation,
            )
            self.answers_submitted += 1
        except (RuntimeError, ValueError) as exc:
            self.last_error = str(exc)[:160]


__all__ = ["VoiceTurnController", "CONFIRMATION_MODES", "MAX_TURNS_PER_QUESTION", "MAX_NUDGES", "BUTTONS_STATUS"]
