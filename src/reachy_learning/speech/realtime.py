"""Loopback WebSocket that streams audio chunks to the speech gateway.

Mounted only on the loopback application, never on the physical device
gateway. The client sends small JSON messages (`start`, `audio_chunk`, `end`,
`cancel`); the server answers with session state and normalized speech events
only. A final transcript is never scored here: it becomes a proposal that the
child page consumes through the same confirmation-required path as the
Reachy microphone.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
from typing import Any, Callable, Literal

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing import Annotated

from .provider import MAX_AUDIO_CHUNK_BYTES, SpeechGateway, SpeechSession


MAX_SPEECH_MESSAGE_BYTES = 4096  # matches uvicorn ws_max_size on the deployed listener
# base64 of the largest permitted chunk, with padding.
MAX_AUDIO_FIELD_CHARS = ((MAX_AUDIO_CHUNK_BYTES + 2) // 3) * 4
POLL_SECONDS = 0.1
START_TIMEOUT_SECONDS = 3.0


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SpeechStartMessage(_Strict):
    type: Literal["start"]
    fixture_id: Annotated[str, StringConstraints(min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")] | None = None


class SpeechAudioChunkMessage(_Strict):
    type: Literal["audio_chunk"]
    audio: Annotated[str, StringConstraints(min_length=1, max_length=MAX_AUDIO_FIELD_CHARS, pattern=r"^[A-Za-z0-9+/]+={0,2}$")]

    def decode(self) -> bytes:
        try:
            chunk = base64.b64decode(self.audio, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("Audio chunk is not valid base64") from exc
        if not chunk or len(chunk) > MAX_AUDIO_CHUNK_BYTES:
            raise ValueError(f"Audio chunk must be 1-{MAX_AUDIO_CHUNK_BYTES} bytes")
        return chunk


class SpeechEndMessage(_Strict):
    type: Literal["end"]


class SpeechCancelMessage(_Strict):
    type: Literal["cancel"]


SpeechClientMessage = SpeechStartMessage | SpeechAudioChunkMessage | SpeechEndMessage | SpeechCancelMessage
_MODELS = {
    "start": SpeechStartMessage,
    "audio_chunk": SpeechAudioChunkMessage,
    "end": SpeechEndMessage,
    "cancel": SpeechCancelMessage,
}


def parse_speech_client_message(raw: str | bytes) -> SpeechClientMessage:
    payload = raw.encode("utf-8") if isinstance(raw, str) else raw
    if len(payload) > MAX_SPEECH_MESSAGE_BYTES:
        raise ValueError(f"Speech message exceeds {MAX_SPEECH_MESSAGE_BYTES} bytes")
    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Speech message is not valid UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("Speech message must be a JSON object")
    model = _MODELS.get(value.get("type"))
    if model is None:
        raise ValueError("Unknown speech message type")
    try:
        return model.model_validate_json(payload)  # type: ignore[return-value]
    except Exception as exc:
        raise ValueError(f"Invalid {value.get('type')} message: {str(exc)[:120]}") from exc


def _encode(message: dict[str, Any]) -> str:
    return json.dumps(message, ensure_ascii=False, separators=(",", ":"))


async def _send_error(websocket: WebSocket, detail: str) -> None:
    await websocket.send_text(_encode({"type": "error", "detail": detail[:160]}))


async def serve_speech_websocket(
    websocket: WebSocket,
    gateway: SpeechGateway,
    *,
    ready_for_answer: Callable[[], None],
) -> None:
    """Serve one bounded streaming session; `ready_for_answer` raises when the lesson cannot listen."""
    await websocket.accept()
    session: SpeechSession | None = None
    last_state: str | None = None

    async def flush() -> None:
        nonlocal last_state
        assert session is not None
        for event in gateway.drain_events(session.session_id):
            await websocket.send_text(_encode({"type": "speech_event", "event": event}))
        state = session.public_dict()
        if state["state"] != last_state or state["has_proposal"]:
            last_state = state["state"]
            await websocket.send_text(_encode({"type": "session", **state}))

    try:
        raw = await asyncio.wait_for(websocket.receive_text(), timeout=START_TIMEOUT_SECONDS)
        start = parse_speech_client_message(raw)
        if not isinstance(start, SpeechStartMessage):
            raise ValueError("First speech message must be start")
        try:
            ready_for_answer()
            session = gateway.open_session(fixture_id=start.fixture_id)
        except RuntimeError as exc:
            await _send_error(websocket, str(exc))
            await websocket.close(code=1008)
            return
        await flush()
        while True:
            try:
                raw = await asyncio.wait_for(websocket.receive_text(), timeout=POLL_SECONDS)
            except asyncio.TimeoutError:
                await flush()
                if not session.active:
                    break
                continue
            message = parse_speech_client_message(raw)
            if isinstance(message, SpeechAudioChunkMessage):
                try:
                    gateway.send_audio(session.session_id, message.decode())
                except (RuntimeError, ValueError) as exc:
                    await flush()
                    await _send_error(websocket, str(exc))
                    if not session.active:
                        break
                    continue
                await flush()
                if not session.active:
                    break
            elif isinstance(message, SpeechEndMessage):
                gateway.end_audio(session.session_id)
                await flush()
                break
            elif isinstance(message, SpeechCancelMessage):
                gateway.cancel()
                await flush()
                break
            else:
                raise ValueError("start may only be sent once")
        await websocket.close(code=1000)
    except WebSocketDisconnect:
        pass
    except (ValueError, RuntimeError) as exc:
        try:
            await _send_error(websocket, str(exc))
            await websocket.close(code=1008)
        except RuntimeError:
            pass
    finally:
        if session is not None and session.active:
            gateway.close_session(session.session_id)
