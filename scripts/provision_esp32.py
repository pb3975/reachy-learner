#!/usr/bin/env python3
"""Provision the one attached Reachy display without secret CLI arguments."""

from __future__ import annotations

import getpass
import glob
from ipaddress import IPv4Address, ip_address
import json
import os
from pathlib import Path
import re
import stat
import sys
import time

import serial


ROOT = Path(__file__).resolve().parents[1]
SECRETS_DIR = Path(
    os.environ.get("REACHY_BUDDY_DEVICE_SECRETS_DIR") or ROOT / ".local" / "device-secrets"
).expanduser()
BUNDLE = SECRETS_DIR / "provisioning.json"
MAX_PROVISION_BYTES = 8_192
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_.:~\-]+\Z")


def local_ipv4(raw: object) -> bool:
    if not isinstance(raw, str):
        return False
    try:
        address = ip_address(raw)
    except ValueError:
        return False
    ranges = (
        (IPv4Address("10.0.0.0"), IPv4Address("10.255.255.255")),
        (IPv4Address("172.16.0.0"), IPv4Address("172.31.255.255")),
        (IPv4Address("192.168.0.0"), IPv4Address("192.168.255.255")),
        (IPv4Address("100.64.0.0"), IPv4Address("100.127.255.255")),
    )
    return isinstance(address, IPv4Address) and any(
        lower <= address <= upper for lower, upper in ranges
    )


def bounded_token(value: object, minimum: int, maximum: int) -> bool:
    return (
        isinstance(value, str)
        and minimum <= len(value) <= maximum
        and TOKEN_PATTERN.fullmatch(value) is not None
    )


def resolve_one_serial_device() -> str:
    devices = sorted(
        path
        for path in glob.glob("/dev/serial/by-id/*")
        if "Espressif" in Path(path).name
    )
    if len(devices) != 1:
        raise RuntimeError(
            f"Expected exactly one attached Espressif serial device; found {len(devices)}"
        )
    return devices[0]


def load_bundle(path: Path = BUNDLE) -> dict[str, object]:
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise RuntimeError("Provisioning bundle must be mode 600")
    raw = path.read_bytes()
    if len(raw) > 16_384:
        raise RuntimeError("Provisioning bundle is unexpectedly large")
    value = json.loads(raw)
    expected = {
        "version", "gateway_host", "gateway_port", "client_id",
        "device_token", "ca_pem",
    }
    if not isinstance(value, dict) or set(value) != expected or value["version"] != 1:
        raise RuntimeError("Provisioning bundle has an invalid schema")
    port = value["gateway_port"]
    ca_pem = value["ca_pem"]
    if (
        not local_ipv4(value["gateway_host"])
        or isinstance(port, bool)
        or not isinstance(port, int)
        or not 1 <= port <= 65_535
        or not bounded_token(value["client_id"], 1, 64)
        or not bounded_token(value["device_token"], 32, 256)
        or not isinstance(ca_pem, str)
        or not 64 <= len(ca_pem.encode("utf-8")) <= 2_048
        or not ca_pem.startswith("-----BEGIN CERTIFICATE-----")
        or "-----END CERTIFICATE-----" not in ca_pem
    ):
        raise RuntimeError("Provisioning bundle contains invalid values")
    return value


def open_link(port: str) -> serial.Serial:
    """Open the USB-JTAG serial port without pulsing the ESP32-S3 reset line.

    The kernel asserts DTR and RTS together on open. PySerial then clears DTR
    before RTS, which briefly leaves RTS high with DTR low: exactly the pattern
    the USB-Serial-JTAG peripheral treats as a chip reset. Keeping DTR under our
    control (``dsrdtr=True``) lets the port open with RTS cleared first, and
    DTR is released afterwards, so the running firmware is never reset.
    """
    link = serial.Serial(
        port=port,
        baudrate=115200,
        timeout=0.5,
        write_timeout=3,
        exclusive=True,
        dsrdtr=True,
        rtscts=True,
    )
    # Order matters: RTS first (EN stays high), then DTR. Ending with RTS high
    # and DTR low would hold the chip in reset for as long as the port is open.
    link.rts = False
    link.dtr = False
    return link


def _read_lines(link: serial.Serial, seconds: float, marker: str) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        line = link.readline().decode("utf-8", errors="replace")
        if marker in line:
            return True
    return False


SETUP_MARKER = "local USB provisioning mode"


