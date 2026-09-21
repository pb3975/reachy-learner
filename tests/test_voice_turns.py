"""Voice-first turn loop: auto-listen, nudges, echo/yes-no confirmation, tap parity, records."""
from __future__ import annotations

import importlib.util
from io import BytesIO
import json
from pathlib import Path
import time
from typing import Any
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from reachy_learning.audio.fakes import FakeAudioCapture, FakeAudioPlayback, FakeAudioStream, FakeTextToSpeech
from reachy_learning.config import Settings
from reachy_learning.speech.interpret import FakeInterpreter, Interpretation
from reachy_learning.speech.mock_provider import MockSpeechProvider
from reachy_learning.speech.turns import BUTTONS_STATUS, VoiceTurnController
from reachy_learning.web.app import AudioDevices, create_app

_stream_tests = importlib.util.spec_from_file_location("test_streamed_microphone", Path(__file__).with_name("test_streamed_microphone.py"))
_stream_module = importlib.util.module_from_spec(_stream_tests)
assert _stream_tests.loader is not None
_stream_tests.loader.exec_module(_stream_module)
NeverSTT = _stream_module.NeverSTT
wait_until = _stream_module.wait_until


class SequenceProvider:
    """Mock provider factory that plays one fixture per opened session, in order."""

    def __init__(self, fixtures: list[str]) -> None:
        self.fixtures = list(fixtures)
        self.opened: list[str] = []

    def __call__(self) -> MockSpeechProvider:
        fixture = self.fixtures.pop(0) if self.fixtures else "never_ends"
        self.opened.append(fixture)
        return _Fixture(fixture)


class _Fixture(MockSpeechProvider):
    def __init__(self, fixture: str) -> None:
        super().__init__()
        self._fixture = fixture

    def connect(self, on_event, *, fixture_id=None) -> None:
        super().connect(on_event, fixture_id=self._fixture)


def voice_settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_path": tmp_path / "voice.db",
        "speech_output_adapter": "reachy",
        "microphone_adapter": "reachy",
        "microphone_stt": "stream",
        "speech_provider": "mock",
        "tts_engine": "fake",
        "presentation_watchdog_seconds": 3.0,
        "microphone_max_seconds": 2.0,
        "auto_listen": "on",
        "voice_confirmation": "voice",
    }
    values.update(overrides)
    return Settings(**values)


def voice_app(tmp_path: Path, fixtures: list[str], *, interpreter=None, stream: FakeAudioStream | None = None, auto_complete: bool = True, **overrides: Any):
    playback = FakeAudioPlayback(auto_complete=auto_complete)
    stream = stream or FakeAudioStream(seconds=0.5, hold_after=True, realtime=False)
    provider = SequenceProvider(fixtures)
    app = create_app(
        voice_settings(tmp_path, **overrides),
        speech_to_text=NeverSTT(),
        audio=AudioDevices(tts=FakeTextToSpeech(), playback=playback, capture=FakeAudioCapture(), stream=stream),
        speech_provider_factory=provider,
        answer_interpreter=interpreter,
    )
    return app, provider, playback, stream


