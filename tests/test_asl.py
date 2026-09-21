from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from reachy_learning.asl.manual import ManualConfirmationRecognizer
from reachy_learning.curriculum.asl import ASL_FINGERSPELLING_CARDS
from reachy_learning.lessons import LessonEngine, SessionState
from reachy_learning.progress import ProgressDatabase
from reachy_learning.robot.mock import MockRobot
from reachy_learning.speech.output import BrowserTextOrAudio


STATIC_ROOT = (
    Path(__file__).parents[1] / "src" / "reachy_learning" / "web" / "static"
)
ASSET_ROOT = STATIC_ROOT / "asl"


def make_engine(database_path: Path) -> LessonEngine:
    return LessonEngine(
        database=ProgressDatabase(database_path),
        robot=MockRobot(),
        speech_output=BrowserTextOrAudio(),
        random_seed=7,
    )


def test_manifest_has_complete_unique_a_to_z_coverage_and_local_assets() -> None:
    assert len(ASL_FINGERSPELLING_CARDS) == 26
    assert [card.letter for card in ASL_FINGERSPELLING_CARDS] == list(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    )
    assert len({card.activity_id for card in ASL_FINGERSPELLING_CARDS}) == 26
    assert len({card.asset_path for card in ASL_FINGERSPELLING_CARDS}) == 26

    for card in ASL_FINGERSPELLING_CARDS:
        assert card.activity_id == f"asl-fingerspelling-{card.letter.lower()}"
        assert card.instruction.strip()
        assert card.alt_text.strip()
        assert card.asset_path.startswith("/static/asl/")
        assert (STATIC_ROOT / card.asset_path.removeprefix("/static/")).is_file()


def test_asset_provenance_preserves_required_metadata_and_license_evidence() -> None:
    provenance = json.loads((ASSET_ROOT / "provenance.json").read_text())
    required = {
        "source",
        "author",
        "license",
        "source_url",
        "retrieval_date",
        "modifications",
        "license_evidence_url",
        "correctness_review",
        "presentation",
        "assets",
    }
    assert required <= provenance.keys()
    assert provenance["license"] == "Public domain"
    assert provenance["retrieval_date"] == "2026-08-31"
    assert len(provenance["correctness_review"]) >= 2
    assert len(provenance["assets"]) == 26
    assert {item["letter"] for item in provenance["assets"]} == set(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    )
    assert all(item["source_url"].startswith("https://") for item in provenance["assets"])


def test_j_and_z_are_explicitly_moving_and_other_cards_are_static() -> None:
    cards = {card.letter: card for card in ASL_FINGERSPELLING_CARDS}

    for letter in ("J", "Z"):
        assert cards[letter].movement.is_moving
        assert cards[letter].movement.kind == "trace"
        assert cards[letter].movement.path == letter.lower()
        assert letter in (cards[letter].movement.cue or "")
        assert "arrow" in cards[letter].alt_text
    assert all(
        not card.movement.is_moving
        for card in ASL_FINGERSPELLING_CARDS
        if card.letter not in {"J", "Z"}
    )


def test_manual_confirmation_adapter_is_single_use() -> None:
    recognizer = ManualConfirmationRecognizer()

    assert recognizer.confirmed("A") is False
    recognizer.confirm()
    assert recognizer.confirmed("A") is True
    assert recognizer.confirmed("A") is False


def test_asl_sequence_advances_skips_and_resets_deterministically(
    tmp_path: Path,
) -> None:
    engine = make_engine(tmp_path / "asl.db")

    started = engine.start("ada", "asl")
    assert started["state"] is SessionState.WAITING_FOR_CONFIRMATION
    assert started["question"] is None
    assert started["asl_card"]["letter"] == "A"

    practiced = engine.confirm_asl_practice(started["asl_card"]["id"])
    assert practiced["asl_card"]["letter"] == "B"
    assert practiced["practice_count"] == 1
    assert practiced["latest_result"] is None
    assert practiced["last_attempt"] is None

    skipped = engine.skip()
    assert skipped["asl_card"]["letter"] == "C"
    engine.stop()
    restarted = engine.start("ada", "asl")
    assert restarted["asl_card"]["letter"] == "A"


