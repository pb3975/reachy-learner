"""Sentence-level pre-synthesized voice cache with an offline fallback engine.

Every spoken lesson line is a deterministic composition of a bounded set of
sentences ("Great job!", "Next question.", "How many stars are there?"). A
voice cache stores one PCM clip per sentence for one voice, built once on the
laptop by `scripts/build_voice_cache.py` from any engine (ElevenLabs today).
At lesson time `CachedTextToSpeech` splits the text into sentences, plays
cached clips joined by short pauses, and only synthesizes a sentence with the
offline fallback engine when it is missing; misses are counted for the
coverage report and never leave the machine.

The cache directory holds `index.json` and raw signed 16-bit little-endian
mono PCM files; it contains curriculum text only, never learner data.
"""
from __future__ import annotations

from array import array
from collections import deque
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

from .ports import MAX_TTS_TEXT, AudioClip, TextToSpeechError, TextToSpeechPort


INDEX_VERSION = 1
MAX_CLIPS = 20_000
MAX_CLIP_BYTES = 4 * 1024 * 1024
DEFAULT_PAUSE_MS = 180
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+")
_SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def split_sentences(text: str) -> list[str]:
    """Deterministic sentence split shared by the builder and the runtime."""
    cleaned = " ".join(text.split())
    if not cleaned:
        return []
    return [part.strip() for part in _SENTENCE_BOUNDARY.split(cleaned) if part.strip()]


def normalize_sentence(sentence: str) -> str:
    return " ".join(sentence.split())


def clip_key(voice: str, sentence: str) -> str:
    return hashlib.sha256(f"{voice}\n{normalize_sentence(sentence)}".encode("utf-8")).hexdigest()


def resample_pcm16(pcm: bytes, source_rate: int, target_rate: int) -> bytes:
    """Linear-interpolation resampler for short mono clips (pure Python)."""
    if source_rate == target_rate or not pcm:
        return pcm
    samples = array("h", pcm)
    if sys.byteorder == "big":
        samples.byteswap()
    count = len(samples)
    if count < 2:
        return pcm
    ratio = source_rate / target_rate
    output = array("h")
    position = 0.0
    while position < count - 1:
        index = int(position)
        fraction = position - index
        value = samples[index] * (1.0 - fraction) + samples[index + 1] * fraction
        output.append(max(-32768, min(32767, int(round(value)))))
        position += ratio
    if sys.byteorder == "big":
        output.byteswap()
    return output.tobytes()


