"""Streaming speech boundary: normalized events, one gated session, no scoring."""
from __future__ import annotations

import base64
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from reachy_learning.audio.fakes import FakeAudioCapture
from reachy_learning.audio.ports import AudioTurnLock
from reachy_learning.config import Settings
from reachy_learning.display.gateway import create_device_gateway
from reachy_learning.speech.events import (
    FinalTranscript,
    PartialTranscript,
    SpeechEnded,
    SpeechError,
    SpeechEventType,
    SpeechStarted,
)
from reachy_learning.speech.mock_provider import DEFAULT_SCENARIO, SCENARIOS, MockSpeechProvider
from reachy_learning.speech.provider import (
    GATEWAY_BACKEND,
    MAX_AUDIO_CHUNK_BYTES,
    SpeechGateway,
    SpeechSessionState,
)
from reachy_learning.speech.reachy import ReachyMicrophone
from reachy_learning.speech.realtime import MAX_SPEECH_MESSAGE_BYTES, parse_speech_client_message
from reachy_learning.speech.spelling import normalize_for_confirmation
from reachy_learning.speech.stt import SpeechToTextPort, Transcript
from reachy_learning.web.app import create_app

import importlib.util

_gateway_tests = importlib.util.spec_from_file_location("test_device_gateway", Path(__file__).with_name("test_device_gateway.py"))
_gateway_module = importlib.util.module_from_spec(_gateway_tests)
assert _gateway_tests.loader is not None
_gateway_tests.loader.exec_module(_gateway_module)
gateway_settings = _gateway_module.gateway_settings


# ---- events ---------------------------------------------------------------


def test_events_validate_bounds_and_expose_normalized_dicts() -> None:
    partial = PartialTranscript(sequence=1, text="fo", speaker_id="child")
    assert partial.public_dict() == {"type": "partial_transcript", "sequence": 1, "text": "fo", "speaker_id": "child"}
    assert SpeechStarted(sequence=0).public_dict() == {"type": "speech_started", "sequence": 0, "speaker_id": None}
    assert SpeechEnded(sequence=2, speaker_id="parent").type is SpeechEventType.SPEECH_ENDED
    error = SpeechError(sequence=3, detail="Brief hiccup", recoverable=True)
    assert error.public_dict()["recoverable"] is True
    with pytest.raises(ValueError):
        FinalTranscript(sequence=1, text="")
    with pytest.raises(ValueError):
        FinalTranscript(sequence=1, text="x" * 321)
    with pytest.raises(ValueError):
        FinalTranscript(sequence=1, text=" padded ")
    with pytest.raises(ValueError):
        FinalTranscript(sequence=1, text="<b>bold</b>")
    with pytest.raises(ValueError):
        FinalTranscript(sequence=1, text="line\x00feed")
    with pytest.raises(ValueError):
        FinalTranscript(sequence=-1, text="four")
    with pytest.raises(ValueError):
        FinalTranscript(sequence=True, text="four")
    with pytest.raises(ValueError):
        FinalTranscript(sequence=1, text="four", speaker_id="has space")
    with pytest.raises(ValueError):
        FinalTranscript(sequence=1, text="four", speaker_id="x" * 33)
    with pytest.raises(ValueError):
        SpeechError(sequence=1, detail="")
    with pytest.raises(ValueError):
        SpeechError(sequence=1, detail="see https://example.invalid")
    with pytest.raises(ValueError):
        SpeechError(sequence=1, detail="x" * 161)
    with pytest.raises(ValueError):
        SpeechError(sequence=1, detail="oops", recoverable="yes")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        PartialTranscript(sequence=1, text="a", type=SpeechEventType.FINAL_TRANSCRIPT)


# ---- spelling normalizer --------------------------------------------------


