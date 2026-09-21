"""Sentence voice cache: deterministic splitting, coverage, fallback, and previews."""
from __future__ import annotations

import json
from pathlib import Path
import wave
from io import BytesIO

import pytest
from fastapi.testclient import TestClient

from reachy_learning.audio.cache import (
    CachedTextToSpeech,
    VoiceCache,
    clip_key,
    pcm_to_wav,
    resample_pcm16,
    split_sentences,
)
from reachy_learning.audio.fakes import FakeAudioCapture, FakeAudioPlayback, FakeTextToSpeech
from reachy_learning.audio.ports import TextToSpeechError
from reachy_learning.config import Settings
from reachy_learning.curriculum.math.questions import COUNTING_PICTURES
from reachy_learning.curriculum.phonics.questions import _LETTERS, _WORDS
from reachy_learning.curriculum.utterances import enumerate_spoken_lines, enumerate_spoken_sentences, preview_sentences
from reachy_learning.lessons import LessonEngine
from reachy_learning.progress import ProgressDatabase
from reachy_learning.robot.mock import MockRobot
from reachy_learning.speech.fake import FakeReachySpeaker
from reachy_learning.web.app import AudioDevices, create_app


def make_cache(directory: Path, voice: str = "testvoice", sentences: tuple[str, ...] = ()) -> VoiceCache:
    cache = VoiceCache.create(directory / voice, voice=voice, sample_rate=22_050, engine="fixture")
    for sentence in sentences:
        cache.put(sentence, b"\x01\x00" * 2205)  # 100 ms of a constant tone
    return cache


def test_sentence_split_is_deterministic_and_shared() -> None:
    assert split_sentences("Great work! Next, letter sounds. Tap Ready.") == ["Great work!", "Next, letter sounds.", "Tap Ready."]
    assert split_sentences("  What number is this?   7 ") == ["What number is this?", "7"]
    assert split_sentences("What is 2 + 3?") == ["What is 2 + 3?"]
    assert split_sentences("") == []
    assert clip_key("v", "Hello  there") == clip_key("v", "Hello there")
    assert clip_key("v", "Hello") != clip_key("w", "Hello")


def test_cache_round_trip_validation_and_missing(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, sentences=("Great work!", "Next question."))
    reloaded = VoiceCache(tmp_path / "testvoice")
    assert len(reloaded) == 2 and reloaded.sample_rate == 22_050 and reloaded.voice == "testvoice"
    assert reloaded.get("Great work!") == b"\x01\x00" * 2205
    assert reloaded.get("Never cached.") is None
    assert reloaded.missing(["Great work!", "Never cached.", "Never  cached.", ""]) == ["Never cached."]
    assert reloaded.sentences() == ["Great work!", "Next question."]
    with pytest.raises(ValueError):
        cache.put("", b"\x00\x00")
    with pytest.raises(ValueError):
        cache.put("odd", b"\x00")
    (tmp_path / "broken").mkdir()
    with pytest.raises(TextToSpeechError, match="missing"):
        VoiceCache(tmp_path / "broken")
    (tmp_path / "broken" / "index.json").write_text(json.dumps({"version": 1, "voice": "Bad Name", "sample_rate": 22050, "clips": {}}))
    with pytest.raises(TextToSpeechError, match="slug"):
        VoiceCache(tmp_path / "broken")
    (tmp_path / "broken" / "index.json").write_text(json.dumps({"version": 1, "voice": "ok", "sample_rate": 22050, "clips": {"x" * 64: {"file": "../etc/passwd", "text": "t"}}}))
    with pytest.raises(TextToSpeechError, match="invalid"):
        VoiceCache(tmp_path / "broken")


