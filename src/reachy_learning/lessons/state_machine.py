from __future__ import annotations

from enum import StrEnum


class SessionState(StrEnum):
    IDLE = "IDLE"
    STARTING_SESSION = "STARTING_SESSION"
    ASKING = "ASKING"
    WAITING_FOR_ANSWER = "WAITING_FOR_ANSWER"
    WAITING_FOR_CONFIRMATION = "WAITING_FOR_CONFIRMATION"
    EVALUATING = "EVALUATING"
    FEEDBACK = "FEEDBACK"
    HINTING = "HINTING"
    NEXT_QUESTION = "NEXT_QUESTION"
    SEGMENT_TRANSITION = "SEGMENT_TRANSITION"
    BREAK = "BREAK"
    REVIEW_INTRODUCTION = "REVIEW_INTRODUCTION"
    SESSION_SUMMARY = "SESSION_SUMMARY"


_ALLOWED_TRANSITIONS: dict[SessionState, set[SessionState]] = {
    SessionState.IDLE: {SessionState.STARTING_SESSION},
    SessionState.STARTING_SESSION: {
        SessionState.ASKING,
        SessionState.SEGMENT_TRANSITION,
        SessionState.SESSION_SUMMARY,
    },
    SessionState.ASKING: {
        SessionState.WAITING_FOR_ANSWER,
        SessionState.WAITING_FOR_CONFIRMATION,
        SessionState.SESSION_SUMMARY,
    },
    SessionState.WAITING_FOR_ANSWER: {
        SessionState.EVALUATING,
        SessionState.HINTING,
        SessionState.NEXT_QUESTION,
        SessionState.SESSION_SUMMARY,
    },
    SessionState.WAITING_FOR_CONFIRMATION: {
        SessionState.NEXT_QUESTION,
        SessionState.SESSION_SUMMARY,
    },
    SessionState.EVALUATING: {SessionState.FEEDBACK},
    SessionState.FEEDBACK: {SessionState.NEXT_QUESTION, SessionState.SESSION_SUMMARY},
    SessionState.HINTING: {SessionState.WAITING_FOR_ANSWER},
    SessionState.NEXT_QUESTION: {
        SessionState.ASKING,
        SessionState.SEGMENT_TRANSITION,
        SessionState.BREAK,
        SessionState.REVIEW_INTRODUCTION,
        SessionState.SESSION_SUMMARY,
    },
    SessionState.SEGMENT_TRANSITION: {
        SessionState.ASKING,
        SessionState.SESSION_SUMMARY,
    },
    SessionState.BREAK: {
        SessionState.ASKING,
        SessionState.REVIEW_INTRODUCTION,
        SessionState.SESSION_SUMMARY,
    },
    SessionState.REVIEW_INTRODUCTION: {
        SessionState.ASKING,
        SessionState.SESSION_SUMMARY,
    },
    SessionState.SESSION_SUMMARY: {SessionState.IDLE, SessionState.STARTING_SESSION},
}


class InvalidStateTransition(RuntimeError):
    pass


class LessonStateMachine:
    def __init__(self) -> None:
        self.state = SessionState.IDLE

    def transition(self, target: SessionState) -> None:
        if target not in _ALLOWED_TRANSITIONS[self.state]:
            raise InvalidStateTransition(f"Cannot move from {self.state} to {target}")
        self.state = target
