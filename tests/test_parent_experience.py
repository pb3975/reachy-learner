from __future__ import annotations

import csv
import io
import json
import sqlite3
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from reachy_learning.config import Settings
from reachy_learning.lessons import LessonEngine, MixedLessonPlan
from reachy_learning.progress import (
    CurriculumConfiguration,
    DashboardQuery,
    ParentProgressRepository,
    ProgressDatabase,
    build_learner_export,
)
from reachy_learning.robot.mock import MockRobot
from reachy_learning.speech.output import BrowserTextOrAudio
from reachy_learning.web.app import create_app


def make_engine(database: ProgressDatabase) -> LessonEngine:
    return LessonEngine(
        database=database,
        robot=MockRobot(),
        speech_output=BrowserTextOrAudio(),
        random_seed=7,
    )


def test_profile_normalization_slug_collision_rename_archive_and_restart(
    tmp_path: Path,
) -> None:
    path = tmp_path / "profiles.db"
    database = ProgressDatabase(path)
    demo = database.get_active_profile()
    assert demo.slug == "demo-child"
    assert demo.nickname == "Demo Child"

    accented = database.create_profile("  José   ")
    ascii_profile = database.create_profile("Jose")
    assert accented.slug == "jose"
    assert ascii_profile.slug == "jose-2"
    assert accented.nickname == "José"
    with pytest.raises(ValueError, match="already exists"):
        database.create_profile("  JOSE ")
    for invalid in ("", "   ", "unsafe\u0000name", "x" * 41):
        with pytest.raises(ValueError):
            database.create_profile(invalid)

    renamed = database.rename_profile(accented.learner_id, "Zoë")
    assert renamed.slug == "jose"
    assert renamed.nickname == "Zoë"
    with pytest.raises(ValueError, match="already exists"):
        database.rename_profile(accented.learner_id, "Jose")

    database.activate_profile(accented.learner_id)
    with pytest.raises(ValueError, match="replacement"):
        database.archive_profile(accented.learner_id)
    archived = database.archive_profile(
        accented.learner_id, replacement_id=ascii_profile.learner_id
    )
    assert archived.archived and not archived.active
    assert database.get_active_profile().learner_id == ascii_profile.learner_id

    restarted = ProgressDatabase(path)
    assert restarted.get_profile(accented.learner_id).archived
    assert restarted.get_profile(accented.learner_id).slug == "jose"
    assert restarted.get_active_profile().learner_id == ascii_profile.learner_id
    assert sum(profile.active for profile in restarted.list_profiles()) == 1


