from __future__ import annotations

from pathlib import Path
from typing import Any

from .ports import MAX_TTS_TEXT, AudioClip, TextToSpeechError, TextToSpeechPort


class PiperTextToSpeech(TextToSpeechPort):
    """Offline Piper synthesis of the child-friendly profile through a local voice.

    The voice model is a reviewed local ONNX file; nothing is downloaded at
    runtime and no text leaves the machine. Rate maps to Piper's length scale
    (slower speech is a longer scale) and volume maps directly; browser pitch
    has no Piper equivalent and is documented as unsupported.
    """

    def __init__(
        self,
        *,
        voice_path: Path,
        rate: float = 0.82,
        volume: float = 1.0,
        speaker_id: int | None = None,
    ) -> None:
        if not voice_path.is_file():
            raise TextToSpeechError(f"Piper voice model is missing: {voice_path.name}")
        if not voice_path.with_name(voice_path.name + ".json").is_file():
            raise TextToSpeechError(f"Piper voice config is missing: {voice_path.name}.json")
        if not 0.1 <= rate <= 2.0 or not 0.0 <= volume <= 1.0:
            raise TextToSpeechError("Piper rate/volume are outside the voice profile bounds")
        self.voice_path = voice_path
        self.length_scale = round(1.0 / rate, 3)
        self.volume = volume
        self.speaker_id = speaker_id
        self._voice: Any = None

    def _load(self) -> Any:
        if self._voice is None:
            try:
                from piper import PiperVoice
            except ImportError as exc:
                raise TextToSpeechError("Install the piper-tts package for Reachy speech output") from exc
            self._voice = PiperVoice.load(str(self.voice_path))
        return self._voice

    def warm_up(self) -> None:
        try:
            self._load()
        except TextToSpeechError:
            self._voice = None

    def synthesize(self, text: str) -> AudioClip:
        cleaned = text.strip()
        if not cleaned or len(cleaned) > MAX_TTS_TEXT:
            raise TextToSpeechError(f"Speech text must be 1-{MAX_TTS_TEXT} characters")
        voice = self._load()
        from piper import SynthesisConfig

        config = SynthesisConfig(
            length_scale=self.length_scale,
            volume=self.volume,
            speaker_id=self.speaker_id,
        )
        sample_rate: int | None = None
        channels = 1
        parts: list[bytes] = []
        for chunk in voice.synthesize(cleaned, config):
            if chunk.sample_width != 2:
                raise TextToSpeechError("Piper produced a non-16-bit chunk")
            sample_rate = int(chunk.sample_rate)
            channels = int(chunk.sample_channels)
            parts.append(bytes(chunk.audio_int16_bytes))
        if sample_rate is None or not parts:
            raise TextToSpeechError("Piper produced no audio")
        return AudioClip(sample_rate=sample_rate, channels=channels, pcm=b"".join(parts))

    def describe(self) -> dict[str, Any]:
        return {
            "engine": "piper",
            "voice": self.voice_path.stem,
            "length_scale": self.length_scale,
            "volume": self.volume,
            "speaker_id": self.speaker_id,
            "loaded": self._voice is not None,
        }
