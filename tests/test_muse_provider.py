"""Muse provider against a local server that speaks the Meta realtime ASR protocol.

No network, no credentials: the fake server checks the handshake and audio
framing and replies with scripted events exactly as documented.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any

import pytest
from websockets.sync.server import serve

from reachy_learning.audio.ports import AudioTurnLock
from reachy_learning.config import Settings
from reachy_learning.speech.muse import MuseSpeechProvider, create_muse_provider_factory
from reachy_learning.speech.provider import SpeechGateway, SpeechSessionState


KEY = "test-only-muse-key-0123456789"


class FakeMuseServer:
    """Scripted Meta realtime ASR endpoint on a loopback port."""

    def __init__(self, *, script: list[dict[str, Any]] | None = None, reject: str | None = None, close_code: int | None = None) -> None:
        self.script = script or []
        self.reject = reject
        self.close_code = close_code
        self.handshakes: list[dict[str, Any]] = []
        self.audio_bytes = 0
        self.frames = 0
        self.saw_end_stream = False
        self._server = serve(self._handle, "127.0.0.1", 0)
        self.port = self._server.socket.getsockname()[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/v1/asr/realtime"

    def stop(self) -> None:
        self._server.shutdown()

    def _handle(self, connection: Any) -> None:
        assert "sessionId=rlb-" in connection.request.path
        if self.close_code:
            connection.close(code=self.close_code)
            return
        handshake = json.loads(connection.recv(timeout=5))
        self.handshakes.append(handshake)
        if self.reject:
            connection.send(json.dumps({"type": "error", "message": self.reject, "sessionId": "x"}))
            connection.close(code=1008)
            return
        connection.send(json.dumps({"sessionId": "server-session"}))
        pending = list(self.script)
        while True:
            try:
                frame = connection.recv(timeout=5)
            except TimeoutError:
                break
            if isinstance(frame, (bytes, bytearray)):
                self.frames += 1
                self.audio_bytes += len(frame)
                while pending and pending[0].get("after_bytes", 0) <= self.audio_bytes:
                    connection.send(json.dumps(pending.pop(0)["event"]))
                continue
            message = json.loads(frame)
            if message.get("type") == "endStream":
                self.saw_end_stream = True
                for item in pending:
                    connection.send(json.dumps(item["event"]))
                pending = []
                break
        connection.close(code=1000)


def scripted(*steps: tuple[int, dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"after_bytes": after, "event": event} for after, event in steps]


CHILD_FIVE = scripted(
    (32, {"type": "speechStart", "turnId": "t1", "audioProcessedMs": 100}),
    (64, {"type": "transcript", "transcript": "fi", "final": False, "turnId": "t1"}),
    (96, {"type": "transcript", "transcript": "five", "final": False, "turnId": "t1"}),
    (128, {"type": "speechEnd", "turnId": "t1"}),
    (128, {"type": "speechComplete", "turnId": "t1", "transcript": "five", "audioProcessedMs": 900}),
)


@pytest.fixture
def server():
    created: list[FakeMuseServer] = []

    def factory(**kwargs: Any) -> FakeMuseServer:
        instance = FakeMuseServer(**kwargs)
        created.append(instance)
        return instance

    yield factory
    for instance in created:
        instance.stop()


def wait_until(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not met in time")


def test_handshake_audio_framing_and_event_mapping(server) -> None:
    fake = server(script=CHILD_FIVE)
    events: list[Any] = []
    provider = MuseSpeechProvider(api_key=KEY, url=fake.url, mode="endpointing", connect_timeout=5)
    provider.connect(events.append)
    assert fake.handshakes[0] == {
        "authorization": {"accessToken": f"Bearer {KEY}"},
        "audioEncoding": "PCM_16KHZ",
        "model": "muse-voice-transcribe-1.0",
        "mode": "ENDPOINTING",
        "partialMode": "CUMULATIVE",
        "emitAudioProgress": False,
    }
    for _ in range(4):
        provider.send_audio(b"\x00\x01" * 16)
    wait_until(lambda: len(events) >= 5)
    provider.close()
    wait_until(lambda: fake.saw_end_stream)
    assert fake.frames == 4 and fake.audio_bytes == 128
    assert [event.type.value for event in events] == [
        "speech_started", "partial_transcript", "partial_transcript", "speech_ended", "final_transcript",
    ]
    assert events[-1].text == "five" and events[1].text == "fi"
    assert [event.sequence for event in events] == [1, 2, 3, 4, 5]
    described = json.dumps(provider.describe())
    assert KEY not in described and "Bearer" not in described
    assert provider.describe()["event_shapes"]["transcript"] == ["final", "transcript", "turnId", "type"]
    assert "five" not in described and "fi" not in provider.describe()["event_shapes"]
    assert provider.describe()["provider"] == "muse" and provider.describe()["connected"] is False


def test_diarization_labels_become_speaker_ids_and_finals_dedupe(server) -> None:
    script = scripted(
        (16, {"type": "speaker", "label": "A"}),
        (16, {"type": "speechStart", "turnId": "t1"}),
        (16, {"type": "transcript", "transcript": "say the number", "final": True, "turnId": "t1"}),
        (16, {"type": "speechComplete", "turnId": "t1", "transcript": "say the number"}),
        (16, {"type": "speechEnd", "turnId": "t1"}),
        (32, {"type": "speaker", "label": "B"}),
        (32, {"type": "speechStart", "turnId": "t2"}),
        (32, {"type": "speechEnd", "turnId": "t2"}),
        (32, {"type": "speechComplete", "turnId": "t2", "transcript": "five"}),
    )
    fake = server(script=script)
    events: list[Any] = []
    provider = MuseSpeechProvider(api_key=KEY, url=fake.url, mode="diarization")
    provider.connect(events.append)
    assert fake.handshakes[0]["mode"] == "DIARIZATION"
    provider.send_audio(b"\x00" * 16)
    provider.send_audio(b"\x00" * 16)
    wait_until(lambda: len(events) >= 6)
    provider.close()
    kinds = [(event.type.value, getattr(event, "speaker_id", None)) for event in events]
    assert kinds == [
        ("speech_started", "A"), ("final_transcript", "A"), ("speech_ended", "A"),
        ("speech_started", "B"), ("speech_ended", "B"), ("final_transcript", "B"),
    ]


def test_gateway_proposes_muse_transcript_after_end_and_final(server) -> None:
    fake = server(script=CHILD_FIVE)
    gateway = SpeechGateway(
        lambda: MuseSpeechProvider(api_key=KEY, url=fake.url),
        turn_lock=AudioTurnLock(),
        input_gated=lambda: False,
    )
    session = gateway.open_session()
    for _ in range(4):
        gateway.send_audio(session.session_id, b"\x00\x01" * 16)
    wait_until(lambda: session.proposed is not None)
    gateway.end_audio(session.session_id)
    assert session.state is SpeechSessionState.PROPOSED
    transcript = gateway.consume_proposal()
    assert transcript is not None and transcript.text == "five" and transcript.backend == "speech_gateway"
    snapshot = json.dumps(gateway.snapshot())
    assert KEY not in snapshot and "Bearer" not in snapshot
    assert gateway.snapshot()["provider"]["provider"] == "muse"
    assert "muse" not in json.dumps(gateway.public_state()).lower()


def test_rejected_handshake_and_server_errors_are_bounded_and_scrubbed(server) -> None:
    fake = server(reject=f"invalid token {KEY} at wss://api.meta.ai/v1")
    provider = MuseSpeechProvider(api_key=KEY, url=fake.url)
    with pytest.raises(RuntimeError) as excinfo:
        provider.connect(lambda event: None)
    assert "rejected" in str(excinfo.value)
    assert KEY not in str(excinfo.value) and "api.meta.ai" not in str(excinfo.value)

    busy = server(close_code=1013)
    with pytest.raises(RuntimeError, match="handshake failed"):
        MuseSpeechProvider(api_key=KEY, url=busy.url, connect_timeout=2).connect(lambda event: None)

    script = scripted((16, {"type": "error", "message": f"quota exceeded for Bearer {KEY}", "sessionId": "s"}))
    fake = server(script=script)
    events: list[Any] = []
    provider = MuseSpeechProvider(api_key=KEY, url=fake.url)
    provider.connect(events.append)
    provider.send_audio(b"\x00" * 16)
    wait_until(lambda: any(event.type.value == "error" for event in events))
    provider.close()
    error = next(event for event in events if event.type.value == "error")
    assert error.recoverable is False and KEY not in error.detail and "[redacted]" in error.detail
    assert len(error.detail) <= 160


def test_provider_validation_and_settings_fail_closed(tmp_path) -> None:
    with pytest.raises(ValueError, match="API key"):
        MuseSpeechProvider(api_key="")
    with pytest.raises(ValueError, match="API key"):
        MuseSpeechProvider(api_key="has space")
    with pytest.raises(ValueError, match="mode"):
        MuseSpeechProvider(api_key=KEY, mode="loud")
    with pytest.raises(ValueError, match="wss"):
        MuseSpeechProvider(api_key=KEY, url="http://api.meta.ai")
    with pytest.raises(ValueError, match="sample rate"):
        MuseSpeechProvider(api_key=KEY, sample_rate=8000)
    with pytest.raises(ValueError, match="MUSE_API_KEY"):
        Settings(database_path=tmp_path / "m.db", speech_provider="muse")
    with pytest.raises(ValueError, match="muse_mode"):
        Settings(database_path=tmp_path / "m.db", muse_mode="loud")
    with pytest.raises(ValueError, match="muse_url"):
        Settings(database_path=tmp_path / "m.db", muse_url="http://x")
    settings = Settings(database_path=tmp_path / "m.db", speech_provider="muse", muse_api_key=KEY)
    assert KEY not in repr(settings)
    factory = create_muse_provider_factory(settings)
    provider = factory()
    assert provider.name == "muse" and provider.mode == "endpointing"
    with pytest.raises(ValueError):
        create_muse_provider_factory(Settings(database_path=tmp_path / "n.db", muse_api_key=""))


def test_environment_selects_muse_only_with_a_key(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setenv("REACHY_BUDDY_DATABASE", str(tmp_path / "e.db"))
    monkeypatch.setenv("REACHY_BUDDY_SPEECH_PROVIDER", "muse")
    monkeypatch.delenv("REACHY_BUDDY_MUSE_API_KEY", raising=False)
    monkeypatch.delenv("MODEL_API_KEY", raising=False)
    with pytest.raises(ValueError, match="MUSE_API_KEY"):
        Settings.from_environment()
    monkeypatch.setenv("MODEL_API_KEY", KEY)
    monkeypatch.setenv("REACHY_BUDDY_MUSE_MODE", "diarization")
    settings = Settings.from_environment()
    assert settings.speech_provider == "muse" and settings.muse_mode == "diarization"
    assert settings.muse_api_key == KEY and KEY not in repr(settings)
