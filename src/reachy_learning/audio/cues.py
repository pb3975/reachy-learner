"""Small friendly sound cues played by the Reachy speaker around named behaviors.

A cue is a short (at most 1.5 s) mono PCM clip keyed by name. The default
implementation is silent. The cached implementation reads clips from the
`cues` directory beside the voice caches; the speaker prepends the cue for the
event's named behavior to the spoken clip, so a cue never overlaps speech and
needs no extra playback or lock. Clips are generated once by
`scripts/build_voice_cache.py --cues` as procedural tones; nothing is
downloaded.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
import json
import math
from pathlib import Path
import re
import struct
from typing import Any

from reachy_learning.robot.behaviors import RobotBehavior

from .cache import resample_pcm16
from .ports import AudioClip


CUE_NAMES = ("notice", "success", "encourage", "celebrate", "goodbye")
MAX_CUE_SECONDS = 1.5
CUE_GAP_MS = 120
BEHAVIOR_CUES: dict[RobotBehavior, str] = {
    RobotBehavior.NOTICE: "notice",
    RobotBehavior.SUCCESS: "success",
    RobotBehavior.ENCOURAGE: "encourage",
    RobotBehavior.CELEBRATE: "celebrate",
    RobotBehavior.GOODBYE: "goodbye",
}
_NAME = re.compile(r"^[a-z]{1,16}$")


class SoundCuePort(ABC):
    @abstractmethod
    def cue_for(self, behavior: RobotBehavior) -> AudioClip | None:
        """Return the bounded cue clip for a behavior, or None for silence."""
        raise NotImplementedError

    def names(self) -> list[str]:
        return []

    def describe(self) -> dict[str, Any]:
        return {"cues": "silent"}


class SilentSoundCues(SoundCuePort):
    def cue_for(self, behavior: RobotBehavior) -> AudioClip | None:
        return None


class CachedSoundCues(SoundCuePort):
    """Cue clips from `<directory>/index.json` plus raw mono S16LE files."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        index_path = self.directory / "index.json"
        if not index_path.is_file():
            raise ValueError("Sound cue index is missing")
        index = json.loads(index_path.read_text(encoding="utf-8"))
        if not isinstance(index, dict) or index.get("version") != 1:
            raise ValueError("Unsupported sound cue index")
        rate = index.get("sample_rate")
        if isinstance(rate, bool) or not isinstance(rate, int) or not 8_000 <= rate <= 48_000:
            raise ValueError("Sound cue sample rate is out of range")
        self.sample_rate = rate
        self._clips: dict[str, AudioClip] = {}
        cues = index.get("cues")
        if not isinstance(cues, dict) or len(cues) > 16:
            raise ValueError("Sound cue table is invalid")
        for name, file in cues.items():
            if not _NAME.fullmatch(str(name)) or not re.fullmatch(r"[a-z]{1,16}\.pcm", str(file)):
                raise ValueError("Sound cue entry is invalid")
            pcm = (self.directory / str(file)).read_bytes()
            clip = AudioClip(sample_rate=rate, channels=1, pcm=pcm)
            if clip.duration_seconds > MAX_CUE_SECONDS:
                raise ValueError(f"Sound cue {name} exceeds {MAX_CUE_SECONDS:g} seconds")
            self._clips[str(name)] = clip

    def cue_for(self, behavior: RobotBehavior) -> AudioClip | None:
        name = BEHAVIOR_CUES.get(behavior)
        return self._clips.get(name) if name else None

    def clip(self, name: str) -> AudioClip | None:
        return self._clips.get(name)

    def names(self) -> list[str]:
        return sorted(self._clips)

    def describe(self) -> dict[str, Any]:
        return {"cues": "cached", "names": self.names(), "sample_rate": self.sample_rate}


def prepend_cue(cue: AudioClip, speech: AudioClip, *, gap_ms: int = CUE_GAP_MS) -> AudioClip:
    """Cue, a short gap, then the spoken clip, all at the speech clip's rate and channel count."""
    pcm = resample_pcm16(cue.pcm, cue.sample_rate, speech.sample_rate)
    if speech.channels == 2:
        pcm = b"".join(pcm[index:index + 2] * 2 for index in range(0, len(pcm), 2))
    gap = bytes(int(speech.sample_rate * gap_ms / 1000) * 2 * speech.channels)
    return AudioClip(sample_rate=speech.sample_rate, channels=speech.channels, pcm=pcm + gap + speech.pcm)


# ---- procedural generation (laptop side) ----------------------------------------

_CUE_SCORES: dict[str, list[tuple[float, float]]] = {
    # (frequency Hz, seconds) sequences; gentle, short, and clearly different.
    "notice": [(659.25, 0.12)],
    "success": [(523.25, 0.14), (659.25, 0.20)],
    "encourage": [(392.0, 0.22)],
    "celebrate": [(523.25, 0.12), (659.25, 0.12), (783.99, 0.12), (1046.5, 0.24)],
    "goodbye": [(659.25, 0.16), (523.25, 0.24)],
}


def render_cue(name: str, sample_rate: int = 22_050) -> bytes:
    """Deterministic soft sine tones with a short attack/decay envelope."""
    notes = _CUE_SCORES[name]
    frames: list[int] = []
    for frequency, seconds in notes:
        count = int(sample_rate * seconds)
        attack = max(1, int(sample_rate * 0.012))
        for index in range(count):
            envelope = min(1.0, index / attack, (count - index) / (count * 0.45))
            value = 0.35 * envelope * math.sin(2 * math.pi * frequency * index / sample_rate)
            value += 0.08 * envelope * math.sin(2 * math.pi * frequency * 2 * index / sample_rate)
            frames.append(int(max(-1.0, min(1.0, value)) * 32767))
        frames.extend([0] * int(sample_rate * 0.02))
    return struct.pack(f"<{len(frames)}h", *frames)


def write_cue_directory(directory: Path, sample_rate: int = 22_050) -> Path:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    cues: dict[str, str] = {}
    for name in CUE_NAMES:
        (directory / f"{name}.pcm").write_bytes(render_cue(name, sample_rate))
        cues[name] = f"{name}.pcm"
    (directory / "index.json").write_text(
        json.dumps({"version": 1, "sample_rate": sample_rate, "engine": "procedural", "cues": cues}, indent=1),
        encoding="utf-8",
    )
    return directory
