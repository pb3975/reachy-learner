"""Sound cues: silent by default, bounded, prepended to speech, previewable."""
from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import time
import wave

import pytest
from fastapi.testclient import TestClient

from reachy_learning.audio.cues import (
    BEHAVIOR_CUES,
    CUE_NAMES,
    MAX_CUE_SECONDS,
    CachedSoundCues,
    SilentSoundCues,
    prepend_cue,
    render_cue,
    write_cue_directory,
)
from reachy_learning.audio.fakes import FakeAudioCapture, FakeAudioPlayback, FakeTextToSpeech
from reachy_learning.audio.ports import AudioClip, AudioTurnLock
from reachy_learning.config import Settings
from reachy_learning.robot.behaviors import RobotBehavior
from reachy_learning.speech.reachy import ReachySpeaker, ReachySpeakerState
from reachy_learning.web.app import AudioDevices, create_app


def wait_until(predicate, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not met in time")


def test_procedural_cues_are_bounded_and_deterministic(tmp_path: Path) -> None:
    directory = write_cue_directory(tmp_path / "cues")
    cues = CachedSoundCues(directory)
    assert cues.names() == sorted(CUE_NAMES)
    for name in CUE_NAMES:
        clip = cues.clip(name)
        assert clip is not None and 0.1 <= clip.duration_seconds <= MAX_CUE_SECONDS
        assert render_cue(name) == render_cue(name)
    assert set(BEHAVIOR_CUES.values()) == set(CUE_NAMES)
    assert cues.cue_for(RobotBehavior.SUCCESS) is cues.clip("success")
    assert cues.cue_for(RobotBehavior.LISTEN) is None
    assert SilentSoundCues().cue_for(RobotBehavior.SUCCESS) is None
    index = json.loads((directory / "index.json").read_text())
    index["cues"]["long"] = "long.pcm"
    (directory / "long.pcm").write_bytes(bytes(int(22_050 * 1.6) * 2))
    (directory / "index.json").write_text(json.dumps(index))
    with pytest.raises(ValueError, match="exceeds"):
        CachedSoundCues(directory)
    with pytest.raises(ValueError, match="missing"):
        CachedSoundCues(tmp_path / "nothing")


def test_prepend_cue_resamples_and_keeps_speech_intact() -> None:
    cue = AudioClip(sample_rate=22_050, channels=1, pcm=b"\x01\x00" * 2205)  # 100 ms
    speech = AudioClip(sample_rate=16_000, channels=1, pcm=b"\x02\x00" * 1600)  # 100 ms
    combined = prepend_cue(cue, speech, gap_ms=100)
    assert combined.sample_rate == 16_000 and combined.channels == 1
    assert abs(combined.frames - (1600 + 1600 + 1600)) <= 2
    assert combined.pcm.endswith(speech.pcm)
    stereo = AudioClip(sample_rate=16_000, channels=2, pcm=b"\x02\x00\x02\x00" * 800)
    assert prepend_cue(cue, stereo, gap_ms=0).channels == 2


def test_speaker_prepends_cue_only_for_mapped_behaviors(tmp_path: Path) -> None:
    cues = CachedSoundCues(write_cue_directory(tmp_path / "cues"))
    playback = FakeAudioPlayback(auto_complete=False)
    speaker = ReachySpeaker(tts=FakeTextToSpeech(), playback=playback, turn_lock=AudioTurnLock(), cues=cues)
    speaker.on_transition = lambda revision, action, detail: {
        "accepted": speaker.presentation_transition(action, detail), "duplicate": False, "stale": False
    }
    try:
        speaker.speak("You got it! Great thinking!", revision=1, behavior=RobotBehavior.SUCCESS)
        wait_until(lambda: playback.state == "playing")
        with_cue = playback.clips[-1]
        assert with_cue.duration_seconds > cues.clip("success").duration_seconds
        assert speaker.cues_played == 1
        playback.finish()
        wait_until(lambda: speaker.state is ReachySpeakerState.COMPLETED)
        speaker.speak("How many stars are there?", revision=2, behavior=RobotBehavior.LISTEN)
        wait_until(lambda: playback.state == "playing")
        plain = playback.clips[-1]
        assert plain.duration_seconds < with_cue.duration_seconds and speaker.cues_played == 1
        playback.finish()
        wait_until(lambda: speaker.state is ReachySpeakerState.COMPLETED)
        speaker.speak("No behavior", revision=3)
        wait_until(lambda: playback.state == "playing")
        assert speaker.cues_played == 1
        assert speaker.snapshot()["cues"]["played"] == 1 and speaker.snapshot()["cues"]["cues"] == "cached"
        with pytest.raises(ValueError):
            speaker.speak("bad", revision=4, behavior="success")  # type: ignore[arg-type]
    finally:
        speaker.close()
    silent = ReachySpeaker(tts=FakeTextToSpeech(), playback=FakeAudioPlayback(), turn_lock=AudioTurnLock())
    assert silent.snapshot()["cues"] == {"cues": "silent", "played": 0}
    silent.close()


def test_settings_and_preview_endpoint(tmp_path: Path) -> None:
    root = tmp_path / "voices"
    with pytest.raises(ValueError, match="cues/index.json"):
        Settings(database_path=tmp_path / "c.db", sound_cues="on", voice_cache_root=root)
    with pytest.raises(ValueError, match="sound_cues"):
        Settings(database_path=tmp_path / "c.db", sound_cues="loud")
    write_cue_directory(root / "cues")
    settings = Settings(
        database_path=tmp_path / "c.db",
        speech_output_adapter="reachy",
        microphone_adapter="reachy",
        tts_engine="fake",
        voice_cache_root=root,
        sound_cues="on",
        presentation_watchdog_seconds=2.0,
    )
    playback = FakeAudioPlayback(auto_complete=True)
    app = create_app(settings, audio=AudioDevices(playback=playback, capture=FakeAudioCapture()))
    with TestClient(app) as client:
        voices = client.get("/api/parent/voices").json()
        assert voices["sound_cues"] == {"enabled": True, "names": sorted(CUE_NAMES)}
        preview = client.get("/api/parent/voices/preview?cue=celebrate")
        assert preview.status_code == 200
        with wave.open(BytesIO(preview.content), "rb") as audio:
            assert 0.1 < audio.getnframes() / audio.getframerate() <= MAX_CUE_SECONDS
        assert client.get("/api/parent/voices/preview?cue=nothing").status_code == 404
        assert client.get("/api/parent/voices/preview?cue=Bad").status_code == 422
        client.post("/api/session/start", json={"learner": "cues", "lesson_type": "math"})
        wait_until(lambda: client.get("/api/state").json()["presentation"]["active"]["lifecycle"] == "completed")
        # The first question uses the listen behavior: no cue. Answering correctly celebrates with one.
        assert client.get("/api/device/diagnostics").json()["reachy_speaker"]["cues"]["played"] == 0
        question = client.get("/api/state?developer=true").json()["question"]
        client.post("/api/answer", json={"answer": question["expected_answer"]})
        wait_until(lambda: client.get("/api/device/diagnostics").json()["reachy_speaker"]["cues"]["played"] == 1)
    off = create_app(Settings(database_path=tmp_path / "d.db", voice_cache_root=root))
    with TestClient(off) as client:
        assert client.get("/api/parent/voices").json()["sound_cues"] == {"enabled": False, "names": sorted(CUE_NAMES)}
