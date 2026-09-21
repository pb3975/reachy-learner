from __future__ import annotations

import asyncio
from dataclasses import dataclass
import time
from typing import Callable

from fastapi import WebSocket, WebSocketDisconnect

from .emulator import DeviceHub
from .protocol import (
    DeviceFrame,
    DeviceMode,
    FrameAcknowledgementMessage,
    FrameEnvelope,
    HeartbeatMessage,
    HelloMessage,
    PROTOCOL_VERSION,
    TouchActionMessage,
    encode_server_message,
    parse_client_message,
)


FrameProvider = Callable[[], DeviceFrame]
ActionHandler = Callable[[str, DeviceMode, TouchActionMessage], dict[str, object]]


@dataclass(frozen=True, slots=True)
class DeviceTransportRuntime:
    hub: DeviceHub
    frame_provider: FrameProvider
    action_handler: ActionHandler
    heartbeat_seconds: float
    ack_timeout_seconds: float
    retry_limit: int


async def reject_device_websocket(
    websocket: WebSocket, code: str, detail: str
) -> None:
    await websocket.accept()
    await websocket.send_text(
        encode_server_message(
            {
                "protocol_version": PROTOCOL_VERSION,
                "type": "error",
                "code": code,
                "detail": detail[:160],
            }
        )
    )
    await websocket.close(code=1008)


async def serve_device_websocket(
    websocket: WebSocket,
    runtime: DeviceTransportRuntime,
    *,
    authorized_client_id: str | None = None,
) -> None:
    """Serve protocol v1 after the caller has enforced its transport boundary."""

    await websocket.accept()
    client_id: str | None = None
    connection = None
    try:
        raw_hello = await asyncio.wait_for(websocket.receive_text(), timeout=3.0)
        hello = parse_client_message(raw_hello)
        if not isinstance(hello, HelloMessage):
            raise ValueError("First device message must be hello")
        if authorized_client_id is not None and hello.client_id != authorized_client_id:
            raise ValueError("Credential is not valid for this client")
        client_id = hello.client_id
        mode = hello.mode
        connection = runtime.hub.connect(client_id, mode)
        await websocket.send_text(
            encode_server_message(
                {
                    "protocol_version": PROTOCOL_VERSION,
                    "type": "diagnostic",
                    "lifecycle": connection.lifecycle.value,
                    "detail": "Waiting for full-state acknowledgement",
                }
            )
        )
        last_wire_frame = ""
        last_send_at = 0.0
        last_heartbeat_at = time.monotonic()
        retry_count = 0
        acknowledged = False

        async def send_current(*, retry: bool = False) -> str:
            nonlocal last_send_at, retry_count
            frame = runtime.frame_provider()
            wire = encode_server_message(FrameEnvelope(frame=frame))
            await websocket.send_text(wire)
            runtime.hub.sent(client_id, frame.revision, retry=retry)
            last_send_at = time.monotonic()
            retry_count = retry_count + 1 if retry else 0
            return wire

        last_wire_frame = await send_current()
        poll_seconds = max(
            0.05,
            min(
                0.25,
                runtime.ack_timeout_seconds / 2,
                runtime.heartbeat_seconds / 2,
            ),
        )
        while True:
            try:
                raw = await asyncio.wait_for(
                    websocket.receive_text(), timeout=poll_seconds
                )
            except asyncio.TimeoutError:
                now = time.monotonic()
                current_wire = encode_server_message(
                    FrameEnvelope(frame=runtime.frame_provider())
                )
                if current_wire != last_wire_frame:
                    last_wire_frame = await send_current()
                    acknowledged = False
                elif (
                    not acknowledged
                    and now - last_send_at >= runtime.ack_timeout_seconds
                ):
                    if retry_count < runtime.retry_limit:
                        last_wire_frame = await send_current(retry=True)
                    elif retry_count == runtime.retry_limit:
                        runtime.hub.error(
                            client_id,
                            "Display acknowledgement retry limit reached",
                        )
                        retry_count += 1
                if now - last_heartbeat_at >= runtime.heartbeat_seconds:
                    await websocket.send_text(
                        encode_server_message(
                            {
                                "protocol_version": PROTOCOL_VERSION,
                                "type": "heartbeat",
                                "revision": runtime.frame_provider().revision,
                            }
                        )
                    )
                    last_heartbeat_at = now
                runtime.hub.refresh()
                if runtime.hub.lifecycle(client_id).value == "stale/timed-out":
                    await websocket.send_text(
                        encode_server_message(
                            {
                                "protocol_version": PROTOCOL_VERSION,
                                "type": "diagnostic",
                                "lifecycle": "stale/timed-out",
                                "detail": "Heartbeat timed out",
                            }
                        )
                    )
                continue

            message = parse_client_message(raw)
            runtime.hub.seen(client_id)
            if isinstance(message, FrameAcknowledgementMessage):
                acknowledgement = runtime.hub.acknowledge(
                    client_id, message.revision
                )
                acknowledged = bool(
                    acknowledgement["accepted"] or acknowledgement["duplicate"]
                )
                await websocket.send_text(
                    encode_server_message(
                        {
                            "protocol_version": PROTOCOL_VERSION,
                            "type": "frame_ack_result",
                            "revision": message.revision,
                            "lifecycle": runtime.hub.lifecycle(client_id).value,
                            **acknowledgement,
                        }
                    )
                )
            elif isinstance(message, HeartbeatMessage):
                lifecycle = runtime.hub.lifecycle(client_id)
                if lifecycle.value == "recovering":
                    await websocket.send_text(
                        encode_server_message(
                            {
                                "protocol_version": PROTOCOL_VERSION,
                                "type": "diagnostic",
                                "lifecycle": "recovering",
                                "detail": (
                                    "Heartbeat recovered; full-state "
                                    "acknowledgement required"
                                ),
                            }
                        )
                    )
                    last_wire_frame = await send_current()
                    acknowledged = False
                await websocket.send_text(
                    encode_server_message(
                        {
                            "protocol_version": PROTOCOL_VERSION,
                            "type": "heartbeat_ack",
                            "revision": runtime.frame_provider().revision,
                            "lifecycle": runtime.hub.lifecycle(client_id).value,
                        }
                    )
                )
            elif isinstance(message, TouchActionMessage):
                await websocket.send_text(
                    encode_server_message(
                        runtime.action_handler(client_id, mode, message)
                    )
                )
            else:
                raise ValueError("hello may only be sent once")
    except WebSocketDisconnect:
        pass
    except (ValueError, RuntimeError) as exc:
        if client_id:
            runtime.hub.error(client_id, str(exc))
        try:
            await websocket.send_text(
                encode_server_message(
                    {
                        "protocol_version": PROTOCOL_VERSION,
                        "type": "error",
                        "code": "invalid_message",
                        "detail": str(exc)[:160],
                    }
                )
            )
            await websocket.close(code=1008)
        except RuntimeError:
            pass
    finally:
        if client_id:
            runtime.hub.disconnect(client_id, expected=connection)
