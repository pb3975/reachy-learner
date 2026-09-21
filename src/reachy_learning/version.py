from __future__ import annotations

from pathlib import Path
import re
import subprocess

_MARKER = Path(__file__).with_name("DEPLOYED_REVISION")
_HEX = re.compile(r"^[0-9a-f]{40}$")


def deployment_revision() -> str:
    """Return the source commit for health metadata without any credential.

    A `git archive` snapshot substitutes the marker through `export-subst`; a
    working checkout falls back to the local Git HEAD; anything else is
    reported as unknown rather than guessed.
    """
    try:
        candidate = _MARKER.read_text(encoding="utf-8").strip()
    except OSError:
        candidate = ""
    if _HEX.fullmatch(candidate):
        return candidate
    try:
        result = subprocess.run(
            ["git", "-C", str(_MARKER.parent), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    head = result.stdout.strip()
    return head if result.returncode == 0 and _HEX.fullmatch(head) else "unknown"