class VoiceCache:
    """One voice's sentence clips on disk; read-mostly at lesson time."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.index_path = self.directory / "index.json"
        if not self.index_path.is_file():
            raise TextToSpeechError(f"Voice cache index is missing: {self.index_path.name}")
        try:
            index = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise TextToSpeechError("Voice cache index is not valid JSON") from exc
        if not isinstance(index, dict) or index.get("version") != INDEX_VERSION:
            raise TextToSpeechError("Unsupported voice cache index version")
        voice = str(index.get("voice", ""))
        if not _SLUG.fullmatch(voice):
            raise TextToSpeechError("Voice cache voice name must be a short slug")
        sample_rate = index.get("sample_rate")
        if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or not 8_000 <= sample_rate <= 48_000:
            raise TextToSpeechError("Voice cache sample rate is out of range")
        clips = index.get("clips")
        if not isinstance(clips, dict) or len(clips) > MAX_CLIPS:
            raise TextToSpeechError("Voice cache clip table is invalid")
        self.voice = voice
        self.sample_rate = int(sample_rate)
        self.engine = str(index.get("engine", "unknown"))[:40]
        self.model = str(index.get("model", ""))[:80]
        self.voice_settings: dict[str, Any] = dict(index.get("voice_settings") or {})
        self._clips: dict[str, dict[str, Any]] = {}
        for key, entry in clips.items():
            if not isinstance(entry, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(key)):
                raise TextToSpeechError("Voice cache clip entry is invalid")
            file = str(entry.get("file", ""))
            if not re.fullmatch(r"[0-9a-f]{2}/[0-9a-f]{64}\.pcm", file):
                raise TextToSpeechError("Voice cache clip path is invalid")
            self._clips[key] = {"file": file, "text": str(entry.get("text", ""))[:MAX_TTS_TEXT]}

    def __len__(self) -> int:
        return len(self._clips)

    def has(self, sentence: str) -> bool:
        return clip_key(self.voice, sentence) in self._clips

    def get(self, sentence: str) -> bytes | None:
        entry = self._clips.get(clip_key(self.voice, sentence))
        if entry is None:
            return None
        path = self.directory / entry["file"]
        try:
            size = path.stat().st_size
            if size == 0 or size > MAX_CLIP_BYTES or size % 2:
                return None
            return path.read_bytes()
        except OSError:
            return None

    def missing(self, sentences: list[str]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for sentence in sentences:
            normalized = normalize_sentence(sentence)
            if normalized and normalized not in seen and not self.has(normalized):
                seen.add(normalized)
                result.append(normalized)
        return result

    def sentences(self) -> list[str]:
        return sorted(entry["text"] for entry in self._clips.values())

    # ---- builder side --------------------------------------------------------
    @classmethod
    def create(cls, directory: Path, *, voice: str, sample_rate: int, engine: str, model: str = "", voice_settings: dict[str, Any] | None = None) -> "VoiceCache":
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        index_path = directory / "index.json"
        if not index_path.is_file():
            index_path.write_text(
                json.dumps(
                    {"version": INDEX_VERSION, "voice": voice, "sample_rate": sample_rate, "channels": 1, "engine": engine, "model": model, "voice_settings": voice_settings or {}, "clips": {}},
                    indent=1,
                ),
                encoding="utf-8",
            )
        return cls(directory)

    def put(self, sentence: str, pcm: bytes) -> str:
        normalized = normalize_sentence(sentence)
        if not normalized or len(normalized) > MAX_TTS_TEXT:
            raise ValueError("Cached sentence must be 1-320 characters")
        if not pcm or len(pcm) % 2 or len(pcm) > MAX_CLIP_BYTES:
            raise ValueError("Cached clip must be whole 16-bit frames up to 4 MiB")
        key = clip_key(self.voice, normalized)
        relative = f"{key[:2]}/{key}.pcm"
        path = self.directory / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(pcm)
        self._clips[key] = {"file": relative, "text": normalized}
        self._save()
        return key

    def _save(self) -> None:
        index = json.loads(self.index_path.read_text(encoding="utf-8"))
        index["clips"] = {key: dict(entry) for key, entry in self._clips.items()}
        self.index_path.write_text(json.dumps(index, indent=1, sort_keys=True), encoding="utf-8")


class CachedTextToSpeech(TextToSpeechPort):
    """Cached sentence clips first, offline fallback synthesis for anything else."""

    def __init__(self, cache: VoiceCache, fallback: TextToSpeechPort, *, pause_ms: int = DEFAULT_PAUSE_MS) -> None:
        if not 0 <= pause_ms <= 1000:
            raise ValueError("Sentence pause must be between 0 and 1000 ms")
        self.cache = cache
        self.fallback = fallback
        self.pause_ms = pause_ms
        self.hits = 0
        self.misses = 0
        self.recent_misses: deque[str] = deque(maxlen=32)

    def warm_up(self) -> None:
        self.fallback.warm_up()

    def synthesize(self, text: str) -> AudioClip:
        cleaned = text.strip()
        if not cleaned or len(cleaned) > MAX_TTS_TEXT:
            raise TextToSpeechError(f"Speech text must be 1-{MAX_TTS_TEXT} characters")
        sentences = split_sentences(cleaned)
        if not sentences:
            raise TextToSpeechError("Speech text has no sentences")
        pause = bytes(int(self.cache.sample_rate * self.pause_ms / 1000) * 2)
        parts: list[bytes] = []
        for sentence in sentences:
            pcm = self.cache.get(sentence)
            if pcm is None:
                self.misses += 1
                self.recent_misses.append(sentence)
                clip = self.fallback.synthesize(sentence)
                pcm = clip.pcm if clip.channels == 1 else _to_mono(clip.pcm)
                pcm = resample_pcm16(pcm, clip.sample_rate, self.cache.sample_rate)
            else:
                self.hits += 1
            if parts:
                parts.append(pause)
            parts.append(pcm)
        joined = b"".join(parts)
        if not joined:
            raise TextToSpeechError("Voice cache produced no audio")
        return AudioClip(sample_rate=self.cache.sample_rate, channels=1, pcm=joined)

    def describe(self) -> dict[str, Any]:
        return {
            "engine": "cached",
            "voice": self.cache.voice,
            "source_engine": self.cache.engine,
            "sample_rate": self.cache.sample_rate,
            "clips": len(self.cache),
            "hits": self.hits,
            "misses": self.misses,
            "recent_misses": list(self.recent_misses),
            "fallback": self.fallback.describe(),
        }


def _to_mono(stereo: bytes) -> bytes:
    samples = array("h", stereo)
    if sys.byteorder == "big":
        samples.byteswap()
    mono = array("h", ((samples[index] + samples[index + 1]) // 2 for index in range(0, len(samples) - 1, 2)))
    if sys.byteorder == "big":
        mono.byteswap()
    return mono.tobytes()


def pcm_to_wav(pcm: bytes, sample_rate: int) -> bytes:
    """Wrap mono 16-bit PCM in a WAV container for browser previews."""
    import io
    import wave

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(sample_rate)
        audio.writeframes(pcm)
    return buffer.getvalue()
