from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from abc import ABC, abstractmethod
from array import array
from dataclasses import asdict, dataclass
from math import sqrt
from pathlib import Path


class SpeechToTextError(RuntimeError):
    pass


class NoSpeechDetected(SpeechToTextError):
    pass


NO_SPEECH_MARKERS = {
    "[blank_audio]",
    "[silence]",
    "[no speech]",
    "(silence)",
}


def _require_speech(text: str) -> str:
    cleaned = text.strip()
    caption_only = re.fullmatch(r"(?:\[[^\]]+\]|\([^)]*\))[.!?]*", cleaned) is not None
    if not cleaned or cleaned.casefold() in NO_SPEECH_MARKERS or caption_only:
        raise NoSpeechDetected("No speech was detected. Please try again.")
    return cleaned


def _require_audible_wav(audio_path: Path, minimum_rms: float = 100.0) -> None:
    try:
        with wave.open(str(audio_path), "rb") as audio:
            samples = array("h", audio.readframes(audio.getnframes()))
    except (EOFError, wave.Error) as error:
        raise SpeechToTextError("Could not inspect normalized microphone audio.") from error
    if sys.byteorder == "big":
        samples.byteswap()
    rms = sqrt(sum(sample * sample for sample in samples) / len(samples)) if samples else 0.0
    if rms < minimum_rms:
        raise NoSpeechDetected("No speech was detected. Please try again.")


@dataclass(frozen=True, slots=True)
class Transcript:
    text: str
    backend: str
    language: str = "en"
    processing_seconds: float = 0.0

    def as_dict(self) -> dict[str, str | float]:
        return asdict(self)


class SpeechToTextPort(ABC):
    @abstractmethod
    def status(self) -> dict[str, str | bool]:
        raise NotImplementedError

    @abstractmethod
    def transcribe(self, audio_path: Path) -> Transcript:
        raise NotImplementedError

    def transcribe_fixture(self, fixture_id: str, transcript: str | None = None) -> Transcript:
        """Optional deterministic, audio-free emulation boundary."""
        raise SpeechToTextError("This STT adapter does not accept deterministic fixtures")


class DisabledSTT(SpeechToTextPort):
    def status(self) -> dict[str, str | bool]:
        return {
            "backend": "disabled",
            "available": False,
            "detail": "Configure REACHY_BUDDY_STT to enable microphone transcription.",
        }

    def transcribe(self, audio_path: Path) -> Transcript:
        raise SpeechToTextError(str(self.status()["detail"]))