def test_asl_session_exposes_the_complete_order_then_summarizes(
    tmp_path: Path,
) -> None:
    engine = make_engine(tmp_path / "complete-sequence.db")
    state = engine.start("ada", "asl")
    displayed_letters = []

    while state["state"] is not SessionState.SESSION_SUMMARY:
        displayed_letters.append(state["asl_card"]["letter"])
        state = engine.skip()

    assert displayed_letters == list("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    assert state["practice_count"] == 0
    assert "practiced 0 letters" in state["lesson_event"]["text"]


def test_confirmation_rejects_outside_awaiting_asl_and_rejects_double_click(
    tmp_path: Path,
) -> None:
    engine = make_engine(tmp_path / "guard.db")
    with pytest.raises(RuntimeError, match="No ASL card"):
        engine.confirm_asl_practice("asl-fingerspelling-a")

    engine.start("ada", "math")
    with pytest.raises(RuntimeError, match="No ASL card"):
        engine.confirm_asl_practice("asl-fingerspelling-a")

    engine.stop()
    started = engine.start("ada", "asl")
    displayed_id = started["asl_card"]["id"]
    engine.confirm_asl_practice(displayed_id)
    with pytest.raises(RuntimeError, match="no longer awaiting"):
        engine.confirm_asl_practice(displayed_id)

    assert len(ProgressDatabase(tmp_path / "guard.db").get_practice_completions("ada")) == 1


def test_asl_completion_is_manual_self_reported_and_does_not_change_mastery(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "practice.db"
    engine = make_engine(database_path)
    math = engine.start("lin", "math")
    engine.submit_answer(math["question"]["expected_answer"])
    mastery_before = engine.snapshot()["progress"]
    engine.stop()

    asl = engine.start("lin", "asl")
    practiced = engine.confirm_asl_practice(asl["asl_card"]["id"])

    assert practiced["progress"] == mastery_before
    assert practiced["attempts"] == 0
    assert practiced["correct_attempts"] == 0
    assert practiced["last_practice"]["confirmation_method"] == "manual"
    assert practiced["last_practice"]["outcome"] == "self_reported"
    assert "correct" not in practiced["last_practice"]

    with sqlite3.connect(database_path) as connection:
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(practice_completions)")
        }
        row = connection.execute(
            """
            SELECT activity_id, letter, confirmation_method, outcome
            FROM practice_completions
            """
        ).fetchone()
        asl_history = connection.execute(
            """
            SELECT attempts, correct_attempts FROM session_history
            WHERE lesson_type = 'asl'
            """
        ).fetchone()
    assert "correct" not in columns
    assert row == ("asl-fingerspelling-a", "A", "manual", "self_reported")
    assert asl_history == (0, 0)


def test_asl_speech_and_display_events_stay_synchronized(tmp_path: Path) -> None:
    engine = make_engine(tmp_path / "events.db")
    started = engine.start("ada", "asl")
    repeated = engine.repeat()
    advanced = engine.confirm_asl_practice(repeated["asl_card"]["id"])

    for state in (started, repeated, advanced):
        assert state["speech"]["text"] == state["lesson_event"]["text"]
        assert state["speech"]["revision"] == state["lesson_event"]["revision"]
        assert state["asl_card"]["instruction"] in state["lesson_event"]["text"]
        assert state["lesson_event"] == state["presentation"]["active"]
        assert state["lesson_event"]["robot_behavior"] == state["robot_behavior"]


def test_existing_database_initializes_new_practice_table(tmp_path: Path) -> None:
    database_path = tmp_path / "existing.db"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE learners (
                id INTEGER PRIMARY KEY, slug TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL, created_at TEXT NOT NULL
            );
            """
        )

    ProgressDatabase(database_path)

    with sqlite3.connect(database_path) as connection:
        table = connection.execute(
            "SELECT name FROM sqlite_master WHERE name = 'practice_completions'"
        ).fetchone()
    assert table == ("practice_completions",)
