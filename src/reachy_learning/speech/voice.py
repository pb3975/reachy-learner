from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any


_PROFILE_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_LOCALE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")


@dataclass(frozen=True, slots=True)
class VoiceProfile:
    """Browser speech settings shared by configuration, API, and the renderer."""

    profile_id: str = "child-friendly-en-v1"
    locale: str = "en-US"
    preferred_voice_name: str | None = None
    rate: float = 0.82
    pitch: float = 1.05
    volume: float = 1.0

    def __post_init__(self) -> None:
        if not isinstance(self.profile_id, str) or not _PROFILE_ID.fullmatch(
            self.profile_id
        ):
            raise ValueError(
                "Voice profile ID must be 1-64 lowercase letters, numbers, dots, "
                "underscores, or hyphens"
            )
        if not isinstance(self.locale, str) or not _LOCALE.fullmatch(self.locale):
            raise ValueError("Voice locale must be a language tag such as en-US")
        if self.preferred_voice_name is not None:
            if not isinstance(self.preferred_voice_name, str):
                raise ValueError("Preferred browser voice name must be text")
            normalized_name = self.preferred_voice_name.strip()
            if len(normalized_name) > 200:
                raise ValueError("Preferred browser voice name is too long")
            object.__setattr__(
                self, "preferred_voice_name", normalized_name or None
            )
        self._validate_number("rate", self.rate, 0.1, 2.0)
        self._validate_number("pitch", self.pitch, 0.0, 2.0)
        self._validate_number("volume", self.volume, 0.0, 1.0)

    @staticmethod
    def _validate_number(name: str, value: float, minimum: float, maximum: float) -> None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"Voice {name} must be a number")
        if not minimum <= float(value) <= maximum:
            raise ValueError(
                f"Voice {name} must be between {minimum:g} and {maximum:g}"
            )

    def public_dict(self) -> dict[str, Any]:
        return {
            "id": self.profile_id,
            "locale": self.locale,
            "preferred_voice_name": self.preferred_voice_name,
            "rate": float(self.rate),
            "pitch": float(self.pitch),
            "volume": float(self.volume),
        }