class FFmpegAudioNormalizer:
    def __init__(self, binary: str = "ffmpeg", max_seconds: int = 12) -> None:
        self.binary = binary
        self.max_seconds = max_seconds

    def available(self) -> bool:
        return shutil.which(self.binary) is not None

    def normalize(self, source: Path, destination: Path) -> None:
        if not self.available():
            raise SpeechToTextError(f"Audio converter not found: {self.binary}")
        result = subprocess.run(
            [
                self.binary,
                "-nostdin",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(source),
                "-t",
                str(self.max_seconds),
                "-ar",
                "16000",
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(destination),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if result.returncode != 0 or not destination.exists():
            detail = result.stderr.strip()[-500:] or "unknown conversion error"
            raise SpeechToTextError(f"Could not decode microphone audio: {detail}")
        _require_audible_wav(destination)


class WhisperCppSTT(SpeechToTextPort):
    def __init__(
        self,
        *,
        model_path: Path,
        binary: str = "whisper-cli",
        threads: int = 4,
        normalizer: FFmpegAudioNormalizer | None = None,
    ) -> None:
        self.model_path = model_path
        self.binary = binary
        self.threads = max(1, threads)
        self.normalizer = normalizer or FFmpegAudioNormalizer()

    def status(self) -> dict[str, str | bool]:
        missing: list[str] = []
        if shutil.which(self.binary) is None:
            missing.append(f"binary '{self.binary}'")
        if not self.model_path.is_file():
            missing.append(f"model '{self.model_path}'")
        if not self.normalizer.available():
            missing.append("ffmpeg")
        return {
            "backend": "whisper_cpp",
            "available": not missing,
            "detail": "ready" if not missing else "Missing " + ", ".join(missing),
        }

    def transcribe(self, audio_path: Path) -> Transcript:
        status = self.status()
        if not status["available"]:
            raise SpeechToTextError(str(status["detail"]))

        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="reachy-stt-") as directory:
            workdir = Path(directory)
            normalized = workdir / "audio.wav"
            output_base = workdir / "transcript"
            output_text = workdir / "transcript.txt"
            self.normalizer.normalize(audio_path, normalized)
            result = subprocess.run(
                [
                    self.binary,
                    "--model",
                    str(self.model_path),
                    "--file",
                    str(normalized),
                    "--threads",
                    str(self.threads),
                    "--language",
                    "en",
                    "--no-timestamps",
                    "--output-txt",
                    "--output-file",
                    str(output_base),
                    "--no-prints",
                ],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            # whisper-cli can return zero even when decoding fails, so require output.
            if result.returncode != 0 or not output_text.exists():
                detail = result.stderr.strip()[-500:] or "no transcript was produced"
                raise SpeechToTextError(f"Whisper transcription failed: {detail}")
            text = _require_speech(output_text.read_text(encoding="utf-8"))
        return Transcript(
            text=text,
            backend="whisper_cpp",
            processing_seconds=round(time.monotonic() - started, 3),
        )


class HailoWhisperSTT(SpeechToTextPort):
    """Adapter around Hailo's official H8/8L standalone Whisper CLI."""

    module = (
        "hailo_apps.python.standalone_apps.speech_recognition.speech_recognition"
    )

    def __init__(
        self,
        *,
        python_binary: str = "python3",
        arch: str = "hailo8l",
        variant: str = "base",
        normalizer: FFmpegAudioNormalizer | None = None,
    ) -> None:
        self.python_binary = python_binary
        self.arch = arch
        self.variant = variant
        self.normalizer = normalizer or FFmpegAudioNormalizer()

    def status(self) -> dict[str, str | bool]:
        python_path = shutil.which(self.python_binary)
        if python_path is None:
            return {
                "backend": "hailo_whisper",
                "available": False,
                "detail": f"Missing Python executable '{self.python_binary}'",
            }
        probe = subprocess.run(
            [python_path, "-c", f"import {self.module}"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        return {
            "backend": "hailo_whisper",
            "available": probe.returncode == 0 and self.normalizer.available(),
            "detail": "ready" if probe.returncode == 0 else "Hailo speech-recognition app is not installed",
        }

    def transcribe(self, audio_path: Path) -> Transcript:
        status = self.status()
        if not status["available"]:
            raise SpeechToTextError(str(status["detail"]))
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="reachy-hailo-stt-") as directory:
            normalized = Path(directory) / "audio.wav"
            self.normalizer.normalize(audio_path, normalized)
            result = subprocess.run(
                [
                    self.python_binary,
                    "-m",
                    self.module,
                    "--audio",
                    str(normalized),
                    "--arch",
                    self.arch,
                    "--variant",
                    self.variant,
                ],
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )
        if result.returncode != 0:
            detail = result.stderr.strip()[-500:] or "Hailo transcription failed"
            raise SpeechToTextError(detail)
        # The official CLI prints transcription between 50-character separators.
        matches = re.findall(r"-{50}\s*\n(.+?)\n-{50}", result.stdout, re.DOTALL)
        text = _require_speech(matches[-1] if matches else "")
        return Transcript(
            text=text,
            backend="hailo_whisper",
            processing_seconds=round(time.monotonic() - started, 3),
        )


def create_stt(settings: object) -> SpeechToTextPort:
    adapter = str(getattr(settings, "stt_adapter", "disabled"))
    if adapter == "whisper_cpp":
        return WhisperCppSTT(
            binary=str(getattr(settings, "whisper_binary")),
            model_path=Path(getattr(settings, "whisper_model_path")),
            threads=int(getattr(settings, "stt_threads")),
        )
    if adapter == "hailo":
        return HailoWhisperSTT(
            python_binary=str(getattr(settings, "hailo_python")),
            arch="hailo8l",
            variant="base",
        )
    return DisabledSTT()
