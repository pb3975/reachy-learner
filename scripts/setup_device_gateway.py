#!/usr/bin/env python3
"""Create a local CA, gateway certificate, and one hashed device credential.

The script accepts no secret command-line values. Private material is written
to REACHY_BUDDY_DEVICE_SECRETS_DIR when set (on the Pi this is a mode-0700
directory outside the checkout) and otherwise to the gitignored
.local/device-secrets directory of a development checkout.
"""

from __future__ import annotations

import hashlib
from ipaddress import IPv4Address, ip_address
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = Path(
    os.environ.get("REACHY_BUDDY_DEVICE_SECRETS_DIR") or ROOT / ".local" / "device-secrets"
).expanduser()


def validate_local_ipv4(raw: str) -> str:
    address = ip_address(raw.strip())
    private_ranges = (
        (IPv4Address("10.0.0.0"), IPv4Address("10.255.255.255")),
        (IPv4Address("172.16.0.0"), IPv4Address("172.31.255.255")),
        (IPv4Address("192.168.0.0"), IPv4Address("192.168.255.255")),
        (IPv4Address("100.64.0.0"), IPv4Address("100.127.255.255")),
    )
    if not isinstance(address, IPv4Address) or not any(
        lower <= address <= upper for lower, upper in private_ranges
    ):
        raise ValueError("Enter this host's explicit RFC1918 or RFC6598 IPv4 address")
    return str(address)


def run_openssl(*arguments: str) -> None:
    subprocess.run(
        ["openssl", *arguments],
        check=True,
        cwd=OUTPUT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def main() -> None:
    if shutil.which("openssl") is None:
        raise SystemExit("OpenSSL is required to create the local WSS identity")
    host = validate_local_ipv4(input("Gateway host private IPv4 address (this machine): "))
    port_raw = input("Device gateway port [8443]: ").strip() or "8443"
    port = int(port_raw)
    if not 1 <= port <= 65535:
        raise SystemExit("Port must be between 1 and 65535")
    if OUTPUT.exists() and any(OUTPUT.iterdir()):
        raise SystemExit(
            f"Refusing to overwrite existing device secrets in {OUTPUT}"
        )
    OUTPUT.mkdir(parents=True, mode=0o700, exist_ok=True)
    OUTPUT.chmod(0o700)

    run_openssl(
        "req", "-x509", "-newkey", "rsa:3072", "-nodes",
        "-keyout", "ca.key", "-out", "ca.crt", "-days", "3650",
        "-subj", "/CN=Reachy Learning Local Device CA",
    )
    run_openssl(
        "req", "-new", "-newkey", "rsa:2048", "-nodes",
        "-keyout", "gateway.key", "-out", "gateway.csr",
        "-subj", "/CN=reachy-device-gateway",
    )
    extensions = OUTPUT / "gateway.ext"
    extensions.write_text(
        "basicConstraints=CA:FALSE\n"
        "keyUsage=digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\n"
        f"subjectAltName=IP:{host}\n",
        encoding="utf-8",
    )
    run_openssl(
        "x509", "-req", "-in", "gateway.csr", "-CA", "ca.crt",
        "-CAkey", "ca.key", "-CAcreateserial", "-out", "gateway.crt",
        "-days", "825", "-sha256", "-extfile", "gateway.ext",
    )

    client_id = "rlb-" + secrets.token_hex(16)
    token = secrets.token_urlsafe(48)
    devices = {
        "version": 1,
        "devices": {
            client_id: hashlib.sha256(token.encode("utf-8")).hexdigest()
        },
    }
    provisioning = {
        "version": 1,
        "gateway_host": host,
        "gateway_port": port,
        "client_id": client_id,
        "device_token": token,
        "ca_pem": (OUTPUT / "ca.crt").read_text(encoding="utf-8"),
    }
    (OUTPUT / "devices.json").write_text(
        json.dumps(devices, indent=2) + "\n", encoding="utf-8"
    )
    (OUTPUT / "provisioning.json").write_text(
        json.dumps(provisioning, indent=2) + "\n", encoding="utf-8"
    )
    for path in OUTPUT.iterdir():
        path.chmod(0o600)
    print("Created the local WSS identity and one non-identifying device credential.")
    print(f"Private material remains under {OUTPUT} (directory 700, files 600).")
    print("Run scripts/provision_esp32.py after flashing the application firmware.")


if __name__ == "__main__":
    main()