@pytest.mark.parametrize(
    ("spoken", "expected"),
    [
        ("C, A, T", "CAT"),
        ("c... a... t", "CAT"),
        ("C A T", "CAT"),
        ("D, D, O, G", "DOG"),
        ("B, A, start over, S, U, N", "SUN"),
        ("C, A, um, T", "CAT"),
        ("four... um... five", "four five"),
        ("three, no wait, four", "four"),
        ("two, I mean, three", "three"),
        ("cat", "cat"),
        ("the cat", "the cat"),
        ("um", ""),
        ("", ""),
        ("[BLANK_AUDIO]", ""),
        ("(silence)", ""),
        ("no", ""),
    ],
)
def test_spelling_normalizer_is_deterministic(spoken: str, expected: str) -> None:
    assert normalize_for_confirmation(spoken) == expected
    assert normalize_for_confirmation(spoken) == normalize_for_confirmation(spoken)


def test_spelling_normalizer_is_bounded() -> None:
    with pytest.raises(ValueError):
        normalize_for_confirmation("x" * 321)
    assert len(normalize_for_confirmation(" ".join(f"w{index}" for index in range(70)))) <= 100


# ---- gateway with the mock provider ----------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def make_gateway(*, gated: bool = False, lock: AudioTurnLock | None = None, provider_factory=None, clock: Clock | None = None, capture_busy=None, **limits):
    state = {"gated": gated}
    gateway = SpeechGateway(
        provider_factory or MockSpeechProvider,
        turn_lock=lock or AudioTurnLock(),
        input_gated=lambda: state["gated"],
        capture_busy=capture_busy or (lambda: False),
        clock=clock or Clock(),
        **limits,
    )
    return gateway, state


def run_scenario(gateway: SpeechGateway, fixture_id: str, chunks: int = 8) -> tuple[list[dict], Transcript | None]:
    session = gateway.open_session(fixture_id=fixture_id)
    events: list[dict] = []
    for _ in range(chunks):
        if not session.active:
            break
        gateway.send_audio(session.session_id, b"\x00\x01" * 8)
        events.extend(gateway.drain_events(session.session_id))
    if session.active:
        gateway.end_audio(session.session_id)
        events.extend(gateway.drain_events(session.session_id))
    return events, gateway.consume_proposal()


@pytest.mark.parametrize(
    ("fixture_id", "expected"),
    [
        ("four", "four"),
        ("hesitation", "four five"),
        ("spelling_cat", "CAT"),
        ("spelling_repeat", "DOG"),
        ("spelling_start_over", "SUN"),
        ("self_correction", "four"),
        ("parent_then_child", "five"),
        ("final_before_end", "two"),
        ("recoverable_error", "six"),
        ("yes", "yes"),
        ("no", "no"),
    ],
)
def test_mock_scenarios_propose_only_after_end_and_final(fixture_id: str, expected: str) -> None:
    gateway, _ = make_gateway()
    events, transcript = run_scenario(gateway, fixture_id)
    assert transcript is not None
    assert transcript.text == expected
    assert transcript.backend == GATEWAY_BACKEND
    assert transcript.language == "en"
    types = [event["type"] for event in events]
    assert types.index("speech_ended") > types.index("speech_started")
    assert "final_transcript" in types
    assert gateway.turn_lock.owner is None
    assert gateway.session is not None and gateway.session.state is SpeechSessionState.CLOSED
    # The proposal is single-use and provider-free.
    assert gateway.consume_proposal() is None
    assert "provider" not in json.dumps(transcript.as_dict()).lower()


def test_partials_and_unfinished_speech_never_propose() -> None:
    gateway, _ = make_gateway()
    events, transcript = run_scenario(gateway, "never_ends")
    assert transcript is None
    assert [event["type"] for event in events] == ["speech_started", "partial_transcript", "final_transcript"]
    assert gateway.session is not None and gateway.session.state is SpeechSessionState.CLOSED

    gateway, _ = make_gateway()
    session = gateway.open_session(fixture_id="spelling_cat")
    for _ in range(3):
        gateway.send_audio(session.session_id, b"\x00\x01")
    assert session.partials >= 1 and session.proposed is None
    assert gateway.public_state()["has_proposal"] is False


def test_parent_then_child_keeps_speaker_ids_and_proposes_the_last_segment() -> None:
    gateway, _ = make_gateway()
    events, transcript = run_scenario(gateway, "parent_then_child")
    speakers = [event.get("speaker_id") for event in events]
    assert "parent" in speakers and "child" in speakers
    assert transcript is not None and transcript.text == "five"
    assert gateway.snapshot()["session"]["speech_segments"] == 2