def wait_for_setup_mode(port: str, seconds: float = 90.0) -> None:
    """Hold the port open (reset-free) until the firmware reports USB setup mode.

    The USB-Serial-JTAG strap line only acts during the reset sequence, so the
    firmware's deliberate BOOT-button check after application start cannot be
    satisfied in software. The operator presses RESET, then within half a
    second holds BOOT for about three seconds; this waits for the firmware's
    own confirmation line so provisioning is never sent to a normal-mode board.
    """
    print("Press RESET on the board, then within half a second press and hold BOOT for three seconds.")
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        # RESET re-enumerates the USB-Serial-JTAG device, so the port comes and
        # goes; keep re-opening it until the firmware prints its confirmation.
        try:
            link = open_link(resolve_one_serial_device())
        except (RuntimeError, serial.SerialException, OSError):
            time.sleep(0.5)
            continue
        try:
            with link:
                if _read_lines(link, min(5.0, max(0.5, deadline - time.monotonic())), SETUP_MARKER):
                    print("Board reported USB setup mode.")
                    return
        except (serial.SerialException, OSError):
            time.sleep(0.5)
    raise RuntimeError("Board did not report USB setup mode within the wait window")


def exchange(port: str, payload: dict[str, object]) -> None:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    if len(body) > MAX_PROVISION_BYTES:
        raise RuntimeError("Provisioning payload exceeds the firmware limit")
    link = open_link(port)
    with link:
        link.reset_input_buffer()
        link.write(f"RLBP1 {len(body)}\n".encode("ascii"))
        link.write(body)
        link.flush()
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            line = link.readline().decode("utf-8", errors="replace").strip()
            if line == "RLBP1 OK":
                return
            if line.startswith("RLBP1 ERROR "):
                raise RuntimeError(line.removeprefix("RLBP1 ERROR ")[:120])
    raise RuntimeError("Device did not acknowledge provisioning")


def read_wifi_file(path: Path) -> tuple[str, str]:
    """Read Wi-Fi credentials from a private KEY=VALUE file instead of prompts.

    The file must be mode 0600, is only ever named by path (never its values),
    and is deleted after a successful provision so credentials are not kept.
    """
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise RuntimeError("Wi-Fi credential file must be mode 600")
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip("'\"")
    ssid = values.get("WIFI_SSID") or values.get("IOT_SSID") or ""
    password = values.get("WIFI_PASSWORD") or values.get("IOT_PASSWORD") or ""
    if not ssid or not password:
        raise RuntimeError("Wi-Fi credential file needs WIFI_SSID/IOT_SSID and WIFI_PASSWORD/IOT_PASSWORD")
    return ssid, password


def parse_options(arguments: list[str]) -> tuple[set[str], Path | None]:
    flags: set[str] = set()
    wifi_file: Path | None = None
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument == "--wifi-file":
            if index + 1 >= len(arguments):
                raise SystemExit("--wifi-file requires a path")
            wifi_file = Path(arguments[index + 1]).expanduser()
            index += 2
            continue
        if argument not in {"--reset", "--wait-setup"}:
            raise SystemExit("Only the non-secret --reset, --wait-setup and --wifi-file PATH options are supported")
        flags.add(argument)
        index += 1
    return flags, wifi_file


def main() -> None:
    options, wifi_file = parse_options(sys.argv[1:])
    reset = "--reset" in options
    port = resolve_one_serial_device()
    wait_setup = "--wait-setup" in options
    if reset:
        confirmation = input("Type RESET to erase only device provisioning: ")
        if confirmation != "RESET":
            raise SystemExit("Reset cancelled")
        if wait_setup:
            wait_for_setup_mode(port)
        exchange(port, {"command": "reset"})
        print("Device provisioning was reset; learner data was not present on the device.")
        return

    bundle = load_bundle()
    if wifi_file is not None:
        ssid, password = read_wifi_file(wifi_file)
    else:
        ssid = getpass.getpass("Wi-Fi SSID (hidden): ")
        password = getpass.getpass("Wi-Fi password (hidden): ")
    if not 1 <= len(ssid.encode("utf-8")) <= 32:
        raise SystemExit("Wi-Fi SSID must be 1 to 32 UTF-8 bytes")
    if not 8 <= len(password.encode("utf-8")) <= 63:
        raise SystemExit("Wi-Fi password must be 8 to 63 UTF-8 bytes")
    mode = input("Device mode [touch/display_only] (touch): ").strip() or "touch"
    if mode not in {"touch", "display_only"}:
        raise SystemExit("Mode must be touch or display_only")
    payload = {
        "command": "provision",
        "wifi_ssid": ssid,
        "wifi_password": password,
        "gateway_host": bundle["gateway_host"],
        "gateway_port": bundle["gateway_port"],
        "client_id": bundle["client_id"],
        "device_token": bundle["device_token"],
        "ca_pem": bundle["ca_pem"],
        "mode": mode,
    }
    if wait_setup:
        wait_for_setup_mode(port)
    exchange(port, payload)
    if wifi_file is not None:
        wifi_file.unlink()
        print("Wi-Fi credential file deleted after use.")
    print("Provisioning accepted. Secrets were not printed or passed as arguments.")


if __name__ == "__main__":
    main()
