from __future__ import annotations

import json
from pathlib import Path
import runpy

import pytest

PROVISION = runpy.run_path("scripts/provision_esp32.py")
SETUP = runpy.run_path("scripts/setup_device_gateway.py")
load_bundle = PROVISION["load_bundle"]
exchange = PROVISION["exchange"]
resolve_one_serial_device = PROVISION["resolve_one_serial_device"]
validate_local_ipv4 = SETUP["validate_local_ipv4"]


def test_gateway_setup_accepts_only_explicit_local_use_ipv4() -> None:
    assert validate_local_ipv4("192.168.5.12") == "192.168.5.12"
    assert validate_local_ipv4("10.2.3.4") == "10.2.3.4"
    assert validate_local_ipv4("172.20.1.2") == "172.20.1.2"
    assert validate_local_ipv4("100.68.39.16") == "100.68.39.16"
    for value in (
        "", "localhost", "127.0.0.1", "0.0.0.0", "8.8.8.8",
        "100.128.0.1", "::1",
    ):
        with pytest.raises(ValueError):
            validate_local_ipv4(value)


def test_provisioning_refuses_ambiguous_or_unstable_serial_target(monkeypatch) -> None:
    monkeypatch.setattr(PROVISION["glob"], "glob", lambda _: [])
    with pytest.raises(RuntimeError, match="exactly one"):
        resolve_one_serial_device()
    monkeypatch.setattr(
        PROVISION["glob"], "glob",
        lambda _: [
            "/dev/serial/by-id/usb-Espressif_one",
            "/dev/serial/by-id/usb-Espressif_two",
        ],
    )
    with pytest.raises(RuntimeError, match="found 2"):
        resolve_one_serial_device()


def test_provisioning_opens_usb_without_reset_control_pulses(monkeypatch) -> None:
    writes: list[bytes] = []

    class FakeSerial:
        def __init__(self, **kwargs: object) -> None:
            # The kernel asserts both lines on open; the script must never
            # produce DTR low with RTS high, which resets the ESP32-S3.
            assert kwargs["port"] == "/stable-device"
            assert kwargs["dsrdtr"] is True and kwargs["rtscts"] is True
            self._dtr = True
            self._rts = True
            self.port = kwargs["port"]

        @property
        def dtr(self) -> bool:
            return self._dtr

        @dtr.setter
        def dtr(self, value: bool) -> None:
            assert not (value is False and self._rts is True), "reset pattern"
            self._dtr = value

        @property
        def rts(self) -> bool:
            return self._rts

        @rts.setter
        def rts(self, value: bool) -> None:
            assert not (value is True and self._dtr is False), "reset pattern"
            self._rts = value

        def __enter__(self) -> "FakeSerial":
            assert self.dtr is False
            assert self.rts is False
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def reset_input_buffer(self) -> None:
            return None

        def write(self, value: bytes) -> int:
            writes.append(value)
            return len(value)

        def flush(self) -> None:
            return None

        def readline(self) -> bytes:
            return b"RLBP1 OK\n"

    monkeypatch.setattr(PROVISION["serial"], "Serial", FakeSerial)
    exchange("/stable-device", {"command": "reset"})
    assert writes[0].startswith(b"RLBP1 ")
    assert writes[1] == b'{"command":"reset"}'


def test_provisioning_bundle_is_private_and_strict(tmp_path: Path) -> None:
    path = tmp_path / "provisioning.json"
    payload = {
        "version": 1,
        "gateway_host": "192.168.1.10",
        "gateway_port": 8443,
        "client_id": "rlb-random",
        "device_token": "x" * 48,
        "ca_pem": "-----BEGIN CERTIFICATE-----\n" + "x" * 64
        + "\n-----END CERTIFICATE-----\n",
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    path.chmod(0o644)
    with pytest.raises(RuntimeError, match="mode 600"):
        load_bundle(path)
    path.chmod(0o600)
    assert load_bundle(path) == payload
    payload["unexpected"] = True
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(RuntimeError, match="schema"):
        load_bundle(path)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("gateway_host", "0.0.0.0"),
        ("gateway_host", "example.com"),
        ("gateway_host", "100.128.0.1"),
        ("gateway_port", True),
        ("gateway_port", 0),
        ("client_id", "contains spaces"),
        ("device_token", "short"),
        ("ca_pem", "not a certificate"),
    ],
)
def test_provisioning_bundle_rejects_values_firmware_would_reject(
    tmp_path: Path, field: str, value: object
) -> None:
    path = tmp_path / "provisioning.json"
    payload: dict[str, object] = {
        "version": 1,
        "gateway_host": "192.168.1.10",
        "gateway_port": 8443,
        "client_id": "rlb-random",
        "device_token": "x" * 48,
        "ca_pem": "-----BEGIN CERTIFICATE-----\n" + "x" * 64
        + "\n-----END CERTIFICATE-----\n",
    }
    payload[field] = value
    path.write_text(json.dumps(payload), encoding="utf-8")
    path.chmod(0o600)
    with pytest.raises(RuntimeError, match="invalid values"):
        load_bundle(path)


def test_wifi_file_requires_private_mode_and_known_keys(tmp_path: Path) -> None:
    parse_options = PROVISION["parse_options"]
    read_wifi_file = PROVISION["read_wifi_file"]
    path = tmp_path / "wifi.env"
    path.write_text("META_API_KEY=unrelated\nIOT_SSID=Home Things\nIOT_PASSWORD='p@ss word'\n", encoding="utf-8")
    path.chmod(0o644)
    with pytest.raises(RuntimeError, match="mode 600"):
        read_wifi_file(path)
    path.chmod(0o600)
    assert read_wifi_file(path) == ("Home Things", "p@ss word")
    path.write_text("WIFI_SSID=only\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="needs"):
        read_wifi_file(path)
    flags, wifi = parse_options(["--wait-setup", "--wifi-file", str(path)])
    assert flags == {"--wait-setup"} and wifi == path
    with pytest.raises(SystemExit):
        parse_options(["--ssid", "never"])
