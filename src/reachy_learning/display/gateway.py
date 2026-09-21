from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import secrets
import stat

from fastapi import FastAPI, WebSocket

from reachy_learning.config import Settings

from .protocol import PROTOCOL_VERSION
from .transport import DeviceTransportRuntime, serve_device_websocket


_CLIENT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")


class DeviceCredentialStore:
    """Read a bounded client-id to bearer-token-digest map outside Git."""

    def __init__(self, path: Path) -> None:
        self.path = path
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            raise ValueError("Device credential file must not be group/world accessible")
        raw = path.read_bytes()
        if len(raw) > 32_768:
            raise ValueError("Device credential file is too large")
        try:
            value = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Device credential file is not valid UTF-8 JSON") from exc
        if not isinstance(value, dict) or set(value) != {"version", "devices"}:
            raise ValueError("Device credential file has an invalid schema")
        if value["version"] != 1 or isinstance(value["version"], bool):
            raise ValueError("Unsupported device credential file version")
        devices = value["devices"]
        if not isinstance(devices, dict) or not 1 <= len(devices) <= 64:
            raise ValueError("Device credential file must contain 1 to 64 devices")
        if any(
            not isinstance(client_id, str)
            or _CLIENT_ID.fullmatch(client_id) is None
            or not isinstance(digest, str)
            or _DIGEST.fullmatch(digest) is None
            for client_id, digest in devices.items()
        ):
            raise ValueError("Device credential entry is invalid")
        self._devices: dict[str, str] = dict(devices)

    def authenticate(self, authorization: str | None) -> str | None:
        if not authorization or not authorization.startswith("Bearer "):
            return None
        token = authorization[7:]
        if not 32 <= len(token) <= 256 or any(char.isspace() for char in token):
            return None
        candidate = hashlib.sha256(token.encode("utf-8")).hexdigest()
        for client_id, expected in self._devices.items():
            if secrets.compare_digest(candidate, expected):
                return client_id
        return None


def create_device_gateway(
    settings: Settings,
    runtime: DeviceTransportRuntime,
) -> FastAPI:
    if not settings.physical_gateway_enabled:
        raise ValueError("Physical device gateway is not enabled")
    credentials = DeviceCredentialStore(settings.physical_gateway_credentials)
    gateway = FastAPI(
        title="Reachy Learning Device Gateway",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @gateway.get("/health")
    async def health() -> dict[str, object]:
        return {"status": "ok", "protocol_version": PROTOCOL_VERSION}

    @gateway.websocket("/ws/device")
    async def physical_device_socket(websocket: WebSocket) -> None:
        if websocket.url.query:
            await websocket.close(code=1008)
            return
        client_id = credentials.authenticate(websocket.headers.get("authorization"))
        if client_id is None:
            await websocket.close(code=1008)
            return
        await serve_device_websocket(
            websocket,
            runtime,
            authorized_client_id=client_id,
        )

    return gateway
