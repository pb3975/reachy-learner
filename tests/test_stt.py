from __future__ import annotations

import subprocess
import wave
from array import array
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from reachy_learning.config import Settings
from reachy_learning.speech.stt import (
    HailoWhisperSTT,
    NoSpeechDetected,
    SpeechToTextError,
    SpeechToTextPort,
    Transcript,
    WhisperCppSTT,
    _require_audible_wav,
)
from reachy_learning.web.app import create_app


class FakeNormalizer:
    def available(self) -> bool:
        return True

    def normalize(self, source: Path, destination: Path) -> None:
        destination.write_bytes(b"normalized-wav")


class FakeSTT(SpeechToTextPort):
    def status(self) -> dict[str, str | bool]:
        return {"backend": "fake", "available": True, "detail": "ready"}

    def transcribe(self, audio_path: Path) -> Transcript:
        assert audio_path.read_bytes() == b"recorded-audio"
        return Transcript(text="four", backend="fake", processing_seconds=0.01)


class FakeNoSpeechSTT(FakeSTT):
    def transcribe(self, audio_path: Path) -> Transcript:
        raise NoSpeechDetected("No speech was detected. Please try again.")


def test_silence_is_rejected_before_inference(tmp_path: Path) -> None:
    audio_path = tmp_path / "silence.wav"
    with wave.open(str(audio_path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16_000)
        audio.writeframes(array("h", [0] * 1_600).tobytes())

    with pytest.raises(SpeechToTextError, match="No speech was detected"):
        _require_audible_wav(audio_path)


def test_audible_signal_passes_pre_inference_gate(tmp_path: Path) -> None:
    audio_path = tmp_path / "speech.wav"
    with wave.open(str(audio_path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16_000)
        audio.writeframes(array("h", [1_000, -1_000] * 800).tobytes())

    _require_audible_wav(audio_path)


def test_whisper_cpp_adapter_requires_output_file(
    tmp_path: Path, monkeypatch,
) -> None:
    model = tmp_path / "model.bin"
    model.write_bytes(b"model")
    monkeypatch.setattr("reachy_learning.speech.stt.shutil.which", lambda _: "/usr/bin/tool")

    def fake_run(command, **kwargs):
        output_base = Path(command[command.index("--output-file") + 1])
        output_base.with_suffix(".txt").write_text("  four  ", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr("reachy_learning.speech.stt.subprocess.run", fake_run)
    adapter = WhisperCppSTT(
        model_path=model,
        normalizer=FakeNormalizer(),  # type: ignore[arg-type]
    )

    result = adapter.transcribe(tmp_path / "answer.webm")

    assert result.text == "four"
    assert result.backend == "whisper_cpp"


@pytest.mark.parametrize("caption", ["[BLANK_AUDIO]", "(dramatic music)"])
def test_whisper_cpp_rejects_non_speech_caption(
    tmp_path: Path, monkeypatch, caption: str,
) -> None:
    model = tmp_path / "model.bin"
    model.write_bytes(b"model")
    monkeypatch.setattr("reachy_learning.speech.stt.shutil.which", lambda _: "/usr/bin/tool")

    def fake_run(command, **kwargs):
        output_base = Path(command[command.index("--output-file") + 1])
        output_base.with_suffix(".txt").write_text(f"{caption}\n", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr("reachy_learning.speech.stt.subprocess.run", fake_run)
    adapter = WhisperCppSTT(
        model_path=model,
        normalizer=FakeNormalizer(),  # type: ignore[arg-type]
    )

    with pytest.raises(SpeechToTextError, match="No speech was detected"):
        adapter.transcribe(tmp_path / "answer.webm")


def test_hailo_adapter_targets_gen1_hailo8l(tmp_path: Path, monkeypatch) -> None:
    commands: list[list[str]] = []
    monkeypatch.setattr("reachy_learning.speech.stt.shutil.which", lambda _: "/usr/bin/python3")

    def fake_run(command, **kwargs):
        commands.append(command)
        if "-c" in command:
            return subprocess.CompletedProcess(command, 0, "", "")
        stdout = f"{'-' * 50}\nfour\n{'-' * 50}\n(0.2s)"
        return subprocess.CompletedProcess(command, 0, stdout, "")

    monkeypatch.setattr("reachy_learning.speech.stt.subprocess.run", fake_run)
    adapter = HailoWhisperSTT(
        normalizer=FakeNormalizer(),  # type: ignore[arg-type]
    )

    result = adapter.transcribe(tmp_path / "answer.webm")

    assert result.text == "four"
    assert result.backend == "hailo_whisper"
    transcription_command = commands[-1]
    assert transcription_command[transcription_command.index("--arch") + 1] == "hailo8l"
    assert transcription_command[transcription_command.index("--variant") + 1] == "base"


def test_hailo_adapter_rejects_punctuated_caption(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("reachy_learning.speech.stt.shutil.which", lambda _: "/usr/bin/python3")

    def fake_run(command, **kwargs):
        if "-c" in command:
            return subprocess.CompletedProcess(command, 0, "", "")
        stdout = f"{'-' * 50}\n(Bell).\n{'-' * 50}\n(0.2s)"
        return subprocess.CompletedProcess(command, 0, stdout, "")

    monkeypatch.setattr("reachy_learning.speech.stt.subprocess.run", fake_run)
    adapter = HailoWhisperSTT(normalizer=FakeNormalizer())  # type: ignore[arg-type]

    with pytest.raises(NoSpeechDetected, match="No speech was detected"):
        adapter.transcribe(tmp_path / "answer.webm")


def test_audio_upload_returns_unscored_transcript(tmp_path: Path) -> None:
    app = create_app(
        Settings(database_path=tmp_path / "stt.db"), speech_to_text=FakeSTT()
    )
    with TestClient(app) as client:
        status = client.get("/api/stt/status").json()
        response = client.post(
            "/api/stt/transcribe",
            files={"audio": ("answer.webm", b"recorded-audio", "audio/webm")},
        )

    assert status["available"] is True
    assert response.status_code == 200
    assert response.json() == {
        "text": "four",
        "backend": "fake",
        "language": "en",
        "processing_seconds": 0.01,
    }


def test_audio_upload_rejects_non_audio(tmp_path: Path) -> None:
    app = create_app(
        Settings(database_path=tmp_path / "stt.db"), speech_to_text=FakeSTT()
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/stt/transcribe",
            files={"audio": ("answer.txt", b"not-audio", "text/plain")},
        )

    assert response.status_code == 415


def test_audio_upload_reports_silence_as_retryable_input(tmp_path: Path) -> None:
    app = create_app(
        Settings(database_path=tmp_path / "stt.db"), speech_to_text=FakeNoSpeechSTT()
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/stt/transcribe",
            files={"audio": ("answer.webm", b"recorded-audio", "audio/webm")},
        )

    assert response.status_code == 422
    assert response.json()["detail"] == "No speech was detected. Please try again."