def advance(client: TestClient, playback: FakeAudioPlayback, predicate, timeout: float = 8.0) -> None:
    """Let Reachy's fake speaker finish each clip until the predicate holds; asserts stay deterministic."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        if playback.state == "playing":
            playback.finish()
        time.sleep(0.01)
    raise AssertionError("condition was not met in time")


def lifecycle(client: TestClient) -> str:
    return client.get("/api/state").json()["presentation"]["active"]["lifecycle"]


def event_kind(client: TestClient) -> str:
    return client.get("/api/state").json()["presentation"]["active"]["kind"]


def learner_id(client: TestClient, slug: str = "voice") -> int:
    profiles = client.get("/api/parent/profiles").json()["profiles"]
    return next(profile["id"] for profile in profiles if profile["slug"] == slug)


def attempts(client: TestClient) -> list[dict[str, Any]]:
    return client.get(f"/api/parent/learners/{learner_id(client)}/dashboard").json()["attempt_history"]


def start_math(client: TestClient) -> dict[str, Any]:
    return client.post("/api/session/start?developer=true", json={"learner": "voice", "lesson_type": "math"}).json()


def test_auto_listen_is_off_by_default_and_tap_mode_keeps_the_proposal_flow(tmp_path: Path) -> None:
    app, provider, _, _ = voice_app(tmp_path, ["four"], auto_listen="off", voice_confirmation="tap")
    with TestClient(app) as client:
        config = client.get("/api/child/config").json()["emulation"]
        assert config["auto_listen"] is False and config["voice_confirmation"] == "tap"
        start_math(client)
        wait_until(lambda: lifecycle(client) == "completed")
        time.sleep(0.3)
        assert provider.opened == []  # nothing listened by itself
        status = client.get("/api/microphone/status").json()
        assert status["state"] == "idle" and status["voice_turn"]["phase"] == "idle"
        # A manual turn behaves exactly as before: the proposal waits for a tap.
        assert client.post("/api/microphone/start").json()["state"] == "listening"
        wait_until(lambda: client.get("/api/microphone/status").json()["state"] == "ready")
        proposal = client.post("/api/microphone/transcript").json()
        assert proposal["transcript"]["text"] == "four" and proposal["confirmation_required"] is True
        assert client.get("/api/state?developer=true").json()["attempts"] == 0
        answered = client.post("/api/answer?developer=true", json={"answer": "four", "confirmation": "tap", "transcript": "four"}).json()
        assert answered["attempts"] == 1 and answered["last_attempt"]["confirmation"] == "tap"
        wait_until(lambda: lifecycle(client) == "completed")
        typed = client.post("/api/answer?developer=true", json={"answer": "2"}).json()
        assert typed["last_attempt"]["confirmation"] == "typed" and typed["last_attempt"]["transcript"] is None
        rows = attempts(client)
        assert [row["confirmation"] for row in rows] == ["typed", "tap"]
        assert rows[1]["transcript"] == "four" and rows[1]["interpreter_source"] is None
        assert client.post("/api/answer", json={"answer": "x", "confirmation": "voice_echo"}).status_code == 422


def test_auto_listen_with_tap_confirmation_starts_a_turn_and_leaves_the_proposal(tmp_path: Path) -> None:
    app, provider, _, _ = voice_app(tmp_path, ["four"], voice_confirmation="tap")
    with TestClient(app) as client:
        start_math(client)
        wait_until(lambda: lifecycle(client) == "completed")
        wait_until(lambda: client.get("/api/microphone/status").json()["state"] == "ready")
        assert provider.opened == ["four"]
        status = client.get("/api/microphone/status").json()
        assert status["voice_turn"]["phase"] == "proposed" and status["voice_turn"]["auto_listen"] is True
        assert client.get("/api/state?developer=true").json()["attempts"] == 0
        assert client.post("/api/microphone/transcript").json()["transcript"]["text"] == "four"


def test_voice_mode_echoes_a_confident_answer_and_submits_through_the_scorer(tmp_path: Path) -> None:
    app, provider, playback, _ = voice_app(tmp_path, ["four", "letter_b"], auto_complete=False)
    with TestClient(app) as client:
        started = start_math(client)
        expected = started["question"]["expected_answer"]
        advance(client, playback, lambda: event_kind(client) == "voice_echo")
        state = client.get("/api/state?developer=true").json()
        assert state["presentation"]["active"]["spoken_text"] == "I heard four!"
        assert state["attempts"] == 0  # nothing is scored until the echo has played
        frame = client.get("/api/device/frame").json()["frame"]
        assert frame["kind"] == "question" and frame["display_text"] == "I heard four!"
        status = client.get("/api/microphone/status").json()["voice_turn"]
        assert status["phase"] == "echoing" and status["text"] == "I heard four!" and status["candidate"] == "4"
        advance(client, playback, lambda: client.get("/api/state?developer=true").json()["attempts"] == 1)
        state = client.get("/api/state?developer=true").json()
        last = state["last_attempt"]
        assert last["submitted_answer"] == "4" and last["correct"] == (expected == "4")
        assert last["confirmation"] == "voice_echo" and last["interpreter_source"] == "rules"
        assert last["transcript"] == "four" and last["candidate"] == "4" and last["confidence"] >= 0.9
        # The next question auto-listens again with a fresh turn budget.
        advance(client, playback, lambda: len(provider.opened) == 2)
        rows = attempts(client)
        assert rows[0]["confirmation"] == "voice_echo" and rows[0]["interpreter_source"] == "rules"
        diagnostics = client.get("/api/device/diagnostics").json()["voice_turns"]
        assert diagnostics["answers_submitted"] == 1 and diagnostics["interpreter"]["interpreter"] == "rules_first"


def test_voice_mode_asks_when_unsure_and_yes_submits(tmp_path: Path) -> None:
    app, provider, playback, _ = voice_app(tmp_path, ["hesitation", "yes"], auto_complete=False)
    with TestClient(app) as client:
        start_math(client)
        advance(client, playback, lambda: event_kind(client) == "voice_confirm")
        assert client.get("/api/state").json()["presentation"]["active"]["spoken_text"] == "Did you say five?"
        assert client.get("/api/microphone/status").json()["voice_turn"]["phase"] == "asking_prompt"
        assert client.get("/api/microphone/status").json()["voice_turn"]["candidate"] == "5"
        advance(client, playback, lambda: client.get("/api/state?developer=true").json()["attempts"] == 1)
        last = client.get("/api/state?developer=true").json()["last_attempt"]
        assert last["submitted_answer"] == "5" and last["confirmation"] == "voice_yes"
        assert last["candidate"] == "5" and last["confidence"] < 0.8
        assert provider.opened[:2] == ["hesitation", "yes"]


def test_voice_mode_no_then_retry_and_a_new_answer_is_echoed(tmp_path: Path) -> None:
    app, provider, playback, _ = voice_app(tmp_path, ["hesitation", "no", "hesitation", "four"], auto_complete=False)
    with TestClient(app) as client:
        start_math(client)
        advance(client, playback, lambda: event_kind(client) == "voice_confirm")
        spoken = lambda: client.get("/api/state").json()["presentation"]["active"]["spoken_text"]  # noqa: E731
        advance(client, playback, lambda: spoken() == "Okay. Say it one more time.")
        assert client.get("/api/state?developer=true").json()["attempts"] == 0
        # After "no" Reachy listens again: unsure again -> asks -> the child says "four" (a different answer) -> echoed.
        advance(client, playback, lambda: spoken() == "I heard four!", timeout=12.0)
        advance(client, playback, lambda: client.get("/api/state?developer=true").json()["attempts"] == 1)
        last = client.get("/api/state?developer=true").json()["last_attempt"]
        assert last["submitted_answer"] == "4" and last["confirmation"] == "voice_echo"
        assert provider.opened[:4] == ["hesitation", "no", "hesitation", "four"]


def test_help_and_repeat_intents_call_the_existing_actions(tmp_path: Path) -> None:
    app, provider, playback, _ = voice_app(tmp_path, ["help_me", "say_it_again", "four"], auto_complete=False)
    with TestClient(app) as client:
        started = start_math(client)
        question_revision = started["lesson_event"]["revision"]
        advance(client, playback, lambda: event_kind(client) == "hint")
        state = client.get("/api/state?developer=true").json()
        assert state["hint_position"] == 1 and state["attempts"] == 0
        advance(client, playback, lambda: len(provider.opened) >= 3, timeout=10.0)
        log = [item["event"] for item in client.get("/api/state?developer=true").json()["event_log"]]
        assert "hint_requested" in log and "presentation_repeated" in log
        advance(client, playback, lambda: client.get("/api/state?developer=true").json()["attempts"] == 1)
        assert client.get("/api/state?developer=true").json()["last_attempt"]["submitted_answer"] == "4"
        assert client.get("/api/state").json()["presentation"]["active"]["revision"] > question_revision


def test_nothing_usable_nudges_once_then_leaves_the_buttons(tmp_path: Path) -> None:
    app, provider, playback, _ = voice_app(tmp_path, ["mumble", "silence", "four"], auto_complete=False)
    with TestClient(app) as client:
        start_math(client)
        advance(client, playback, lambda: event_kind(client) == "voice_nudge")
        assert client.get("/api/state").json()["presentation"]["active"]["spoken_text"] == "I didn't hear you. Say the number."
        advance(client, playback, lambda: client.get("/api/microphone/status").json()["voice_turn"]["phase"] == "done")
        status = client.get("/api/microphone/status").json()
        assert status["voice_turn"]["text"] == BUTTONS_STATUS
        assert provider.opened == ["mumble", "silence"]
        assert client.get("/api/state?developer=true").json()["attempts"] == 0
        # The buttons still work: a manual turn goes through the same voice flow.
        assert client.post("/api/microphone/start").json()["state"] == "listening"
        advance(client, playback, lambda: client.get("/api/state?developer=true").json()["attempts"] == 1)
        assert client.get("/api/state?developer=true").json()["last_attempt"]["confirmation"] == "voice_echo"
        # Typed answers always work.
        advance(client, playback, lambda: lifecycle(client) == "completed")
        client.post("/api/microphone/cancel")
        assert client.post("/api/answer?developer=true", json={"answer": "3"}).json()["attempts"] == 2


def test_auto_listen_never_starts_while_gated_degraded_or_without_a_scored_question(tmp_path: Path) -> None:
    app, provider, playback, stream = voice_app(tmp_path, ["four"], stream=FakeAudioStream(seconds=0.5, silent=True, hold_after=True))
    with TestClient(app) as client:
        # ASL cards never listen.
        client.post("/api/session/start?developer=true", json={"learner": "voice", "lesson_type": "asl"})
        wait_until(lambda: lifecycle(client) == "completed")
        time.sleep(0.3)
        assert provider.opened == []
        client.post("/api/session/stop?developer=true")
        wait_until(lambda: lifecycle(client) == "completed")
        # Two silent captures mark the microphone degraded: the loop stops and says so.
        app.state.reachy_microphone.consecutive_silent = 2
        start_math(client)
        wait_until(lambda: lifecycle(client) == "completed")
        time.sleep(0.3)
        assert provider.opened == []
        snapshot = client.get("/api/device/diagnostics").json()["voice_turns"]
        assert snapshot["skips"].get("microphone_degraded") == 1 and snapshot["phase"] == "done"
        # A "done" question never re-listens; the next question checks the audio board gate.
        app.state.reachy_microphone.consecutive_silent = 0
        controller: VoiceTurnController = app.state.voice_turns
        controller.audio_ready = lambda: False
        client.post("/api/control/repeat?developer=true")
        wait_until(lambda: lifecycle(client) == "completed")
        time.sleep(0.3)
        assert provider.opened == [] and controller.skips == {"microphone_degraded": 1}
        client.post("/api/answer?developer=true", json={"answer": "1"})
        wait_until(lambda: lifecycle(client) == "completed")
        time.sleep(0.3)
        assert provider.opened == [] and controller.skips.get("audio_board") == 1
        assert client.get("/api/microphone/status").json()["voice_turn"]["phase"] == "done"
        assert client.get("/api/device/diagnostics").json()["audio_turn"] == {"owner": None}


def test_lock_and_gating_under_auto_listen(tmp_path: Path) -> None:
    app, provider, _, stream = voice_app(tmp_path, ["never_ends", "four"], stream=FakeAudioStream(seconds=1.5, hold_after=True, realtime=True), microphone_max_seconds=3.0)
    with TestClient(app) as client:
        start_math(client)
        wait_until(lambda: client.get("/api/microphone/status").json()["state"] == "listening", timeout=6.0)
        assert client.get("/api/device/diagnostics").json()["audio_turn"] == {"owner": "microphone"}
        # The browser streaming path is refused while the auto turn holds the microphone side.
        with client.websocket_connect("/api/speech/realtime") as socket:
            socket.send_json({"type": "start"})
            assert "already open" in socket.receive_json()["detail"]
        # New speech cancels the auto turn and takes the speaker side.
        client.post("/api/presentation/control/repeat?developer=true")
        wait_until(lambda: client.get("/api/microphone/status").json()["state"] in {"cancelled", "listening"}, timeout=6.0)
        wait_until(lambda: lifecycle(client) == "completed", timeout=6.0)
        wait_until(lambda: client.get("/api/state?developer=true").json()["attempts"] == 1, timeout=10.0)
        # The next question opens its own turn; cancelling it releases the microphone side.
        client.post("/api/microphone/cancel")
        wait_until(lambda: client.get("/api/device/diagnostics").json()["audio_turn"] == {"owner": None}, timeout=6.0)


def test_model_source_is_recorded_and_no_vendor_reaches_state_dashboards_or_exports(tmp_path: Path) -> None:
    interpreter = FakeInterpreter([Interpretation("answer", "4", 0.9, "model")])
    app, _, _, _ = voice_app(tmp_path, ["mumble"], interpreter=interpreter)
    with TestClient(app) as client:
        start_math(client)
        wait_until(lambda: client.get("/api/state?developer=true").json()["attempts"] == 1, timeout=8.0)
        last = client.get("/api/state?developer=true").json()["last_attempt"]
        assert last["interpreter_source"] == "model" and last["transcript"] == "banana" and last["candidate"] == "4"
        # The shape depends on which math skill the session's shuffle asked first.
        assert interpreter.calls[0][0] == "banana" and interpreter.calls[0][1] in {"number_0_10", "number_0_20"}
        forbidden = ("muse", "meta", "spark", "mock", "provider", "fixture", "speech-")
        state = json.dumps(client.get("/api/state?developer=true").json()).lower()
        for token in forbidden:
            assert token not in state, token
        profile = learner_id(client)
        dashboard = client.get(f"/api/parent/learners/{profile}/dashboard").json()
        row = dashboard["attempt_history"][0]
        assert row["interpreter_source"] == "model" and row["confirmation"] == "voice_echo" and row["confidence"] == 0.9
        for token in forbidden:
            assert token not in json.dumps(dashboard).lower(), token
        client.post("/api/session/stop")
        archive = client.get(f"/api/parent/learners/{profile}/export")
        with ZipFile(BytesIO(archive.content)) as bundle:
            rows = bundle.read("attempts.csv").decode("utf-8").splitlines()
            assert rows[0].endswith("confirmation,transcript,candidate,confidence,interpreter_source")
            assert rows[1].endswith("voice_echo,banana,4,0.9,model")
            for name in bundle.namelist():
                content = bundle.read(name).decode("utf-8", errors="ignore").lower()
                for token in forbidden:
                    assert token not in content, (name, token)


def test_engine_voice_prompt_and_attempt_validation(tmp_path: Path) -> None:
    app, _, _, _ = voice_app(tmp_path, [], auto_listen="off", voice_confirmation="tap")
    engine = app.state.engine
    with TestClient(app) as client:
        start_math(client)
        wait_until(lambda: lifecycle(client) == "completed")
        with pytest.raises(ValueError, match="voice prompt"):
            engine.speak_voice_prompt("voice_song", "la")
        before = engine.session.lesson_event["revision"]
        engine.speak_voice_prompt("voice_echo", "I heard four!")
        assert engine.session.lesson_event["revision"] == before  # the question stays repeatable
        wait_until(lambda: lifecycle(client) == "completed")
        for kwargs in ({"confirmation": "shout"}, {"interpreter_source": "muse"}, {"confidence": 2.0}, {"transcript": "x" * 101}):
            with pytest.raises(ValueError):
                engine.submit_answer("4", **kwargs)
        engine.submit_answer("4", transcript="four", candidate="4", confidence=0.95, interpreter_source="rules", confirmation="voice_yes")
        assert engine.session.last_attempt["confirmation"] == "voice_yes"


def start_phonics(client: TestClient) -> dict[str, Any]:
    return client.post("/api/session/start?developer=true", json={"learner": "voice", "lesson_type": "phonics"}).json()


def test_spelling_letters_accumulate_across_turns_before_one_echo(tmp_path: Path) -> None:
    # Phonics cycles letter, letter sound, beginning sound, then CVC spelling: the first three are
    # answered by voice ("um it's bee"), then the recognizer ends a turn at every pause of the
    # spelled word, so C, A and T arrive one per turn.
    # Seed 654 puts the shuffled phonics cycle in exactly that order.
    app, provider, playback, _ = voice_app(tmp_path, ["letter_b", "letter_b", "letter_b", "letter_see", "letter_ay", "letter_tee"], auto_complete=False, random_seed=654)
    with TestClient(app) as client:
        start_phonics(client)
        advance(client, playback, lambda: client.get("/api/state?developer=true").json()["attempts"] == 3, timeout=20.0)
        state = client.get("/api/state?developer=true").json()
        assert state["question"]["skill"] == "cvc_spelling"
        expected = state["question"]["expected_answer"]
        spoken = lambda: client.get("/api/state").json()["presentation"]["active"]["spoken_text"]  # noqa: E731
        advance(client, playback, lambda: spoken() == "I heard C, A, T!", timeout=15.0)
        assert client.get("/api/state?developer=true").json()["attempts"] == 3  # partial letters were never submitted
        assert provider.opened == ["letter_b", "letter_b", "letter_b", "letter_see", "letter_ay", "letter_tee"]
        advance(client, playback, lambda: client.get("/api/state?developer=true").json()["attempts"] == 4)
        last = client.get("/api/state?developer=true").json()["last_attempt"]
        assert last["submitted_answer"] == "CAT" and last["correct"] == (expected == "CAT")
        assert last["transcript"] == "see A tee" and last["candidate"] == "CAT" and last["confirmation"] == "voice_echo"


def test_a_different_answer_while_asking_is_proposed_instead_of_nudged(tmp_path: Path) -> None:
    app, provider, playback, _ = voice_app(tmp_path, ["hesitation", "hesitation", "yes"], auto_complete=False)
    with TestClient(app) as client:
        start_math(client)
        spoken = lambda: client.get("/api/state").json()["presentation"]["active"]["spoken_text"]  # noqa: E731
        advance(client, playback, lambda: spoken() == "Did you say five?")
        # While asking, the child answers "four... um... five" again: same candidate counts as yes.
        advance(client, playback, lambda: client.get("/api/state?developer=true").json()["attempts"] == 1, timeout=12.0)
        assert client.get("/api/state?developer=true").json()["last_attempt"]["confirmation"] == "voice_yes"
        assert provider.opened[:2] == ["hesitation", "hesitation"]
