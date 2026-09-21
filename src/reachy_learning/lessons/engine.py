from __future__ import annotations

from dataclasses import asdict
from typing import Any, Mapping

from reachy_learning.asl.manual import ManualConfirmationRecognizer
from reachy_learning.asl.recognizer import ASLRecognizer
from reachy_learning.curriculum.asl import ASL_FINGERSPELLING_CARDS, ASLReferenceCard
from reachy_learning.curriculum.geography import GeographyQuestionGenerator
from reachy_learning.curriculum.math import MathQuestionGenerator
from reachy_learning.curriculum.phonics import PhonicsQuestionGenerator
from reachy_learning.curriculum.questions import QuestionGenerator
from reachy_learning.progress import ProgressDatabase
from reachy_learning.presentation import PresentationCoordinator
from reachy_learning.robot.base import RobotPort
from reachy_learning.robot.behaviors import RobotBehavior
from reachy_learning.seeds import MAX_SEED, derive_session_seed
from reachy_learning.speech.output import SpeechOutputPort
from reachy_learning.speech.voice import VoiceProfile

from .mixed import (
    CORE_SEGMENTS,
    REVIEW_SEGMENT,
    SCORED_DOMAINS,
    MixedLessonPlan,
    MixedSessionCoordinator,
)
from .session import LessonSession
from .state_machine import LessonStateMachine, SessionState


# How a scored answer reached the deterministic scorer. "typed" is the child
# page's answer box, "tap" a confirmed speech proposal, and the voice values
# are the voice-first loop's echo ("I heard five!") or yes/no confirmation.
ANSWER_CONFIRMATIONS = ("typed", "tap", "voice_echo", "voice_yes")
INTERPRETER_SOURCES = ("rules", "model")
VOICE_PROMPT_KINDS = ("voice_nudge", "voice_echo", "voice_confirm")
MAX_ATTEMPT_TEXT = 100