def test_current_main_demo_migration_preserves_every_history_table(tmp_path: Path) -> None:
    path = tmp_path / "current-main.db"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE learners (id INTEGER PRIMARY KEY, slug TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE skills (id INTEGER PRIMARY KEY, domain TEXT NOT NULL,
                slug TEXT NOT NULL UNIQUE, display_name TEXT NOT NULL);
            CREATE TABLE skill_progress (learner_id INTEGER NOT NULL, skill_id INTEGER NOT NULL,
                attempts INTEGER NOT NULL, correct_attempts INTEGER NOT NULL,
                mastery_score REAL NOT NULL, last_practiced TEXT,
                PRIMARY KEY (learner_id, skill_id));
            CREATE TABLE session_history (id INTEGER PRIMARY KEY, learner_id INTEGER NOT NULL,
                lesson_type TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT,
                attempts INTEGER NOT NULL, correct_attempts INTEGER NOT NULL);
            CREATE TABLE attempts (id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL,
                skill_id INTEGER NOT NULL, question_id TEXT NOT NULL, prompt TEXT NOT NULL,
                expected_answer TEXT NOT NULL, submitted_answer TEXT NOT NULL,
                correct INTEGER NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE practice_completions (id INTEGER PRIMARY KEY,
                learner_id INTEGER NOT NULL, session_id INTEGER NOT NULL,
                activity_id TEXT NOT NULL, letter TEXT NOT NULL,
                confirmation_method TEXT NOT NULL, outcome TEXT NOT NULL,
                practiced_at TEXT NOT NULL, UNIQUE(session_id, activity_id));
            CREATE TABLE mixed_session_data (session_id INTEGER PRIMARY KEY,
                plan_json TEXT NOT NULL, progress_json TEXT NOT NULL, summary_json TEXT,
                completion_status TEXT NOT NULL, updated_at TEXT NOT NULL);
            INSERT INTO learners VALUES (7, 'demo-child', 'Little Learner', '2025-01-01T00:00:00+00:00');
            INSERT INTO skills VALUES (3, 'math', 'counting', 'Counting');
            INSERT INTO skill_progress VALUES (7, 3, 1, 1, 0.12, '2025-01-01T00:02:00+00:00');
            INSERT INTO session_history VALUES (11, 7, 'mixed', '2025-01-01T00:00:00+00:00', '2025-01-01T00:03:00+00:00', 1, 1);
            INSERT INTO session_history VALUES (12, 7, 'math', '2025-01-02T00:00:00+00:00', '2025-01-02T00:03:00+00:00', 0, 0);
            INSERT INTO session_history VALUES (13, 7, 'phonics', '2025-01-03T00:00:00+00:00', NULL, 0, 0);
            INSERT INTO session_history VALUES (14, 7, 'mixed', '2025-01-04T00:00:00+00:00', '2025-01-04T00:03:00+00:00', 0, 0);
            INSERT INTO attempts VALUES (13, 11, 3, 'q-1', 'Count', '2', '2', 1, '2025-01-01T00:01:00+00:00');
            INSERT INTO practice_completions VALUES (17, 7, 11, 'asl-fingerspelling-a', 'A', 'manual', 'self_reported', '2025-01-01T00:02:00+00:00');
            INSERT INTO mixed_session_data VALUES (11, '{}', '{}', '{}', 'completed', '2025-01-01T00:03:00+00:00');
            INSERT INTO mixed_session_data VALUES (14, '{}', '{}', '{}', 'stopped_early', '2025-01-04T00:03:00+00:00');
            """
        )

    database = ProgressDatabase(path)
    profile = database.get_active_profile()
    assert profile.learner_id == 7
    assert profile.slug == "demo-child"
    assert profile.nickname == "Little Learner"
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM skill_progress").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM practice_completions").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM mixed_session_data").fetchone()[0] == 2
        statuses = dict(connection.execute(
            "SELECT id, completion_status FROM session_history ORDER BY id"
        ).fetchall())
    assert statuses == {
        11: "completed_normally",
        12: "legacy_unknown_finish",
        13: "in_progress",
        14: "stopped_early",
    }

    dashboard = ParentProgressRepository(database).dashboard(
        DashboardQuery(profile.learner_id, "all", "all")
    )
    sessions = {item["session_id"]: item for item in dashboard["sessions"]}
    assert sessions[12]["completion_label"] == "Legacy session — finish unknown"
    assert sessions[11]["completion_label"] == "Completed normally"
    assert sessions[14]["completion_label"] == "Stopped early"

    with ZipFile(io.BytesIO(build_learner_export(database, profile.learner_id))) as archive:
        exported = {
            int(row["session_id"]): row
            for row in csv.DictReader(io.StringIO(archive.read("sessions.csv").decode("utf-8")))
        }
    assert exported[12]["completion_status"] == "legacy_unknown_finish"
    assert exported[12]["completion_label"] == "Legacy session — finish unknown"


def test_ensure_learner_uses_collision_safe_unambiguous_nicknames(
    tmp_path: Path,
) -> None:
    path = tmp_path / "developer-learners.db"
    database = ProgressDatabase(path)

    second_id = database.ensure_learner("demo--child")
    third_id = database.ensure_learner("demo---child")

    assert database.get_profile(second_id).nickname == "Demo Child (2)"
    assert database.get_profile(third_id).nickname == "Demo Child (3)"
    assert database.ensure_learner("demo--child") == second_id
    restarted = ProgressDatabase(path)
    assert [profile.nickname for profile in restarted.list_profiles()] == [
        "Demo Child",
        "Demo Child (2)",
        "Demo Child (3)",
    ]


def test_live_session_rejects_profile_switch_and_archive(tmp_path: Path) -> None:
    app = create_app(Settings(database_path=tmp_path / "guard.db"))
    with TestClient(app) as client:
        second = client.post(
            "/api/parent/profiles", json={"nickname": "Second"}
        ).json()["profile"]
        started = client.post("/api/session/start?developer=true", json={}).json()
        original_slug = started["learner"]
        switched = client.post(
            f"/api/parent/profiles/{second['id']}/activate"
        )
        archived = client.post(
            f"/api/parent/profiles/{second['id']}/archive",
            json={"replacement_id": None},
        )
        assert switched.status_code == archived.status_code == 409
        assert "active session" in switched.json()["detail"]
        state = client.get("/api/state?developer=true").json()
        assert state["learner"] == original_slug
        assert state["session_id"] == started["session_id"]


def _populate_all_session_types(database: ProgressDatabase, slug: str) -> None:
    engine = make_engine(database)
    state = engine.start(slug, "math")
    engine.submit_answer(state["question"]["expected_answer"])
    engine.stop()
    state = engine.start(slug, "phonics")
    engine.submit_answer("wrong")
    engine.stop()
    state = engine.start(slug, "asl")
    engine.confirm_asl_practice(state["asl_card"]["id"])
    engine.stop()
    plan = MixedLessonPlan(
        math_items=1,
        phonics_items=1,
        asl_items=1,
        review_items=0,
        breaks_after=(),
    )
    state = engine.start(slug, "mixed", plan)
    state = engine.continue_lesson()
    state = engine.submit_answer(state["question"]["expected_answer"])
    state = engine.continue_lesson()
    state = engine.submit_answer("wrong")
    state = engine.continue_lesson()
    state = engine.confirm_asl_practice(state["asl_card"]["id"])
    completed = engine.continue_lesson()
    assert completed["mixed_summary"]["completed_normally"] is True
    engine.start(slug, "mixed", plan)
    engine.stop()


def test_dashboard_normalizes_sessions_and_separates_asl(tmp_path: Path) -> None:
    database = ProgressDatabase(tmp_path / "dashboard.db")
    profile = database.create_profile("Ada")
    _populate_all_session_types(database, profile.slug)

    dashboard = ParentProgressRepository(database).dashboard(
        DashboardQuery(profile.learner_id, "all", "all")
    )
    assert {item["lesson_type"] for item in dashboard["sessions"]} == {
        "math", "phonics", "asl", "mixed"
    }
    assert any(item["completion_status"] == "completed_normally" for item in dashboard["sessions"])
    assert any(item["stopped_early"] for item in dashboard["sessions"])
    assert {item["domain"] for item in dashboard["attempt_history"]} == {"math", "phonics"}
    assert {item["result"] for item in dashboard["attempt_history"]} == {
        "correct", "incorrect"
    }
    assert all(item["skip_context"] is None for item in dashboard["attempt_history"])
    assert len(dashboard["asl_practice_history"]) == 2
    assert all(
        item["outcome"] == "self_reported"
        for item in dashboard["asl_practice_history"]
    )
    assert {item["domain"] for item in dashboard["mastery"]} == {"math", "phonics"}
    assert "accuracy" not in json.dumps(dashboard)


def test_curriculum_validation_persistence_and_active_child_application(
    tmp_path: Path,
) -> None:
    path = tmp_path / "curriculum.db"
    database = ProgressDatabase(path)
    profile = database.create_profile("Lin")
    database.activate_profile(profile.learner_id)
    configured = CurriculumConfiguration(
        enabled_lessons=("phonics", "mixed"),
        default_lesson="mixed",
        math_items=1,
        phonics_items=2,
        asl_items=3,
        review_items=0,
        breaks_after=("math", "asl"),
    )
    database.save_curriculum(profile.learner_id, configured)
    persisted = ProgressDatabase(path).get_curriculum(profile.learner_id)
    assert persisted.enabled_lessons == ("phonics", "mixed")
    assert persisted.mixed_plan().public_dict()["segment_lengths"] == {
        "math": 1,
        "phonics": 2,
        "geography": 0,
        "asl": 3,
        "review": 0,
    }
    with pytest.raises(ValueError, match="default lesson"):
        CurriculumConfiguration(enabled_lessons=("math",), default_lesson="asl")
    with pytest.raises(ValueError, match="At least one"):
        CurriculumConfiguration(enabled_lessons=())
    with pytest.raises(ValueError, match="must follow"):
        CurriculumConfiguration(breaks_after=("asl", "math"))

    app = create_app(Settings(database_path=path))
    with TestClient(app) as client:
        child = client.get("/api/child/config").json()
        assert child["learner"] == {"nickname": "Lin"}
        assert child["curriculum"]["default_lesson"] == "mixed"
        started = client.post("/api/session/start?developer=true", json={}).json()
        assert started["learner"] == profile.slug
        assert started["lesson_type"] == "mixed"
        assert started["mixed_plan"]["segment_lengths"]["asl"] == 3
        client.post("/api/session/stop")
        disabled = client.post("/api/session/start", json={"lesson_type": "math"})
        assert disabled.status_code == 409
        override = client.post(
            "/api/session/start?developer=true",
            json={"learner": profile.slug},
        ).json()
        assert override["lesson_type"] == "math"


def test_cross_learner_dashboard_detail_curriculum_and_export_isolation(
    tmp_path: Path,
) -> None:
    database = ProgressDatabase(tmp_path / "isolation.db")
    alpha = database.create_profile("Alpha")
    beta = database.create_profile("Beta Secret")
    alpha_session = database.start_session(alpha.learner_id, "math")
    database.record_attempt(
        learner_id=alpha.learner_id,
        learner_slug=alpha.slug,
        session_id=alpha_session,
        domain="math",
        skill="counting",
        question_id="alpha-question",
        prompt="Alpha prompt",
        expected_answer="2",
        submitted_answer="2",
        correct=True,
    )
    database.finish_session(alpha_session, 1, 1, completed_normally=False)
    beta_session = database.start_session(beta.learner_id, "phonics")
    database.record_attempt(
        learner_id=beta.learner_id,
        learner_slug=beta.slug,
        session_id=beta_session,
        domain="phonics",
        skill="letter_sounds",
        question_id="beta-secret-question",
        prompt="Beta secret prompt",
        expected_answer="b",
        submitted_answer="b",
        correct=True,
    )
    database.finish_session(beta_session, 1, 1, completed_normally=False)
    database.save_curriculum(
        beta.learner_id,
        CurriculumConfiguration(enabled_lessons=("asl",), default_lesson="asl"),
    )

    repository = ParentProgressRepository(database)
    alpha_dashboard = repository.dashboard(DashboardQuery(alpha.learner_id))
    assert {item["question_id"] for item in alpha_dashboard["attempt_history"]} == {
        "alpha-question"
    }
    with pytest.raises(ValueError, match="not found for this learner"):
        repository.session_detail(alpha.learner_id, beta_session)
    assert database.get_curriculum(alpha.learner_id).default_lesson == "math"
    exported = build_learner_export(database, alpha.learner_id)
    assert b"beta-secret" not in exported.lower()
    with ZipFile(io.BytesIO(exported)) as archive:
        assert "Beta Secret" not in "".join(
            archive.read(name).decode("utf-8") for name in archive.namelist()
        )


def test_export_schema_order_unicode_formula_safety_and_file_boundaries(
    tmp_path: Path,
) -> None:
    database = ProgressDatabase(tmp_path / "export.db")
    profile = database.create_profile("= Zoë")
    session = database.start_session(profile.learner_id, "math")
    database.record_attempt(
        learner_id=profile.learner_id,
        learner_slug=profile.slug,
        session_id=session,
        domain="math",
        skill="counting",
        question_id="formula-test",
        prompt="@prompt",
        expected_answer="+2",
        submitted_answer="=2+0",
        correct=True,
    )
    database.finish_session(session, 1, 1, completed_normally=False)

    payload = build_learner_export(database, profile.learner_id)
    with ZipFile(io.BytesIO(payload)) as archive:
        assert archive.namelist() == [
            "manifest.json",
            "curriculum.json",
            "sessions.csv",
            "attempts.csv",
            "asl_practice.csv",
            "skill_progress.csv",
        ]
        assert not any(
            forbidden in name.lower()
            for name in archive.namelist()
            for forbidden in ("sqlite", ".env", "audio", "event", "model")
        )
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["schema_version"] == "1.2"
        assert manifest["learner_profile"]["nickname"] == "= Zoë"
        assert set(manifest["files"]) == {
            "curriculum.json", "sessions.csv", "attempts.csv",
            "asl_practice.csv", "skill_progress.csv",
        }
        attempts_text = archive.read("attempts.csv").decode("utf-8")
        rows = list(csv.DictReader(io.StringIO(attempts_text)))
        assert list(rows[0]) == [
            "attempt_id", "session_id", "domain", "skill", "question_id",
            "prompt", "expected_answer", "submitted_answer", "result",
            "correct", "created_at", "confirmation", "transcript",
            "candidate", "confidence", "interpreter_source",
        ]
        assert rows[0]["confirmation"] == "typed" and rows[0]["transcript"] == ""
        assert rows[0]["prompt"] == "'@prompt"
        assert rows[0]["expected_answer"] == "'+2"
        assert rows[0]["submitted_answer"] == "'=2+0"
        assert rows[0]["correct"] == "true"
