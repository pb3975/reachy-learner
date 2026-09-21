from __future__ import annotations

from typing import Any, Iterable

from reachy_learning.robot.behaviors import RobotBehavior

from .labels import SEGMENT_LABELS
from .protocol import DeviceAction, DeviceActivity, DeviceFrame, DeviceLifecycle, DeviceProgress, FrameKind


_EVENT_KIND_MAP = {
    "question": FrameKind.QUESTION,
    "voice_nudge": FrameKind.QUESTION,
    "voice_echo": FrameKind.QUESTION,
    "voice_confirm": FrameKind.QUESTION,
    "hint": FrameKind.HINT_FEEDBACK,
    "asl_reference_card": FrameKind.ASL_REFERENCE_CARD,
    "segment_transition": FrameKind.SEGMENT_TRANSITION,
    "break": FrameKind.BREAK,
    "review_introduction": FrameKind.REVIEW,
    "review_question": FrameKind.REVIEW,
    "review_asl_reference_card": FrameKind.REVIEW,
    "session_summary": FrameKind.SESSION_SUMMARY,
    "mixed_session_summary": FrameKind.SESSION_SUMMARY,
}


def frame_from_snapshot(snapshot: dict[str, Any], *, enabled_lessons: Iterable[str]) -> DeviceFrame:
    presentation = snapshot.get("presentation") or {}
    event = presentation.get("active") or snapshot.get("lesson_event")
    if event is None:
        return DeviceFrame(
            revision=0,
            kind=FrameKind.LESSON_CHOICE,
            lifecycle=DeviceLifecycle.IDLE,
            spoken_text=None,
            display_text="Choose a learning adventure",
            robot_behavior=RobotBehavior.IDLE,
            available_lessons=list(enabled_lessons),
            actions=[DeviceAction.CHOOSE_LESSON],
        )

    revision = int(event["revision"])
    lifecycle = DeviceLifecycle(str(event["lifecycle"]))
    kind = _EVENT_KIND_MAP.get(str(event["kind"]), FrameKind.HINT_FEEDBACK)
    error: str | None = None
    last_error = presentation.get("last_error")
    if last_error and last_error.get("revision") == revision:
        lifecycle = DeviceLifecycle.ERROR
        kind = FrameKind.INTERRUPTED_ERROR
        error = str(last_error.get("detail") or "Presentation timed out")[:160]
    elif lifecycle is DeviceLifecycle.INTERRUPTED:
        kind = FrameKind.INTERRUPTED_ERROR

    state = str(snapshot.get("state") or "IDLE")
    # A finished session keeps its last question in the snapshot; the summary
    # screen should not still draw that question's picture.
    activity, assets = (None, []) if state == "SESSION_SUMMARY" else _activity(snapshot)
    gated = lifecycle in {DeviceLifecycle.QUEUED, DeviceLifecycle.SPEAKING, DeviceLifecycle.PAUSED}
    actions: list[DeviceAction] = []
    if not gated:
        if state in {"WAITING_FOR_ANSWER", "WAITING_FOR_CONFIRMATION"}:
            actions.extend([DeviceAction.REPEAT, DeviceAction.SKIP])
        if state == "WAITING_FOR_ANSWER":
            actions.append(DeviceAction.HINT)
        if state == "WAITING_FOR_CONFIRMATION":
            actions.append(DeviceAction.CONFIRM_ASL)
        if state in {"SEGMENT_TRANSITION", "BREAK", "REVIEW_INTRODUCTION"}:
            actions.extend([DeviceAction.REPEAT, DeviceAction.CONTINUE])
        if state == "SESSION_SUMMARY":
            actions.append(DeviceAction.CHOOSE_LESSON)
    if state not in {"IDLE", "SESSION_SUMMARY"}:
        actions.append(DeviceAction.STOP)

    return DeviceFrame(
        revision=revision,
        kind=kind,
        lifecycle=lifecycle,
        spoken_text=str(event["spoken_text"]),
        display_text=str(event["display_text"]),
        robot_behavior=RobotBehavior(str(event["robot_behavior"])),
        activity=activity,
        assets=assets,
        progress=_progress(snapshot),
        available_lessons=list(enabled_lessons) if DeviceAction.CHOOSE_LESSON in actions else [],
        actions=actions,
        error=error,
    )


def _activity(snapshot: dict[str, Any]) -> tuple[DeviceActivity | None, list[str]]:
    card = snapshot.get("asl_card")
    if card:
        asset_id = f"asl_letter_{str(card['letter']).lower()}"
        return DeviceActivity(
            domain="asl",
            activity_id=card["id"],
            skill="fingerspelling",
            visual_kind="asl_hand",
            visual_values=[str(card["letter"]), str(card["movement"]["kind"])],
            manual_confirmation=True,
        ), [asset_id]
    question = snapshot.get("question")
    if not question:
        return None, []
    visual = question.get("visual") or {}
    kind = visual.get("kind")
    values: list[str] = []
    keys_by_kind = {
        "number": ("value",), "objects": ("emoji", "count"), "choice": ("values",),
        "equation": ("left", "operator", "right"), "sequence": ("values",),
        "letter": ("letter",),
        "letter_sound": ("letter", "example"), "picture_word": ("emoji", "word"),
        "cvc_word": ("emoji", "word", "blanks"),
        # Geography: the picture is a local asset name, never a path; the
        # choices follow in display order so the board draws the same cards.
        "picture_choice": ("picture", "choices"), "place_picture": ("picture", "name"),
    }
    for key in keys_by_kind.get(kind, ()):
        value = visual.get(key)
        if isinstance(value, list):
            values.extend(str(item)[:24] for item in value[:8])
        elif value is not None:
            values.append(str(value)[:24])
    return DeviceActivity(
        domain=question.get("domain"), activity_id=question.get("id"),
        skill=question.get("skill"), visual_kind=kind, visual_values=values[:8],
    ), []


def _progress(snapshot: dict[str, Any]) -> DeviceProgress | None:
    progress = snapshot.get("segment_progress")
    if not progress:
        return None
    segment = snapshot.get("current_segment") or progress.get("next_segment")
    if not segment:
        return None
    completed = int(progress.get("completed", {}).get(segment, 0))
    total = int(progress.get("current", {}).get("planned", 0)) if segment == "review" else int(progress.get("planned", {}).get(segment, 0))
    current = min(completed + 1, total) if snapshot.get("state") in {"WAITING_FOR_ANSWER", "WAITING_FOR_CONFIRMATION"} else min(completed, total)
    return DeviceProgress(label=SEGMENT_LABELS.get(segment, "Adventure"), current=current, total=total)
