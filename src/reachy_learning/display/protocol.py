from __future__ import annotations

import json
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from reachy_learning.robot.behaviors import RobotBehavior


PROTOCOL_VERSION = 1
MAX_MESSAGE_BYTES = 4096
MAX_TEXT_LENGTH = 320
MAX_ERROR_LENGTH = 160
MAX_ACTION_ID_LENGTH = 64
MAX_CLIENT_ID_LENGTH = 64
MAX_VISUAL_VALUES = 8
MAX_ASSETS = 4
MAX_ACTIONS = 7
# Protocol v1 addition (geography): five lesson IDs, `geography` as a scored
# domain, and the `picture_choice`/`place_picture` visual kinds. Server, emulator,
# firmware parser, and document change together.
LESSON_IDS = ("math", "phonics", "geography", "asl", "mixed")
MAX_LESSONS = len(LESSON_IDS)
DOMAINS = ("math", "phonics", "geography", "asl")
VISUAL_KINDS = (
    "number", "objects", "choice", "equation", "sequence", "letter", "letter_sound",
    "picture_word", "cvc_word", "picture_choice", "place_picture", "asl_hand",
)

ShortToken = Annotated[str, StringConstraints(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")]
ClientId = Annotated[str, StringConstraints(min_length=1, max_length=MAX_CLIENT_ID_LENGTH, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")]
ActionId = Annotated[str, StringConstraints(min_length=1, max_length=MAX_ACTION_ID_LENGTH, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")]


class FrameKind(StrEnum):
    LESSON_CHOICE = "lesson_choice"
    QUESTION = "question"
    HINT_FEEDBACK = "hint_feedback"
    ASL_REFERENCE_CARD = "asl_reference_card"
    SEGMENT_TRANSITION = "segment_transition"
    BREAK = "break"
    REVIEW = "review"
    SESSION_SUMMARY = "session_summary"
    INTERRUPTED_ERROR = "interrupted_error"


class DeviceLifecycle(StrEnum):
    IDLE = "idle"
    QUEUED = "queued"
    SPEAKING = "speaking"
    PAUSED = "paused"
    COMPLETED = "completed"
    INTERRUPTED = "interrupted"
    ERROR = "error"


class DeviceAction(StrEnum):
    CHOOSE_LESSON = "choose_lesson"
    REPEAT = "repeat"
    HINT = "hint"
    SKIP = "skip"
    CONTINUE = "continue"
    CONFIRM_ASL = "confirm_asl"
    STOP = "stop"


class DeviceMode(StrEnum):
    TOUCH = "touch"
    DISPLAY_ONLY = "display_only"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class DeviceActivity(StrictModel):
    domain: Literal["math", "phonics", "geography", "asl"] | None = None
    activity_id: ShortToken | None = None
    skill: ShortToken | None = None
    visual_kind: Literal["number", "objects", "choice", "equation", "sequence", "letter", "letter_sound", "picture_word", "cvc_word", "picture_choice", "place_picture", "asl_hand"] | None = None
    visual_values: list[Annotated[str, StringConstraints(max_length=24)]] = Field(default_factory=list, max_length=MAX_VISUAL_VALUES)
    manual_confirmation: bool = False
    simulated: bool = False


class DeviceProgress(StrictModel):
    label: Annotated[str, StringConstraints(min_length=1, max_length=48)]
    current: int = Field(ge=0, le=100, strict=True)
    total: int = Field(ge=0, le=100, strict=True)

    @model_validator(mode="after")
    def current_not_after_total(self) -> "DeviceProgress":
        if self.total and self.current > self.total:
            raise ValueError("Progress current cannot exceed total")
        return self


class DeviceFrame(StrictModel):
    revision: int = Field(ge=0, le=2_147_483_647, strict=True)
    kind: FrameKind
    lifecycle: DeviceLifecycle
    spoken_text: Annotated[str, StringConstraints(max_length=MAX_TEXT_LENGTH)] | None
    display_text: Annotated[str, StringConstraints(max_length=MAX_TEXT_LENGTH)]
    robot_behavior: RobotBehavior
    activity: DeviceActivity | None = None
    assets: list[Annotated[str, StringConstraints(pattern=r"^asl_letter_[a-z]$")]] = Field(default_factory=list, max_length=MAX_ASSETS)
    progress: DeviceProgress | None = None
    available_lessons: list[Literal["math", "phonics", "geography", "asl", "mixed"]] = Field(default_factory=list, max_length=MAX_LESSONS)
    actions: list[DeviceAction] = Field(default_factory=list, max_length=MAX_ACTIONS)
    error: Annotated[str, StringConstraints(max_length=MAX_ERROR_LENGTH)] | None = None

    @model_validator(mode="after")
    def enforce_safe_payload(self) -> "DeviceFrame":
        for text in (self.spoken_text, self.display_text, self.error):
            if text and ("<" in text or ">" in text):
                raise ValueError("Device text cannot contain HTML markup")
            if text and ("://" in text or text.startswith(("/", "file:"))):
                raise ValueError("Device text cannot contain URLs or filesystem paths")
        if len(set(self.assets)) != len(self.assets):
            raise ValueError("Device assets must be unique")
        if len(set(self.actions)) != len(self.actions):
            raise ValueError("Device actions must be unique")
        if len(set(self.available_lessons)) != len(self.available_lessons):
            raise ValueError("Device lessons must be unique")
        return self


class FrameEnvelope(StrictModel):
    protocol_version: Literal[PROTOCOL_VERSION] = PROTOCOL_VERSION
    type: Literal["frame"] = "frame"
    full_state: Literal[True] = True
    frame: DeviceFrame


class HelloMessage(StrictModel):
    protocol_version: Literal[PROTOCOL_VERSION]
    type: Literal["hello"]
    client_id: ClientId
    mode: DeviceMode


class FrameAcknowledgementMessage(StrictModel):
    protocol_version: Literal[PROTOCOL_VERSION]
    type: Literal["frame_ack"]
    revision: int = Field(ge=0, le=2_147_483_647, strict=True)


class HeartbeatMessage(StrictModel):
    protocol_version: Literal[PROTOCOL_VERSION]
    type: Literal["heartbeat"]
    revision: int = Field(ge=0, le=2_147_483_647, strict=True)


class TouchActionMessage(StrictModel):
    protocol_version: Literal[PROTOCOL_VERSION]
    type: Literal["action"]
    action_id: ActionId
    revision: int = Field(ge=0, le=2_147_483_647, strict=True)
    action: DeviceAction
    lesson_type: Literal["math", "phonics", "geography", "asl", "mixed"] | None = None

    @model_validator(mode="after")
    def validate_lesson_argument(self) -> "TouchActionMessage":
        if self.action is DeviceAction.CHOOSE_LESSON and self.lesson_type is None:
            raise ValueError("choose_lesson requires lesson_type")
        if self.action is not DeviceAction.CHOOSE_LESSON and self.lesson_type is not None:
            raise ValueError("lesson_type is only valid for choose_lesson")
        return self


ClientMessage = HelloMessage | FrameAcknowledgementMessage | HeartbeatMessage | TouchActionMessage


def parse_client_message(raw: str | bytes) -> ClientMessage:
    payload_bytes = raw.encode("utf-8") if isinstance(raw, str) else raw
    if len(payload_bytes) > MAX_MESSAGE_BYTES:
        raise ValueError(f"Device message exceeds {MAX_MESSAGE_BYTES} bytes")

    def strict_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        value: dict[str, Any] = {}
        for key, item in pairs:
            if key in value:
                raise ValueError(f"Duplicate JSON field: {key}")
            value[key] = item
        return value

    try:
        value = json.loads(payload_bytes, object_pairs_hook=strict_object)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("Device message is not valid UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("Device message must be a JSON object")
    model = {"hello": HelloMessage, "frame_ack": FrameAcknowledgementMessage, "heartbeat": HeartbeatMessage, "action": TouchActionMessage}.get(value.get("type"))
    if model is None:
        raise ValueError("Unknown device message type")
    try:
        # Parsing above rejects duplicate keys; Pydantic's JSON path then keeps
        # strict JSON scalar handling while decoding string-backed enums.
        return model.model_validate_json(payload_bytes)  # type: ignore[return-value]
    except Exception as exc:
        raise ValueError(f"Invalid {value.get('type')} message: {exc}") from exc


def encode_server_message(message: BaseModel | dict[str, Any]) -> str:
    value = message.model_dump(mode="json") if isinstance(message, BaseModel) else message
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > MAX_MESSAGE_BYTES:
        raise ValueError(f"Server message exceeds {MAX_MESSAGE_BYTES} bytes")
    return encoded
