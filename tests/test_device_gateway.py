from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from reachy_learning.config import Settings
from reachy_learning.display.gateway import (
    DeviceCredentialStore,
    create_device_gateway,
)
from reachy_learning.web.app import create_app


def gateway_settings(tmp_path: Path, *, host: str = "192.168.50.10") -> tuple[Settings, str, str]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    client_id = "rlb-device-test-7"
    token = "test-only-device-token-with-enough-entropy"
    certificate = tmp_path / "gateway.crt"
    private_key = tmp_path / "gateway.key"
    credentials = tmp_path / "devices.json"
    certificate.write_text("test certificate placeholder", encoding="utf-8")
    private_key.write_text("test key placeholder", encoding="utf-8")
    credentials.write_text(
        json.dumps(
            {
                "version": 1,
                "devices": {
                    client_id: hashlib.sha256(token.encode("utf-8")).hexdigest()
                },
            }
        ),
        encoding="utf-8",
    )
    certificate.chmod(0o600)
    private_key.chmod(0o600)
    credentials.chmod(0o600)
    return (
        Settings(
            database_path=tmp_path / "gateway.db",
            physical_gateway_enabled=True,
            physical_gateway_host=host,
            physical_gateway_certificate=certificate,
            physical_gateway_private_key=private_key,
            physical_gateway_credentials=credentials,
        ),
        client_id,
        token,
    )


def test_physical_gateway_requires_explicit_rfc1918_interface(tmp_path: Path) -> None:
    for host in ("", "0.0.0.0", "127.0.0.1", "localhost", "8.8.8.8", "::1"):
        with pytest.raises(ValueError, match="private|RFC1918"):
            gateway_settings(tmp_path / host.replace(":", "_"), host=host)


def test_credential_store_requires_private_bounded_hashed_map(tmp_path: Path) -> None:
    path = tmp_path / "devices.json"
    path.write_text(
        json.dumps({"version": 1, "devices": {"client-a": "0" * 64}}),
        encoding="utf-8",
    )
    path.chmod(0o644)
    with pytest.raises(ValueError, match="group/world"):
        DeviceCredentialStore(path)
    path.chmod(0o600)
    store = DeviceCredentialStore(path)
    assert store.authenticate(None) is None
    assert store.authenticate("Bearer short") is None
    assert store.authenticate("Basic " + "x" * 40) is None


def test_gateway_is_route_isolated_and_authenticates_bound_client(tmp_path: Path) -> None:
    settings, client_id, token = gateway_settings(tmp_path)
    learner_app = create_app(settings)
    gateway = create_device_gateway(settings, learner_app.state.device_transport)

    with TestClient(gateway) as client:
        assert client.get("/health").json() == {
            "status": "ok",
            "protocol_version": 1,
        }
        for path in ("/", "/child", "/console", "/api/state", "/docs", "/openapi.json"):
            assert client.get(path).status_code == 404

        with pytest.raises(WebSocketDisconnect) as missing_auth:
            with client.websocket_connect("/ws/device"):
                pass
        assert missing_auth.value.code == 1008
        with pytest.raises(WebSocketDisconnect) as query_secret:
            with client.websocket_connect(
                "/ws/device?token=never-in-query",
                headers={"Authorization": f"Bearer {token}"},
            ):
                pass
        assert query_secret.value.code == 1008

        with client.websocket_connect(
            "/ws/device",
            headers={"Authorization": f"Bearer {token}"},
        ) as socket:
            socket.send_json(
                {
                    "protocol_version": 1,
                    "type": "hello",
                    "client_id": client_id,
                    "mode": "touch",
                }
            )
            assert socket.receive_json()["type"] == "diagnostic"
            frame = socket.receive_json()
            assert frame["type"] == "frame"
            assert frame["full_state"] is True


def test_gateway_credential_cannot_impersonate_another_client(tmp_path: Path) -> None:
    settings, _, token = gateway_settings(tmp_path)
    learner_app = create_app(settings)
    gateway = create_device_gateway(settings, learner_app.state.device_transport)
    with TestClient(gateway) as client:
        with client.websocket_connect(
            "/ws/device",
            headers={"Authorization": f"Bearer {token}"},
        ) as socket:
            socket.send_json(
                {
                    "protocol_version": 1,
                    "type": "hello",
                    "client_id": "different-client",
                    "mode": "touch",
                }
            )
            error = socket.receive_json()
            assert error["type"] == "error"
            assert "Credential" in error["detail"]


def test_loopback_device_frame_route_returns_protocol_envelope(tmp_path: Path) -> None:
    settings, _, _ = gateway_settings(tmp_path)
    learner_app = create_app(settings)
    with TestClient(learner_app) as client:
        response = client.get("/api/device/frame")
    assert response.status_code == 200
    payload = response.json()
    assert payload["protocol_version"] == 1
    assert payload["type"] == "frame"
    assert payload["full_state"] is True
    assert payload["frame"]["revision"] == 0


def test_device_secrets_are_absent_from_learner_surface_and_export(tmp_path: Path) -> None:
    settings, client_id, token = gateway_settings(tmp_path)
    learner_app = create_app(settings)
    with TestClient(learner_app) as client:
        state = client.get("/api/state?developer=true").content
        profiles = client.get("/api/parent/profiles").json()
        learner_id = profiles["active_profile_id"]
        export = client.get(f"/api/parent/learners/{learner_id}/export").content
    assert token.encode() not in state
    assert client_id.encode() not in state
    assert token.encode() not in export
    assert client_id.encode() not in export
    with ZipFile(io.BytesIO(export)) as archive:
        assert all("device" not in name and "credential" not in name for name in archive.namelist())