class LessonEngine:
    supported_lesson_types = ("math", "phonics", "geography", "asl", "mixed")

    def __init__(
        self,
        *,
        database: ProgressDatabase,
        robot: RobotPort,
        speech_output: SpeechOutputPort,
        asl_recognizer: ASLRecognizer | None = None,
        random_seed: int | None = None,
        voice_profile: VoiceProfile | None = None,
        presentation_watchdog_seconds: float = 20.0,
        speech_owner: str = "browser",
    ) -> None:
        self.database = database
        self.robot = robot
        self.speech_output = speech_output
        self.asl_recognizer = asl_recognizer or ManualConfirmationRecognizer()
        # None asks for a fresh per-session seed; an explicit value pins every
        # session of this engine, which is what the developer API and the tests want.
        if random_seed is not None and not 0 <= int(random_seed) <= MAX_SEED:
            raise ValueError(f"random_seed must be between 0 and {MAX_SEED}")
        self.random_seed = random_seed
        self.session_seed: int | None = None
        self.presentation = PresentationCoordinator(
            robot=robot,
            speech_output=speech_output,
            voice_profile=voice_profile or VoiceProfile(),
            watchdog_seconds=presentation_watchdog_seconds,
            owner_kind=speech_owner,
        )
        self.question_generators: dict[str, QuestionGenerator] = {}
        self.geography_naming = False
        self._reset_question_generators(random_seed if random_seed is not None else 7)
        self.machine = LessonStateMachine()
        self.session: LessonSession | None = None

    def start(
        self,
        learner_slug: str = "demo-child",
        lesson_type: str = "math",
        mixed_plan: MixedLessonPlan | Mapping[str, Any] | None = None,
        *,
        seed: int | None = None,
    ) -> dict[str, Any]:
        if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= MAX_SEED):
            raise ValueError(f"seed must be an integer between 0 and {MAX_SEED}")
        if lesson_type not in self.supported_lesson_types:
            raise ValueError(f"Unknown lesson type: {lesson_type}")
        if lesson_type != "mixed" and mixed_plan is not None:
            raise ValueError("A mixed plan can only be used with lesson_type='mixed'")
        if self.session and self.machine.state not in {
            SessionState.IDLE,
            SessionState.SESSION_SUMMARY,
        }:
            self.stop()

        plan: MixedLessonPlan | None = None
        if lesson_type == "mixed":
            plan = (
                mixed_plan
                if isinstance(mixed_plan, MixedLessonPlan)
                else MixedLessonPlan.from_mapping(mixed_plan)
            )

        self.machine.transition(SessionState.STARTING_SESSION)
        learner_id = self.database.ensure_learner(learner_slug)
        # The parent's curriculum settings decide whether the spoken
        # capital-naming skill joins the geography bank for this learner.
        self.geography_naming = bool(
            self.database.get_curriculum(learner_id, allow_archived=True).geography_naming
        )
        session_id = self.database.start_session(learner_id, lesson_type)
        # Precedence: an explicit call argument, then the plan's pinned seed,
        # then the engine-wide seed, and only then a fresh per-session seed.
        session_seed = seed
        if session_seed is None and plan is not None:
            session_seed = plan.seed
        if session_seed is None:
            session_seed = self.random_seed
        if session_seed is None:
            session_seed = derive_session_seed(
                self.database.get_seed_salt(learner_id), session_id
            )
        self.session_seed = session_seed
        self.database.record_session_seed(session_id, session_seed)
        self.session = LessonSession(
            session_id=session_id,
            learner_id=learner_id,
            learner_slug=learner_slug,
            lesson_type=lesson_type,
            seed=session_seed,
            mixed=MixedSessionCoordinator(plan) if plan else None,
        )
        self._reset_question_generators(session_seed)
        self.session.log("session_started", lesson_type=lesson_type)
        if self.session.mixed is not None:
            self.database.start_mixed_session(
                session_id,
                plan=plan.public_dict(),
                progress=self.session.mixed.persisted_progress(),
            )
            self._enter_segment_transition("math", starting=True)
        else:
            self._ask_next_item()
        self._persist_mixed_progress()
        return self.snapshot()

    def continue_lesson(self) -> dict[str, Any]:
        """Continue a mixed transition/break; duplicate requests are harmless."""
        session = self._require_session()
        coordinator = session.mixed
        if coordinator is None:
            raise RuntimeError("Ready to continue is only used in mixed lessons")

        if self.machine.state is SessionState.SEGMENT_TRANSITION:
            target = coordinator.pending_segment
            if target not in CORE_SEGMENTS:
                raise RuntimeError("No mixed segment is ready to continue")
            self._begin_mixed_segment(target)
        elif self.machine.state is SessionState.BREAK:
            finished_segment = coordinator.current_segment
            if finished_segment and finished_segment not in coordinator.breaks_completed:
                coordinator.breaks_completed.append(finished_segment)
            target = coordinator.pending_segment
            if target == REVIEW_SEGMENT:
                self._enter_review_introduction()
            elif target in CORE_SEGMENTS:
                self._begin_mixed_segment(target)
            else:
                raise RuntimeError("No mixed segment is ready after this break")
        elif self.machine.state is SessionState.REVIEW_INTRODUCTION:
            coordinator.current_segment = REVIEW_SEGMENT
            coordinator.pending_segment = None
            if coordinator.active_review_record() is None:
                self._finish_session(completed_normally=True)
            else:
                self._show_review_item()
        else:
            session.log(
                "continue_ignored",
                state=self.machine.state,
                reason="no transition or break is awaiting continuation",
            )
        self._persist_mixed_progress()
        return self.snapshot()

    def submit_answer(
        self,
        answer: str,
        *,
        transcript: str | None = None,
        candidate: str | None = None,
        confidence: float | None = None,
        interpreter_source: str | None = None,
        confirmation: str = "typed",
    ) -> dict[str, Any]:
        session = self._require_active_session()
        if not answer.strip():
            raise ValueError("Answer cannot be empty")
        if confirmation not in ANSWER_CONFIRMATIONS:
            raise ValueError("Unknown answer confirmation")
        if interpreter_source is not None and interpreter_source not in INTERPRETER_SOURCES:
            raise ValueError("Unknown interpreter source")
        for name, value in (("transcript", transcript), ("candidate", candidate)):
            if value is not None and (not isinstance(value, str) or len(value) > MAX_ATTEMPT_TEXT):
                raise ValueError(f"Attempt {name} must be a string of at most {MAX_ATTEMPT_TEXT} characters")
        if confidence is not None and (isinstance(confidence, bool) or not 0.0 <= float(confidence) <= 1.0):
            raise ValueError("Attempt confidence must be between 0 and 1")
        domain = self._active_domain(session)
        if domain not in SCORED_DOMAINS or session.question is None:
            raise RuntimeError("The active activity is not a scored question")
        answered_question = session.question

        self.machine.transition(SessionState.EVALUATING)
        self._perform(RobotBehavior.THINKING)
        correct = answered_question.is_correct(answer)
        attempt = self.database.record_attempt(
            learner_id=session.learner_id,
            learner_slug=session.learner_slug,
            session_id=session.session_id,
            domain=answered_question.domain,
            skill=answered_question.skill,
            question_id=answered_question.question_id,
            prompt=answered_question.prompt,
            expected_answer=answered_question.expected_answer,
            submitted_answer=answer,
            correct=correct,
            transcript=transcript,
            candidate=candidate,
            confidence=confidence,
            interpreter_source=interpreter_source,
            confirmation=confirmation,
        )
        session.attempts += 1
        session.correct_attempts += int(correct)
        session.submitted_answer = answer
        session.latest_result = correct
        session.feedback = (
            "You got it! Great thinking!"
            if correct
            else f"Good try! The answer is {answered_question.expected_answer}."
        )
        session.last_attempt = {
            "question": answered_question.public_dict(include_answer=True),
            "submitted_answer": answer,
            "correct": correct,
            "feedback": session.feedback,
            "mastery": asdict(attempt.progress),
            "confirmation": confirmation,
            "transcript": transcript,
            "candidate": candidate,
            "confidence": confidence,
            "interpreter_source": interpreter_source,
        }
        session.log(
            "answer_evaluated",
            question_id=answered_question.question_id,
            domain=domain,
            submitted_answer=answer,
            expected_answer=answered_question.expected_answer,
            correct=correct,
            segment=self._current_segment(session),
            confirmation=confirmation,
            interpreter_source=interpreter_source,
        )

        coordinator = session.mixed
        if coordinator is not None:
            record = coordinator.find_record(domain, answered_question.question_id)
            record.incorrect = record.incorrect or not correct
            coordinator.record_scored(domain, correct)
            if coordinator.current_segment == REVIEW_SEGMENT:
                coordinator.review_scored_completed += 1

        self.machine.transition(SessionState.FEEDBACK)
        self.machine.transition(SessionState.NEXT_QUESTION)
        self._advance_after_item(
            speech_prefix=session.feedback,
            presentation_behavior=(
                RobotBehavior.SUCCESS if correct else RobotBehavior.ENCOURAGE
            ),
        )
        self._persist_mixed_progress()
        return self.snapshot()

    def hint(self) -> dict[str, Any]:
        session = self._require_active_session()
        if self._active_domain(session) not in SCORED_DOMAINS:
            raise RuntimeError("The active activity is not a scored question")
        assert session.question is not None
        self.machine.transition(SessionState.HINTING)
        if not session.question.hints:
            raise RuntimeError("This question has no hints")
        hint_index = min(session.hint_position, len(session.question.hints) - 1)
        session.feedback = session.question.hints[hint_index]
        session.hint_position = min(hint_index + 1, len(session.question.hints))
        if session.mixed is not None:
            session.mixed.find_record(
                self._active_domain(session), session.question.question_id
            ).hinted = True
        self._emit_lesson_event(
            "hint", session.feedback, RobotBehavior.ENCOURAGE
        )
        session.log(
            "hint_requested",
            question_id=session.question.question_id,
            hint_number=hint_index + 1,
        )
        self.machine.transition(SessionState.WAITING_FOR_ANSWER)
        self._persist_mixed_progress()
        return self.snapshot()

    def speak_voice_prompt(
        self, kind: str, text: str, *, behavior: RobotBehavior = RobotBehavior.LISTEN
    ) -> dict[str, Any]:
        """Speak a voice-turn line (nudge, echo, or confirmation question) for the active question.

        The question stays the repeatable learner-facing event, so **Hear it
        again** still repeats the question rather than the prompt.
        """
        session = self._require_active_session()
        if kind not in VOICE_PROMPT_KINDS:
            raise ValueError("Unknown voice prompt kind")
        if self._active_domain(session) not in SCORED_DOMAINS or session.question is None:
            raise RuntimeError("Voice prompts only accompany a scored question")
        session.feedback = text
        self._emit_lesson_event(kind, text, behavior, remember=False)
        session.log("voice_prompt", kind=kind, question_id=session.question.question_id)
        return self.snapshot()

    def repeat(self) -> dict[str, Any]:
        session = self._require_session()
        if self.machine.state is SessionState.IDLE or session.lesson_event is None:
            raise RuntimeError("No learner-facing event is available to repeat")
        current = session.lesson_event
        text = str(current["spoken_text"])
        session.feedback = text
        self._emit_lesson_event(
            str(current["kind"]),
            text,
            RobotBehavior(str(current["robot_behavior"])),
        )
        session.log(
            "presentation_repeated",
            previous_revision=current["revision"],
            revision=session.lesson_event["revision"],
        )
        return self.snapshot()

    def acknowledge_presentation(
        self,
        *,
        revision: int,
        action: str,
        client_id: str,
        detail: str | None = None,
        resolved_voice: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        acknowledgement = self.presentation.acknowledge(
            revision=revision,
            action=action,
            client_id=client_id,
            detail=detail,
            resolved_voice=resolved_voice,
        )
        if self.session is not None:
            self.session.log(
                "presentation_acknowledged",
                revision=revision,
                action=action,
                accepted=acknowledgement.accepted,
                duplicate=acknowledgement.duplicate,
                stale=acknowledgement.stale,
            )
        return acknowledgement.public_dict()

    def control_presentation(self, action: str) -> dict[str, Any]:
        acknowledgement = self.presentation.command(action)
        if self.session is not None:
            self.session.log(
                "presentation_controlled",
                revision=(
                    self.presentation.active.revision
                    if self.presentation.active is not None
                    else None
                ),
                action=action,
                accepted=acknowledgement.accepted,
            )
        return acknowledgement.public_dict()

    def require_presentation_finished(self) -> None:
        if self.presentation.input_gated:
            lifecycle = self.presentation.active.lifecycle
            raise RuntimeError(
                f"Learner input is gated while presentation is {lifecycle}"
            )

    def skip(self) -> dict[str, Any]:
        session = self._require_waiting_session()
        domain = self._active_domain(session)
        coordinator = session.mixed
        if domain == "asl":
            assert session.asl_card is not None
            session.log("asl_card_skipped", activity_id=session.asl_card.activity_id)
            if coordinator is None:
                session.asl_position += 1
            else:
                record = coordinator.find_record(domain, session.asl_card.activity_id)
                record.skipped = True
                coordinator.asl_skip_count += 1
                if coordinator.current_segment == REVIEW_SEGMENT:
                    coordinator.review_asl_skipped += 1
        else:
            assert session.question is not None
            session.log("question_skipped", question_id=session.question.question_id)
            if coordinator is not None:
                record = coordinator.find_record(domain, session.question.question_id)
                record.skipped = True
                if coordinator.current_segment == REVIEW_SEGMENT:
                    coordinator.review_scored_skipped += 1
        self.machine.transition(SessionState.NEXT_QUESTION)
        self._advance_after_item()
        self._persist_mixed_progress()
        return self.snapshot()

    def confirm_asl_practice(self, activity_id: str) -> dict[str, Any]:
        session = self._require_awaiting_asl_confirmation()
        assert session.asl_card is not None
        card = session.asl_card
        if activity_id != card.activity_id:
            raise RuntimeError("That ASL card is no longer awaiting confirmation")

        if isinstance(self.asl_recognizer, ManualConfirmationRecognizer):
            self.asl_recognizer.confirm()
        if not self.asl_recognizer.confirmed(card.letter):
            raise RuntimeError("No manual ASL confirmation is ready")

        completion, created = self.database.record_practice_completion(
            learner_id=session.learner_id,
            learner_slug=session.learner_slug,
            session_id=session.session_id,
            activity_id=card.activity_id,
            letter=card.letter,
            confirmation_method="manual",
        )
        if not created:
            raise RuntimeError("This ASL card was already recorded in this session")

        session.practice_count += 1
        session.last_practice = asdict(completion)
        session.feedback = f"Nice practicing the letter {card.letter}!"
        session.log(
            "asl_practice_self_reported",
            activity_id=card.activity_id,
            letter=card.letter,
            confirmation_method="manual",
            outcome="self_reported",
            segment=self._current_segment(session),
        )
        if session.mixed is None:
            session.asl_position += 1
        else:
            session.mixed.asl_practice_count += 1
            if session.mixed.current_segment == REVIEW_SEGMENT:
                session.mixed.review_self_reported_completed += 1
        self.machine.transition(SessionState.NEXT_QUESTION)
        self._advance_after_item(
            speech_prefix=session.feedback,
            presentation_behavior=RobotBehavior.CELEBRATE,
        )
        self._persist_mixed_progress()
        return self.snapshot()

    def stop(self) -> dict[str, Any]:
        if self.session is None or self.machine.state is SessionState.IDLE:
            return self.snapshot()
        if self.machine.state is not SessionState.SESSION_SUMMARY:
            self._finish_session(completed_normally=False)
        return self.snapshot()

    @property
    def has_live_session(self) -> bool:
        return self.session is not None and self.machine.state not in {
            SessionState.IDLE,
            SessionState.SESSION_SUMMARY,
        }

    def snapshot(self, *, developer: bool = True) -> dict[str, Any]:
        presentation = self.presentation.snapshot()
        active_presentation = presentation["active"]
        speech = (
            {
                "text": active_presentation["spoken_text"],
                "revision": active_presentation["revision"],
            }
            if active_presentation
            else self.speech_output.snapshot()
        )
        session = self.session
        if session is None:
            active_profile = self.database.get_active_profile()
            return {
                "state": self.machine.state,
                "lesson_type": None,
                "active_domain": None,
                "question": None,
                "asl_card": None,
                "feedback": "Ready to learn?",
                "robot_behavior": self.robot.current_behavior,
                "progress": [],
                "event_log": [],
                "last_attempt": None,
                "last_practice": None,
                "practice_completions": [],
                "speech": speech,
                "voice_profile": self.presentation.voice_profile.public_dict(),
                "presentation": presentation,
                "lesson_event": active_presentation,
                "mixed_plan": None,
                "current_segment": None,
                "segment_progress": None,
                "review_queue": [],
                "mixed_summary": None,
                "learner_profile": {
                    "nickname": active_profile.nickname,
                    "active": True,
                },
                "mixed_session_summaries": self.database.get_mixed_session_summaries(
                    active_profile.slug
                ),
            }
        session_profile = self.database.get_profile(session.learner_id)
        question = (
            session.question.public_dict(include_answer=developer)
            if session.question
            else None
        )
        progress = [
            asdict(item) for item in self.database.get_progress(session.learner_slug)
        ]
        practice_completions = [
            asdict(item)
            for item in self.database.get_practice_completions(session.learner_slug)
        ]
        coordinator = session.mixed
        return {
            "state": self.machine.state,
            "session_id": session.session_id,
            # The seed predicts every question this session will ask, so it
            # stays out of child-facing responses and the ESP32 frame.
            "session_seed": session.seed if developer else None,
            "learner": session.learner_slug,
            "learner_profile": {
                "nickname": session_profile.nickname,
                "active": session_profile.active,
            },
            "lesson_type": session.lesson_type,
            "active_domain": self._active_domain(session),
            "question": question,
            "asl_card": session.asl_card.public_dict() if session.asl_card else None,
            "submitted_answer": session.submitted_answer if developer else None,
            "latest_result": session.latest_result,
            "feedback": session.feedback,
            "robot_behavior": self.robot.current_behavior,
            "attempts": session.attempts,
            "correct_attempts": session.correct_attempts,
            "progress": progress,
            "event_log": session.event_log if developer else [],
            "last_attempt": (
                session.last_attempt
                if developer
                else self._public_attempt(session.last_attempt)
            ),
            "last_practice": session.last_practice,
            "practice_count": session.practice_count,
            "practice_completions": practice_completions,
            "speech": speech,
            "voice_profile": self.presentation.voice_profile.public_dict(),
            "presentation": presentation,
            "lesson_event": active_presentation or session.lesson_event,
            "hint_position": session.hint_position,
            "mixed_plan": (
                coordinator.plan.public_dict() if developer and coordinator else None
            ),
            "current_segment": coordinator.current_segment if coordinator else None,
            "segment_progress": coordinator.public_progress() if coordinator else None,
            "review_queue": (
                [record.public_dict() for record in coordinator.review_queue]
                if developer and coordinator
                else []
            ),
            "mixed_summary": session.mixed_summary,
            "mixed_session_summaries": self.database.get_mixed_session_summaries(
                session.learner_slug
            ),
        }

    def _reset_question_generators(self, seed: int) -> None:
        self.question_generators = {
            "math": MathQuestionGenerator(seed=seed),
            "phonics": PhonicsQuestionGenerator(seed=seed),
            "geography": GeographyQuestionGenerator(seed=seed, naming=self.geography_naming),
        }

    def _active_domain(self, session: LessonSession) -> str | None:
        if session.mixed is None:
            return session.lesson_type
        if session.mixed.current_segment == REVIEW_SEGMENT:
            record = session.mixed.active_review_record()
            return record.domain if record else None
        return session.mixed.current_segment

    @staticmethod
    def _current_segment(session: LessonSession) -> str:
        return session.mixed.current_segment if session.mixed else session.lesson_type

    def _ask_next_item(
        self,
        speech_prefix: str | None = None,
        presentation_behavior: RobotBehavior | None = None,
    ) -> None:
        session = self._require_session()
        if self._active_domain(session) == "asl":
            self._show_next_asl_card(
                speech_prefix=speech_prefix,
                presentation_behavior=presentation_behavior,
            )
        else:
            self._ask_next_question(
                speech_prefix=speech_prefix,
                presentation_behavior=presentation_behavior,
            )

    def _ask_next_question(
        self,
        speech_prefix: str | None = None,
        presentation_behavior: RobotBehavior | None = None,
    ) -> None:
        session = self._require_session()
        domain = self._active_domain(session)
        if domain not in SCORED_DOMAINS:
            raise RuntimeError("No scored mixed segment is active")
        self.machine.transition(SessionState.ASKING)
        if session.mixed and session.mixed.current_segment == REVIEW_SEGMENT:
            record = session.mixed.active_review_record()
            if record is None or isinstance(record.item, ASLReferenceCard):
                raise RuntimeError("No scored review question is active")
            session.question = record.item
            event_kind = "review_question"
        else:
            session.question = self.question_generators[domain].next_question()
            event_kind = "question"
            if session.mixed:
                session.mixed.record_shown(domain, session.question)
        session.asl_card = None
        session.hint_position = 0
        session.feedback = None
        session.log(
            "question_asked",
            question_id=session.question.question_id,
            skill=session.question.skill,
            domain=domain,
            segment=self._current_segment(session),
        )
        spoken_prompt = session.question.prompt
        if session.mixed and session.mixed.current_segment == REVIEW_SEGMENT:
            spoken_prompt = f"Review time. {spoken_prompt}"
        if speech_prefix:
            spoken_prompt = f"{speech_prefix} Next question. {spoken_prompt}"
        self._emit_lesson_event(
            event_kind,
            spoken_prompt,
            presentation_behavior or RobotBehavior.LISTEN,
        )
        self.machine.transition(SessionState.WAITING_FOR_ANSWER)

    def _show_next_asl_card(
        self,
        speech_prefix: str | None = None,
        presentation_behavior: RobotBehavior | None = None,
    ) -> None:
        session = self._require_session()
        coordinator = session.mixed
        if coordinator and coordinator.current_segment == REVIEW_SEGMENT:
            record = coordinator.active_review_record()
            if record is None or not isinstance(record.item, ASLReferenceCard):
                raise RuntimeError("No ASL review card is active")
            card = record.item
            event_kind = "review_asl_reference_card"
        elif coordinator:
            position = coordinator.completed["asl"]
            card = ASL_FINGERSPELLING_CARDS[position]
            coordinator.record_shown("asl", card)
            event_kind = "asl_reference_card"
        else:
            if session.asl_position >= len(ASL_FINGERSPELLING_CARDS):
                self._finish_session(completed_normally=True)
                return
            card = ASL_FINGERSPELLING_CARDS[session.asl_position]
            event_kind = "asl_reference_card"

        self.machine.transition(SessionState.ASKING)
        session.question = None
        session.asl_card = card
        session.feedback = None
        session.log(
            "asl_card_shown",
            activity_id=card.activity_id,
            letter=card.letter,
            position=(
                coordinator.completed["asl"] if coordinator else session.asl_position
            ),
            segment=self._current_segment(session),
        )
        spoken_instruction = card.instruction
        if coordinator and coordinator.current_segment == REVIEW_SEGMENT:
            spoken_instruction = f"Let's practice this hand letter again. {spoken_instruction}"
        if speech_prefix:
            spoken_instruction = f"{speech_prefix} Next letter. {spoken_instruction}"
        self._emit_lesson_event(
            event_kind,
            spoken_instruction,
            presentation_behavior or RobotBehavior.LISTEN,
        )
        self.machine.transition(SessionState.WAITING_FOR_CONFIRMATION)

    def _advance_after_item(
        self,
        speech_prefix: str | None = None,
        presentation_behavior: RobotBehavior | None = None,
    ) -> None:
        session = self._require_session()
        coordinator = session.mixed
        if coordinator is None:
            self._ask_next_item(
                speech_prefix=speech_prefix,
                presentation_behavior=presentation_behavior,
            )
            return

        segment = coordinator.current_segment
        if segment == REVIEW_SEGMENT:
            coordinator.completed[REVIEW_SEGMENT] += 1
            coordinator.review_position += 1
            if coordinator.active_review_record() is None:
                self._finish_session(
                    completed_normally=True, speech_prefix=speech_prefix
                )
            else:
                self._show_review_item(
                    speech_prefix=speech_prefix,
                    presentation_behavior=presentation_behavior,
                )
            return

        if segment not in CORE_SEGMENTS:
            raise RuntimeError("No mixed activity segment is active")
        coordinator.completed[segment] += 1
        if coordinator.completed[segment] < coordinator.plan.length_for(segment):
            self._ask_next_item(
                speech_prefix=speech_prefix,
                presentation_behavior=presentation_behavior,
            )
            return
        self._complete_core_segment(segment, speech_prefix=speech_prefix)

    def _complete_core_segment(
        self, segment: str, speech_prefix: str | None = None
    ) -> None:
        session = self._require_session()
        coordinator = session.mixed
        assert coordinator is not None
        self._perform(RobotBehavior.CELEBRATE)
        session.log("core_segment_completed", segment=segment)

        next_segment = coordinator.plan.segment_after(segment)
        if next_segment == REVIEW_SEGMENT:
            coordinator.prepare_review()
        coordinator.pending_segment = next_segment

        if segment in coordinator.plan.breaks_after:
            self._enter_break(segment, next_segment, speech_prefix=speech_prefix)
        elif next_segment == REVIEW_SEGMENT:
            self._enter_review_introduction(speech_prefix=speech_prefix)
        else:
            self._enter_segment_transition(next_segment, speech_prefix=speech_prefix)

    def _enter_segment_transition(
        self,
        next_segment: str,
        *,
        starting: bool = False,
        speech_prefix: str | None = None,
    ) -> None:
        session = self._require_session()
        coordinator = session.mixed
        assert coordinator is not None
        coordinator.pending_segment = next_segment
        session.question = None
        session.asl_card = None
        self.machine.transition(SessionState.SEGMENT_TRANSITION)
        labels = {
            "math": "number games",
            "phonics": "letter sounds",
            "geography": "map games",
            "asl": "hand letters",
        }
        if starting:
            message = "First, number games! Tap Ready when you are set."
        else:
            message = f"Great work! Next, {labels[next_segment]}. Tap Ready."
        if speech_prefix:
            message = f"{speech_prefix} {message}"
        self._emit_lesson_event(
            "segment_transition", message, RobotBehavior.NOTICE
        )
        session.log("segment_transition", next_segment=next_segment)

    def _enter_break(
        self,
        finished_segment: str,
        next_segment: str,
        *,
        speech_prefix: str | None = None,
    ) -> None:
        session = self._require_session()
        coordinator = session.mixed
        assert coordinator is not None
        coordinator.pending_segment = next_segment
        session.question = None
        session.asl_card = None
        self.machine.transition(SessionState.BREAK)
        message = "Wiggle break! Stretch up tall. Then tap Ready."
        if speech_prefix:
            message = f"{speech_prefix} {message}"
        self._emit_lesson_event("break", message, RobotBehavior.ENCOURAGE)
        session.log(
            "break_started",
            after_segment=finished_segment,
            next_segment=next_segment,
        )

    def _enter_review_introduction(
        self, *, speech_prefix: str | None = None
    ) -> None:
        session = self._require_session()
        coordinator = session.mixed
        assert coordinator is not None
        coordinator.pending_segment = REVIEW_SEGMENT
        session.question = None
        session.asl_card = None
        self.machine.transition(SessionState.REVIEW_INTRODUCTION)
        offered = len(coordinator.review_queue)
        if offered:
            message = "Review time! Let's try a few things again. Tap Ready."
        else:
            message = "You worked carefully! Nothing needs review. Tap Ready to celebrate."
        if speech_prefix:
            message = f"{speech_prefix} {message}"
        self._emit_lesson_event(
            "review_introduction", message, RobotBehavior.CELEBRATE
        )
        session.log("review_prepared", candidates_offered=offered)

    def _begin_mixed_segment(self, segment: str) -> None:
        session = self._require_session()
        coordinator = session.mixed
        assert coordinator is not None
        coordinator.current_segment = segment
        coordinator.pending_segment = None
        session.log("segment_started", segment=segment)
        self._ask_next_item()

    def _show_review_item(
        self,
        speech_prefix: str | None = None,
        presentation_behavior: RobotBehavior | None = None,
    ) -> None:
        session = self._require_session()
        coordinator = session.mixed
        assert coordinator is not None
        record = coordinator.active_review_record()
        if record is None:
            self._finish_session(completed_normally=True, speech_prefix=speech_prefix)
            return
        coordinator.current_segment = REVIEW_SEGMENT
        session.log(
            "review_item_started",
            identity=record.identity,
            domain=record.domain,
            semantics=record.semantics,
        )
        self._ask_next_item(
            speech_prefix=speech_prefix,
            presentation_behavior=presentation_behavior,
        )

    def _finish_session(
        self,
        *,
        completed_normally: bool,
        speech_prefix: str | None = None,
    ) -> None:
        session = self._require_session()
        if self.machine.state is SessionState.SESSION_SUMMARY:
            return
        self.machine.transition(SessionState.SESSION_SUMMARY)
        self.database.finish_session(
            session.session_id,
            session.attempts,
            session.correct_attempts,
            completed_normally=completed_normally,
        )

        if session.mixed is not None:
            session.mixed_summary = self._build_mixed_summary(completed_normally)
            session.question = None
            session.asl_card = None
            if completed_normally and session.mixed.plan.geography_items > 0:
                session.feedback = (
                    "Amazing adventure! You practiced numbers, sounds, maps, and hand letters. "
                    "You kept trying!"
                )
            elif completed_normally:
                session.feedback = (
                    "Amazing adventure! You practiced numbers, sounds, and hand letters. "
                    "You kept trying!"
                )
            else:
                session.feedback = (
                    "You did great learning today. We saved where your adventure ended."
                )
            if speech_prefix:
                session.feedback = f"{speech_prefix} {session.feedback}"
            self._emit_lesson_event(
                "mixed_session_summary", session.feedback, RobotBehavior.CELEBRATE
            )
            self.database.finish_mixed_session(
                session.session_id,
                progress=session.mixed.persisted_progress(),
                summary=session.mixed_summary,
                completed_normally=completed_normally,
            )
        else:
            if session.lesson_type == "asl":
                session.feedback = (
                    f"Nice practice! You practiced {session.practice_count} "
                    f"letter{'s' if session.practice_count != 1 else ''} today."
                )
            else:
                session.feedback = (
                    f"Nice work! You answered {session.correct_attempts} of "
                    f"{session.attempts} questions correctly."
                )
            self._emit_lesson_event(
                "session_summary", session.feedback, RobotBehavior.GOODBYE
            )
        session.log("session_stopped", completed_normally=completed_normally)

    def _build_mixed_summary(self, completed_normally: bool) -> dict[str, Any]:
        session = self._require_session()
        coordinator = session.mixed
        assert coordinator is not None
        scored_candidates = sum(
            record.domain in SCORED_DOMAINS for record in coordinator.review_queue
        )
        self_reported_candidates = sum(
            record.domain == "asl" for record in coordinator.review_queue
        )
        return {
            "session_id": session.session_id,
            "lesson_type": "mixed",
            "plan": coordinator.plan.public_dict(),
            "segments": {
                "planned": coordinator.planned_counts(),
                "completed": dict(coordinator.completed),
            },
            "scored": coordinator.scored_counts(),
            "self_reported_practice": {
                "asl": {
                    "manual_practice_count": coordinator.asl_practice_count,
                    "skip_count": coordinator.asl_skip_count,
                }
            },
            "review": {
                "candidates_offered": {
                    "scored_attempt": scored_candidates,
                    "self_reported_practice": self_reported_candidates,
                    "total": len(coordinator.review_queue),
                },
                "items_completed": {
                    "scored_attempt": coordinator.review_scored_completed,
                    "self_reported_practice": coordinator.review_self_reported_completed,
                    "total": (
                        coordinator.review_scored_completed
                        + coordinator.review_self_reported_completed
                    ),
                },
                "items_skipped": {
                    "scored_attempt": coordinator.review_scored_skipped,
                    "self_reported_practice": coordinator.review_asl_skipped,
                },
                "queue": [record.public_dict() for record in coordinator.review_queue],
            },
            "completed_normally": completed_normally,
            "stopped_early": not completed_normally,
            "completion_status": (
                "completed_normally" if completed_normally else "stopped_early"
            ),
        }

    def _persist_mixed_progress(self) -> None:
        session = self.session
        if (
            session is None
            or session.mixed is None
            or session.mixed_summary is not None
        ):
            return
        self.database.update_mixed_session(
            session.session_id, session.mixed.persisted_progress()
        )

    def _perform(self, behavior: RobotBehavior) -> None:
        self.robot.perform(behavior)
        if self.session is not None:
            self.session.log("robot_behavior_requested", behavior=behavior)

    def _emit_lesson_event(
        self, kind: str, text: str, behavior: RobotBehavior, *, remember: bool = True
    ) -> None:
        session = self._require_session()
        event = self.presentation.enqueue(
            kind=kind,
            spoken_text=text,
            display_text=text,
            robot_behavior=behavior,
            replace_active=True,
        )
        if remember:
            session.lesson_event = event.public_dict()
        session.log(
            "presentation_enqueued",
            revision=event.revision,
            kind=kind,
            behavior=behavior,
        )

    def _require_session(self) -> LessonSession:
        if self.session is None:
            raise RuntimeError("No session has been started")
        return self.session

    def _require_active_session(self) -> LessonSession:
        session = self._require_session()
        if self.machine.state is not SessionState.WAITING_FOR_ANSWER:
            raise RuntimeError("The session is not waiting for an answer")
        return session

    def _require_waiting_session(self) -> LessonSession:
        session = self._require_session()
        if self.machine.state not in {
            SessionState.WAITING_FOR_ANSWER,
            SessionState.WAITING_FOR_CONFIRMATION,
        }:
            raise RuntimeError("The session is not waiting for learner input")
        return session

    def _require_awaiting_asl_confirmation(self) -> LessonSession:
        if self.session is None:
            raise RuntimeError("No ASL card is awaiting manual confirmation")
        session = self.session
        if (
            self._active_domain(session) != "asl"
            or self.machine.state is not SessionState.WAITING_FOR_CONFIRMATION
            or session.asl_card is None
        ):
            raise RuntimeError("No ASL card is awaiting manual confirmation")
        return session

    @staticmethod
    def _public_attempt(attempt: dict[str, Any] | None) -> dict[str, Any] | None:
        if attempt is None:
            return None
        return {
            "submitted_answer": attempt["submitted_answer"],
            "correct": attempt["correct"],
            "feedback": attempt["feedback"],
            "confirmation": attempt.get("confirmation", "typed"),
        }