def test_cached_tts_uses_clips_and_falls_back_with_resampling(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, sentences=("Great work!", "Tap Ready."))
    fallback = FakeTextToSpeech()  # 16 kHz silence sized by word count
    engine = CachedTextToSpeech(cache, fallback, pause_ms=100)
    clip = engine.synthesize("Great work! Next, letter sounds. Tap Ready.")
    assert clip.sample_rate == 22_050 and clip.channels == 1
    assert engine.hits == 2 and engine.misses == 1
    assert fallback.texts == ["Next, letter sounds."]
    assert list(engine.recent_misses) == ["Next, letter sounds."]
    # two cached clips (100 ms each) + two 100 ms pauses + resampled fallback
    fallback_frames = int(max(160, 3 * 0.05 * 16_000) * 22_050 / 16_000)
    expected_frames = 2 * 2205 + 2 * 2205 + fallback_frames
    assert abs(clip.frames - expected_frames) <= 2
    described = engine.describe()
    assert described["engine"] == "cached" and described["clips"] == 2 and described["fallback"]["engine"] == "fake"
    with pytest.raises(TextToSpeechError):
        engine.synthesize("   ")
    with pytest.raises(ValueError):
        CachedTextToSpeech(cache, fallback, pause_ms=5000)
    stretched = resample_pcm16(b"\x00\x00\xff\x7f\x00\x00\x01\x80", 8_000, 16_000)
    assert len(stretched) == 12 and resample_pcm16(b"\x01\x02", 8_000, 8_000) == b"\x01\x02"
    wav = pcm_to_wav(b"\x00\x00" * 100, 22_050)
    with wave.open(BytesIO(wav), "rb") as audio:
        assert audio.getframerate() == 22_050 and audio.getnframes() == 100


def test_enumerated_sentences_cover_every_line_a_lesson_speaks(tmp_path: Path) -> None:
    sentences = set(enumerate_spoken_sentences())
    # The banks now reach twenty, all twenty-six letters, and the CVC words;
    # the bound stays wide enough to grow but tight enough to catch an
    # accidental explosion that would make the voice cache unaffordable.
    assert 1400 <= len(sentences) <= 3000
    assert set(preview_sentences()) <= sentences
    # Every new bank entry has to be sayable from the cache, not just the old ones.
    for number in range(0, 21):
        assert f"The answer is {number}." in sentences  # after the shared splitter
    for item in _LETTERS:
        assert f"What sound does the letter {item.letter} make?" in sentences
        assert f"The sound is {item.sound}." in sentences
    for word in _WORDS:
        assert f"Spell {word.word.lower()}." in sentences
        assert f"What vowel sound is in the middle of {word.word.lower()}?" in sentences
    for plural, _ in COUNTING_PICTURES:
        assert f"How many {plural} are there?" in sentences
    for line in enumerate_spoken_lines():
        assert set(split_sentences(line)) <= sentences
    spoken: list[str] = []
    database = ProgressDatabase(tmp_path / "coverage.db")

    class Recording(FakeReachySpeaker):
        def speak(self, text: str, *, revision: int | None = None, behavior=None) -> None:
            spoken.append(text)
            super().speak(text, revision=revision, behavior=behavior)

    speaker = Recording()
    engine = LessonEngine(database=database, robot=MockRobot(), speech_output=speaker, random_seed=3, presentation_watchdog_seconds=5.0, speech_owner="fake_reachy_speaker")

    def settle() -> None:
        active = engine.presentation.active
        if active is None:
            return
        if active.lifecycle == "queued":
            engine.acknowledge_presentation(revision=active.revision, action="start", client_id="fake-reachy-speaker")
        active = engine.presentation.active
        if active is not None and active.lifecycle == "speaking":
            engine.acknowledge_presentation(revision=active.revision, action="complete", client_id="fake-reachy-speaker")

    for lesson in ("math", "phonics"):
        engine.start("coverage", lesson)
        settle()
        for step in range(8):
            question = engine.session.question
            if step % 3 == 0:
                engine.hint(); settle()
                engine.hint(); settle()
            engine.submit_answer(question.expected_answer if step % 2 == 0 else "nope"); settle()
        engine.stop(); settle()
    engine.start("coverage", "asl")
    settle()
    for _ in range(3):
        engine.confirm_asl_practice(engine.session.asl_card.activity_id); settle()
    engine.skip(); settle()
    engine.repeat(); settle()
    engine.stop(); settle()
    engine.start("coverage", "mixed", {"math_items": 2, "phonics_items": 2, "asl_items": 1, "review_items": 2, "seed": 5, "breaks_after": ["math"]})
    settle()
    for _ in range(40):
        state = engine.snapshot()["state"]
        if state in {"SEGMENT_TRANSITION", "BREAK", "REVIEW_INTRODUCTION"}:
            engine.continue_lesson()
        elif state == "WAITING_FOR_ANSWER":
            engine.submit_answer("nope")
        elif state == "WAITING_FOR_CONFIRMATION":
            engine.skip()
        elif state == "SESSION_SUMMARY":
            break
        settle()
    assert len(spoken) > 40
    uncovered = sorted({sentence for line in spoken for sentence in split_sentences(line) if sentence not in sentences})
    assert uncovered == [], uncovered