def test_silence_and_fatal_errors_never_propose_and_release_audio() -> None:
    gateway, _ = make_gateway()
    events, transcript = run_scenario(gateway, "silence")
    assert transcript is None
    assert gateway.session is not None
    assert gateway.session.last_error == "No speech was detected. Please try again."
    assert gateway.turn_lock.owner is None

    gateway, _ = make_gateway()
    session = gateway.open_session(fixture_id="fatal_error")
    gateway.send_audio(session.session_id, b"\x00")
    gateway.send_audio(session.session_id, b"\x00")
    assert session.state is SpeechSessionState.ERROR
    assert session.last_error == "Speech service unavailable"
    assert gateway.turn_lock.owner is None
    assert gateway.consume_proposal() is None
    with pytest.raises(RuntimeError, match="error"):
        gateway.send_audio(session.session_id, b"\x00")


def test_gateway_state_machine_and_at_most_one_session() -> None:
    gateway, _ = make_gateway()
    session = gateway.open_session(fixture_id="four")
    assert session.state is SpeechSessionState.OPEN
    assert gateway.turn_lock.owner == AudioTurnLock.MICROPHONE
    with pytest.raises(RuntimeError, match="already open"):
        gateway.open_session()
    gateway.send_audio(session.session_id, b"\x00")
    assert session.state is SpeechSessionState.LISTENING
    for _ in range(3):
        gateway.send_audio(session.session_id, b"\x00")
    assert session.state is SpeechSessionState.ENDED and session.proposed is not None
    gateway.end_audio(session.session_id)
    assert session.state is SpeechSessionState.PROPOSED
    assert gateway.turn_lock.owner is None
    with pytest.raises(RuntimeError, match="Unknown speech session"):
        gateway.send_audio("speech-nope", b"\x00")
    # A new session may open once the previous one has settled.
    second = gateway.open_session(fixture_id="four")
    assert second.session_id != session.session_id
    assert gateway.sessions_opened == 2
    gateway.cancel()
    assert second.state is SpeechSessionState.CANCELLED and gateway.turn_lock.owner is None
    assert gateway.consume_proposal() is None


def test_gating_refuses_and_cancels_sessions() -> None:
    gateway, state = make_gateway(gated=True)
    with pytest.raises(RuntimeError, match="gated"):
        gateway.open_session()
    assert gateway.turn_lock.owner is None
    state["gated"] = False
    session = gateway.open_session(fixture_id="four")
    state["gated"] = True
    with pytest.raises(RuntimeError, match="gated"):
        gateway.send_audio(session.session_id, b"\x00")
    assert session.state is SpeechSessionState.CANCELLED
    assert gateway.turn_lock.owner is None
    # A proposal that exists when speech starts again is discarded, never scored.
    state["gated"] = False
    _, transcript = run_scenario(gateway, "four", chunks=3)
    assert transcript is not None
    gateway2, state2 = make_gateway()
    session2 = gateway2.open_session(fixture_id="four")
    for _ in range(4):
        gateway2.send_audio(session2.session_id, b"\x00")
    assert session2.proposed is not None
    state2["gated"] = True
    assert gateway2.consume_proposal() is None


def test_turn_lock_contention_with_speaker_and_reachy_microphone(tmp_path: Path) -> None:
    lock = AudioTurnLock()
    assert lock.acquire(AudioTurnLock.SPEAKER)
    gateway, _ = make_gateway(lock=lock)
    with pytest.raises(RuntimeError, match="busy"):
        gateway.open_session()
    lock.release(AudioTurnLock.SPEAKER)
    microphone_holder: dict[str, ReachyMicrophone] = {}
    gateway, _ = make_gateway(lock=lock, capture_busy=lambda: microphone_holder["mic"].active)

    class QuietSTT(SpeechToTextPort):
        def status(self) -> dict[str, str | bool]:
            return {"backend": "quiet", "available": True, "detail": "ready"}

        def transcribe(self, audio_path: Path) -> Transcript:
            return Transcript(text="one", backend="quiet")

    microphone = ReachyMicrophone(
        capture=FakeAudioCapture(wait_for_stop=True),
        stt=QuietSTT(),
        turn_lock=lock,
        speaker_active=lambda: False,
        max_seconds=2.0,
    )
    microphone_holder["mic"] = microphone
    session = gateway.open_session(fixture_id="four")
    # Both share the microphone side of the lock: the gateway's session owns it.
    assert lock.owner == AudioTurnLock.MICROPHONE
    assert not lock.acquire(AudioTurnLock.SPEAKER)
    gateway.close_session(session.session_id)
    assert lock.owner is None
    microphone.start()
    with pytest.raises(RuntimeError, match="busy"):
        gateway.open_session()
    microphone.cancel()
    microphone.close()
    assert lock.owner is None


def test_bounds_chunk_size_count_and_session_timeout() -> None:
    clock = Clock()
    gateway, _ = make_gateway(clock=clock, max_chunks=3, max_session_seconds=5.0)
    session = gateway.open_session(fixture_id="never_ends")
    with pytest.raises(ValueError, match="non-empty"):
        gateway.send_audio(session.session_id, b"")
    with pytest.raises(ValueError, match="exceeds"):
        gateway.send_audio(session.session_id, b"\x00" * (MAX_AUDIO_CHUNK_BYTES + 1))
    for _ in range(3):
        gateway.send_audio(session.session_id, b"\x00" * 16)
    with pytest.raises(ValueError, match="limit"):
        gateway.send_audio(session.session_id, b"\x00")
    assert session.state is SpeechSessionState.ERROR and gateway.turn_lock.owner is None

    gateway, _ = make_gateway(clock=clock)
    session = gateway.open_session(fixture_id="never_ends")
    clock.now += 31.0
    assert gateway.active is False
    assert session.state is SpeechSessionState.ERROR and session.last_error == "Speech session timed out"
    assert gateway.turn_lock.owner is None
    with pytest.raises(ValueError):
        SpeechGateway(MockSpeechProvider, turn_lock=AudioTurnLock(), input_gated=lambda: False, max_chunks=0)


def test_provider_failures_are_bounded_and_named_only_in_diagnostics() -> None:
    gateway, _ = make_gateway(provider_factory=lambda: MockSpeechProvider(fail_connect=True))
    with pytest.raises(RuntimeError, match="could not start"):
        gateway.open_session()
    assert gateway.turn_lock.owner is None
    assert gateway.history[-1]["state"] == "error"

    gateway, _ = make_gateway(provider_factory=lambda: MockSpeechProvider(fail_send=True))
    session = gateway.open_session()
    with pytest.raises(RuntimeError, match="failed"):
        gateway.send_audio(session.session_id, b"\x00")
    assert session.state is SpeechSessionState.ERROR and gateway.turn_lock.owner is None

    with pytest.raises(ValueError, match="Unknown speech fixture"):
        MockSpeechProvider().connect(lambda event: None, fixture_id="not_a_fixture")
    assert DEFAULT_SCENARIO in SCENARIOS

    gateway, _ = make_gateway()
    run_scenario(gateway, "four")
    public = json.dumps(gateway.public_state()).lower()
    assert "mock" not in public and "provider" not in public and "fixture" not in public
    assert gateway.snapshot()["provider"]["provider"] == "mock"
    assert gateway.snapshot()["provider"]["events_emitted"] >= 4  # kept after the session closed


# ---- realtime WebSocket on the loopback app ---------------------------------


def app_settings(tmp_path: Path, **overrides) -> Settings:
    values = {"database_path": tmp_path / "speech.db", "speech_provider": "mock"}
    values.update(overrides)
    return Settings(**values)


def finish_presentation(client: TestClient, state: dict) -> dict:
    revision = state["presentation"]["active"]["revision"]
    for action in ("start", "complete"):
        response = client.post(
            "/api/presentation/ack?developer=true",
            json={"revision": revision, "action": action, "client_id": "speech-test-browser"},
        ).json()
    return response