def test_settings_validate_voice_cache_selection(tmp_path: Path) -> None:
    make_cache(tmp_path, voice="jessica")
    with pytest.raises(ValueError, match="slug"):
        Settings(database_path=tmp_path / "s.db", voice_cache_root=tmp_path, voice_cache_voice="Bad Voice")
    with pytest.raises(ValueError, match="requires voice_cache_root"):
        Settings(database_path=tmp_path / "s.db", voice_cache_voice="jessica")
    with pytest.raises(ValueError, match="does not exist"):
        Settings(database_path=tmp_path / "s.db", voice_cache_root=tmp_path, voice_cache_voice="nobody")
    settings = Settings(database_path=tmp_path / "s.db", voice_cache_root=tmp_path, voice_cache_voice="jessica")
    assert settings.voice_cache_voice == "jessica"


def test_parent_voice_preview_and_cached_engine_through_the_app(tmp_path: Path) -> None:
    cache = make_cache(tmp_path / "voices", voice="jessica", sentences=tuple(preview_sentences()))
    make_cache(tmp_path / "voices", voice="partial", sentences=("Great work!",))
    settings = Settings(
        database_path=tmp_path / "app.db",
        speech_output_adapter="reachy",
        microphone_adapter="reachy",
        tts_engine="fake",
        voice_cache_root=tmp_path / "voices",
        voice_cache_voice="jessica",
        presentation_watchdog_seconds=2.0,
    )
    playback = FakeAudioPlayback(auto_complete=True)
    app = create_app(settings, audio=AudioDevices(tts=None, playback=playback, capture=FakeAudioCapture()))
    with TestClient(app) as client:
        voices = client.get("/api/parent/voices").json()
        assert voices["active"]["engine"] == "cached" and voices["active"]["voice"] == "jessica"
        assert voices["active"]["fallback"]["engine"] == "fake"
        assert [(v["voice"], v["preview_ready"], v["active"]) for v in voices["cached_voices"]] == [("jessica", True, True), ("partial", False, False)]
        assert voices["piper"]["preview_available"] is False
        preview = client.get("/api/parent/voices/preview?voice=jessica")
        assert preview.status_code == 200 and preview.headers["content-type"].startswith("audio/wav")
        with wave.open(BytesIO(preview.content), "rb") as audio:
            assert audio.getframerate() == 22_050 and audio.getnframes() > len(preview_sentences()) * 2205
        assert client.get("/api/parent/voices/preview?voice=partial").status_code == 409
        assert client.get("/api/parent/voices/preview?voice=nobody").status_code == 404
        assert client.get("/api/parent/voices/preview?voice=Bad").status_code == 422
        assert client.get("/api/parent/voices/preview?speaker_id=3").status_code == 409
        # The lesson speaks through the cache: preview sentences hit, others fall back.
        client.post("/api/session/start", json={"learner": "voice", "lesson_type": "math"})
        deadline = 40
        while deadline and client.get("/api/state").json()["presentation"]["active"]["lifecycle"] != "completed":
            deadline -= 1
            import time
            time.sleep(0.05)
        engine = client.get("/api/device/diagnostics").json()["reachy_speaker"]["engine"]
        assert engine["engine"] == "cached" and engine["hits"] + engine["misses"] >= 1
        assert all(clip.sample_rate == 22_050 for clip in playback.clips)