def start_scored_question(client: TestClient) -> dict:
    started = client.post("/api/session/start?developer=true", json={"learner": "speech", "lesson_type": "math"}).json()
    assert started["state"] == "WAITING_FOR_ANSWER"
    return finish_presentation(client, started)


def chunk_message(size: int = 32) -> dict:
    return {"type": "audio_chunk", "audio": base64.b64encode(b"\x00\x01" * (size // 2)).decode("ascii")}


def collect(socket, *, until_state: set[str], limit: int = 64) -> tuple[list[dict], dict | None]:
    events: list[dict] = []
    session_message: dict | None = None
    for _ in range(limit):
        message = socket.receive_json()
        if message["type"] == "speech_event":
            events.append(message["event"])
        elif message["type"] == "session":
            session_message = message
            if message["state"] in until_state:
                return events, session_message
        elif message["type"] == "error":
            events.append(message)
            return events, session_message
    return events, session_message


def test_realtime_websocket_streams_normalized_events_into_confirmation(tmp_path: Path) -> None:
    app = create_app(app_settings(tmp_path))
    with TestClient(app) as client:
        assert client.get("/api/speech/status").json() == {"enabled": True, "active": False, "session": None, "has_proposal": False}
        start_scored_question(client)
        with client.websocket_connect("/api/speech/realtime") as socket:
            socket.send_json({"type": "start", "fixture_id": "spelling_cat"})
            opened = socket.receive_json()
            assert opened["type"] == "session" and opened["state"] == "open"
            for _ in range(5):
                socket.send_json(chunk_message())
            events, session_message = collect(socket, until_state={"ended", "proposed"})
            assert [event["type"] for event in events][:2] == ["speech_started", "partial_transcript"]
            assert any(event["type"] == "final_transcript" and event["text"] == "C, A, T" for event in events)
            socket.send_json({"type": "end"})
            _, final_state = collect(socket, until_state={"proposed", "closed"})
            assert final_state is not None and final_state["state"] == "proposed" and final_state["has_proposal"] is True
        status = client.get("/api/speech/status").json()
        assert status["has_proposal"] is True and status["active"] is False
        # Nothing was scored: the lesson is still waiting for an answer.
        state = client.get("/api/state?developer=true").json()
        assert state["state"] == "WAITING_FOR_ANSWER" and state["attempts"] == 0 and state["submitted_answer"] is None
        proposal = client.post("/api/speech/transcript").json()
        assert proposal["confirmation_required"] is True
        assert proposal["transcript"]["text"] == "CAT" and proposal["transcript"]["backend"] == GATEWAY_BACKEND
        assert "provider" not in json.dumps(proposal).lower() and "mock" not in json.dumps(proposal).lower()
        assert client.post("/api/speech/transcript").json()["transcript"] is None
        # The confirmed text goes through the ordinary deterministic answer path.
        answered = client.post("/api/answer?developer=true", json={"answer": proposal["transcript"]["text"]}).json()
        assert answered["attempts"] == 1 and answered["submitted_answer"] == "CAT"
        diagnostics = client.get("/api/device/diagnostics").json()["speech_gateway"]
        assert diagnostics["provider"]["provider"] == "mock" and diagnostics["sessions_opened"] == 1


def test_realtime_websocket_respects_presentation_gating_and_lock(tmp_path: Path) -> None:
    app = create_app(app_settings(tmp_path))
    with TestClient(app) as client:
        # No scored question yet.
        with client.websocket_connect("/api/speech/realtime") as socket:
            socket.send_json({"type": "start"})
            refusal = socket.receive_json()
            assert refusal["type"] == "error" and "scored question" in refusal["detail"]
        started = client.post("/api/session/start?developer=true", json={"learner": "speech", "lesson_type": "math"}).json()
        # Presentation is queued: input is gated.
        with client.websocket_connect("/api/speech/realtime") as socket:
            socket.send_json({"type": "start"})
            refusal = socket.receive_json()
            assert refusal["type"] == "error" and "gated" in refusal["detail"]
        finish_presentation(client, started)
        # Speaker holds the audio turn: the session is refused.
        app.state.audio_turn_lock.acquire(AudioTurnLock.SPEAKER)
        with client.websocket_connect("/api/speech/realtime") as socket:
            socket.send_json({"type": "start"})
            refusal = socket.receive_json()
            assert refusal["type"] == "error" and "busy" in refusal["detail"]
        app.state.audio_turn_lock.release(AudioTurnLock.SPEAKER)
        # Speech that starts mid-session cancels the capture and discards proposals.
        with client.websocket_connect("/api/speech/realtime") as socket:
            socket.send_json({"type": "start", "fixture_id": "four"})
            assert socket.receive_json()["state"] == "open"
            for _ in range(4):
                socket.send_json(chunk_message())
            collect(socket, until_state={"ended"})
            repeated = client.post("/api/control/repeat?developer=true").json()
            assert repeated["presentation"]["active"]["lifecycle"] == "queued"
            events, session_message = collect(socket, until_state={"cancelled"})
            assert session_message is not None and session_message["state"] == "cancelled"
        response = client.post("/api/speech/transcript").json()
        assert response["transcript"] is None and response["confirmation_required"] is False
        assert app.state.audio_turn_lock.owner is None


def test_realtime_websocket_enforces_bounds_and_single_session(tmp_path: Path) -> None:
    app = create_app(app_settings(tmp_path))
    with TestClient(app) as client:
        start_scored_question(client)
        with client.websocket_connect("/api/speech/realtime") as socket:
            socket.send_json({"type": "start", "fixture_id": "never_ends"})
            assert socket.receive_json()["state"] == "open"
            oversized = base64.b64encode(b"\x00" * (MAX_AUDIO_CHUNK_BYTES + 3)).decode("ascii")
            socket.send_json({"type": "audio_chunk", "audio": oversized})
            rejected = socket.receive_json()
            assert rejected["type"] == "error" and "Invalid audio_chunk" in rejected["detail"]
        with client.websocket_connect("/api/speech/realtime") as socket:
            socket.send_json({"type": "start", "fixture_id": "never_ends"})
            assert socket.receive_json()["state"] == "open"
            socket.send_json({"type": "audio_chunk", "audio": "!!!!"})
            assert socket.receive_json()["type"] == "error"
        with client.websocket_connect("/api/speech/realtime") as socket:
            socket.send_json({"type": "start", "fixture_id": "never_ends"})
            assert socket.receive_json()["state"] == "open"
            socket.send_json({"type": "start"})
            assert "start may only be sent once" in socket.receive_json()["detail"]
        with client.websocket_connect("/api/speech/realtime") as socket:
            socket.send_json({"type": "start", "fixture_id": "never_ends", "extra": 1})
            assert socket.receive_json()["type"] == "error"
        with client.websocket_connect("/api/speech/realtime") as socket:
            socket.send_text("x" * (MAX_SPEECH_MESSAGE_BYTES + 1))
            assert "exceeds" in socket.receive_json()["detail"]
        # Two clients cannot hold sessions at once.
        with client.websocket_connect("/api/speech/realtime") as first:
            first.send_json({"type": "start", "fixture_id": "never_ends"})
            assert first.receive_json()["state"] == "open"
            with client.websocket_connect("/api/speech/realtime") as second:
                second.send_json({"type": "start", "fixture_id": "never_ends"})
                refusal = second.receive_json()
                assert refusal["type"] == "error" and "already open" in refusal["detail"]
            first.send_json({"type": "cancel"})
            _, cancelled = collect(first, until_state={"cancelled"})
            assert cancelled is not None
        assert app.state.audio_turn_lock.owner is None
        assert client.get("/api/speech/status").json()["active"] is False
        # Chunk count limit closes the session with a bounded error.
        gateway = app.state.speech_gateway
        gateway.max_chunks = 2
        with client.websocket_connect("/api/speech/realtime") as socket:
            socket.send_json({"type": "start", "fixture_id": "never_ends"})
            assert socket.receive_json()["state"] == "open"
            for _ in range(3):
                socket.send_json(chunk_message())
            events, session_message = collect(socket, until_state={"error"})
            assert any(item.get("type") == "error" and "limit" in item["detail"] for item in events) or (
                session_message is not None and session_message["state"] == "error"
            )
        assert app.state.audio_turn_lock.owner is None


def test_parse_speech_client_message_is_strict() -> None:
    assert parse_speech_client_message('{"type":"end"}').type == "end"
    for raw in ('{"type":"nope"}', "[]", "not json", '{"type":"start","fixture_id":"Bad Id"}', '{"type":"audio_chunk","audio":""}'):
        with pytest.raises(ValueError):
            parse_speech_client_message(raw)


def test_realtime_is_absent_from_the_physical_gateway_and_disabled_by_default(tmp_path: Path) -> None:
    settings, _, _ = gateway_settings(tmp_path / "gateway")
    app = create_app(settings)
    gateway = create_device_gateway(settings, app.state.device_transport)
    assert sorted(route.path for route in gateway.routes) == ["/health", "/ws/device"]
    assert app.state.speech_gateway is None
    with TestClient(app) as client:
        assert client.get("/api/speech/status").status_code == 409
        assert client.post("/api/speech/transcript").status_code == 409
        with client.websocket_connect("/api/speech/realtime") as socket:
            refusal = socket.receive_json()
            assert refusal["type"] == "error" and refusal["code"] == "speech_unavailable"
    with pytest.raises(ValueError, match="speech_provider"):
        Settings(database_path=tmp_path / "x.db", speech_provider="cloud")


def test_no_provider_specific_field_reaches_lesson_state_dashboards_or_exports(tmp_path: Path) -> None:
    app = create_app(app_settings(tmp_path))
    with TestClient(app) as client:
        start_scored_question(client)
        with client.websocket_connect("/api/speech/realtime") as socket:
            socket.send_json({"type": "start", "fixture_id": "parent_then_child"})
            assert socket.receive_json()["state"] == "open"
            for _ in range(7):
                socket.send_json(chunk_message())
            collect(socket, until_state={"ended"})
            socket.send_json({"type": "end"})
            collect(socket, until_state={"proposed", "closed"})
        proposal = client.post("/api/speech/transcript").json()
        assert proposal["transcript"]["text"] == "five"
        client.post("/api/answer", json={"answer": proposal["transcript"]["text"]})
        forbidden = ("mock", "provider", "fixture", "speaker_id", "parent_then_child", "speech-")
        state = json.dumps(client.get("/api/state?developer=true").json()).lower()
        for token in forbidden:
            assert token not in state, token
        profile = client.get("/api/parent/profiles").json()["active_profile_id"]
        dashboard = json.dumps(client.get(f"/api/parent/learners/{profile}/dashboard").json()).lower()
        for token in forbidden:
            assert token not in dashboard, token
        client.post("/api/session/stop")
        archive = client.get(f"/api/parent/learners/{profile}/export")
        assert archive.status_code == 200
        with ZipFile(BytesIO(archive.content)) as bundle:
            for name in bundle.namelist():
                content = bundle.read(name).decode("utf-8", errors="ignore").lower()
                for token in forbidden:
                    assert token not in content, (name, token)


def test_realtime_websocket_accepts_same_origin_page_behind_the_tailnet_proxy(tmp_path: Path) -> None:
    app = create_app(app_settings(tmp_path))
    served = "buddy.example-tailnet.ts.net"
    with TestClient(app) as client:
        for headers in (
            {"origin": f"https://{served}", "host": served},
            {"origin": f"https://{served}", "host": "127.0.0.1:8042", "x-forwarded-host": served},
        ):
            with client.websocket_connect("/api/speech/realtime", headers=headers) as socket:
                socket.send_json({"type": "start"})
                reply = socket.receive_json()
                assert reply["type"] == "error" and "scored question" in reply["detail"], headers
        for headers in (
            {"origin": "https://evil.example", "host": served},
            {"origin": "https://evil.example", "host": "127.0.0.1:8042", "x-forwarded-host": served},
        ):
            with client.websocket_connect("/api/speech/realtime", headers=headers) as socket:
                reply = socket.receive_json()
                assert reply["code"] == "speech_unavailable", headers
