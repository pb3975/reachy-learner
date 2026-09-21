"""Per-session seeds: reproducible, private, and shuffled without losing coverage."""
from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest
from fastapi.testclient import TestClient

from reachy_learning.config import Settings
from reachy_learning.curriculum.math.questions import MathQuestionGenerator
from reachy_learning.curriculum.phonics.questions import PhonicsQuestionGenerator
from reachy_learning.curriculum.questions import SkillCycle, draw_distinct
from reachy_learning.display.mapper import frame_from_snapshot
from reachy_learning.lessons import LessonEngine
from reachy_learning.progress import ProgressDatabase
from reachy_learning.progress.parent import ParentProgressRepository
from reachy_learning.robot.mock import MockRobot
from reachy_learning.seeds import MAX_SEED, derive_session_seed, new_seed_salt
from reachy_learning.speech.output import BrowserTextOrAudio
from reachy_learning.web.app import create_app

import random


def make_engine(database_path: Path, seed: int | None = None) -> LessonEngine:
    return LessonEngine(
        database=ProgressDatabase(database_path),
        robot=MockRobot(),
        speech_output=BrowserTextOrAudio(),
        random_seed=seed,
    )


def questions_of(engine: LessonEngine, lesson: str, count: int) -> list[tuple[str, str]]:
    state = engine.start("seeded", lesson)
    asked = [(state["question"]["prompt"], state["question"]["expected_answer"])]
    for _ in range(count - 1):
        state = engine.skip()
        asked.append((state["question"]["prompt"], state["question"]["expected_answer"]))
    engine.stop()
    return asked


# ---- deriving and storing ------------------------------------------------------


def test_a_derived_seed_is_stable_bounded_and_learner_specific() -> None:
    salt = new_seed_salt()
    other = new_seed_salt()
    assert salt != other and len(salt) == 16
    assert derive_session_seed(salt, 4) == derive_session_seed(salt, 4)
    assert derive_session_seed(salt, 4) != derive_session_seed(salt, 5)
    assert derive_session_seed(salt, 4) != derive_session_seed(other, 4)
    assert 0 <= derive_session_seed(salt, 0) <= MAX_SEED
    with pytest.raises(ValueError):
        derive_session_seed(salt, -1)


def test_every_session_gets_its_own_stored_seed(tmp_path: Path) -> None:
    engine = make_engine(tmp_path / "seeds.db")
    first = questions_of(engine, "math", 6)
    first_seed = engine.session_seed
    second = questions_of(engine, "math", 6)
    second_seed = engine.session_seed

    assert first_seed != second_seed
    assert first != second
    with sqlite3.connect(tmp_path / "seeds.db") as connection:
        stored = [int(row[0]) for row in connection.execute(
            "SELECT seed FROM session_history ORDER BY id"
        )]
    assert stored == [first_seed, second_seed]


def test_the_same_seed_replays_the_same_session(tmp_path: Path) -> None:
    engine = make_engine(tmp_path / "replay.db")
    engine.start("seeded", "math", seed=4242)
    replayed_seed = engine.session_seed
    engine.stop()

    pinned = make_engine(tmp_path / "replay.db", seed=4242)
    first = questions_of(pinned, "math", 12)
    second = questions_of(pinned, "math", 12)
    assert replayed_seed == 4242
    assert first == second

    # A different explicit seed asks a different session.
    other = make_engine(tmp_path / "replay.db", seed=99)
    assert questions_of(other, "math", 12) != first


def test_an_explicit_seed_beats_the_plan_and_the_plan_beats_the_session(tmp_path: Path) -> None:
    engine = make_engine(tmp_path / "precedence.db")
    engine.start("seeded", "mixed", {"seed": 11})
    assert engine.session_seed == 11
    engine.stop()
    engine.start("seeded", "mixed", {"seed": 11}, seed=12)
    assert engine.session_seed == 12
    engine.stop()
    engine.start("seeded", "mixed", {"math_items": 1})
    assert engine.session_seed not in {11, 12}
    engine.stop()
    with pytest.raises(ValueError, match="seed must be an integer"):
        engine.start("seeded", "math", seed=-1)


def test_an_older_database_gains_salts_and_a_seed_column(tmp_path: Path) -> None:
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE learners (
                id INTEGER PRIMARY KEY, slug TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TABLE session_history (
                id INTEGER PRIMARY KEY, learner_id INTEGER NOT NULL,
                lesson_type TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT,
                attempts INTEGER NOT NULL DEFAULT 0,
                correct_attempts INTEGER NOT NULL DEFAULT 0
            );
            INSERT INTO learners (slug, display_name, created_at)
                VALUES ('old-child', 'Old Child', '2026-01-01T00:00:00+00:00');
            INSERT INTO session_history (learner_id, lesson_type, started_at, ended_at)
                VALUES (1, 'math', '2026-01-01T00:00:00+00:00', '2026-01-01T00:10:00+00:00');
            """
        )
    database = ProgressDatabase(path)
    salt = database.get_seed_salt(1)
    assert salt and database.get_seed_salt(1) == salt
    with sqlite3.connect(path) as connection:
        seeds = [row[0] for row in connection.execute("SELECT seed FROM session_history")]
    # The pre-existing session cannot be replayed and says so with a null seed.
    assert seeds == [None]


# ---- shuffled order that still covers every skill --------------------------------


@pytest.mark.parametrize(
    "generator_class, skills",
    [
        (MathQuestionGenerator, MathQuestionGenerator._skills),
        (PhonicsQuestionGenerator, PhonicsQuestionGenerator._skills),
    ],
)
def test_each_cycle_covers_every_skill_before_any_repeat(generator_class, skills) -> None:
    for seed in (0, 3, 17, 2026):
        generator = generator_class(seed=seed)
        asked = [generator.next_question() for _ in range(len(skills) * 5)]
        for start in range(0, len(asked), len(skills)):
            cycle = asked[start:start + len(skills)]
            assert {question.skill for question in cycle} == set(skills)
        for previous, current in zip(asked, asked[1:]):
            assert current.skill != previous.skill
            assert current.prompt != previous.prompt
            assert current.expected_answer != previous.expected_answer


def test_skill_order_differs_between_seeds() -> None:
    orders = {
        tuple(MathQuestionGenerator(seed=seed).next_question().skill for _ in range(1))
        for seed in range(40)
    }
    assert len(orders) > 1


def test_skill_cycle_and_distinct_draw_are_reusable_helpers() -> None:
    cycle = SkillCycle(("a", "b", "c"), random.Random(5))
    drawn = [cycle.next_skill() for _ in range(9)]
    assert set(drawn[:3]) == {"a", "b", "c"} and set(drawn[3:6]) == {"a", "b", "c"}
    for previous, current in zip(drawn, drawn[1:]):
        assert previous != current
    assert len(cycle) == 3 and cycle.skills == ("a", "b", "c")
    with pytest.raises(ValueError):
        SkillCycle((), random.Random(1))

    values = iter([("p", "1"), ("p", "1"), ("q", "2")])
    assert draw_distinct(lambda: next(values), ("p", "1")) == ("q", "2")
    exhausted = iter([("p", "1")] * 8)
    # A bank with nothing else to offer repeats rather than looping forever.
    assert draw_distinct(lambda: next(exhausted), ("p", "1")) == ("p", "1")


# ---- the seed stays out of the child's reach --------------------------------------


def test_the_seed_never_reaches_a_child_response_or_a_device_frame(tmp_path: Path) -> None:
    engine = make_engine(tmp_path / "private.db")
    engine.start("seeded", "math")
    child = engine.snapshot(developer=False)
    developer = engine.snapshot(developer=True)

    assert developer["session_seed"] == engine.session_seed
    assert child["session_seed"] is None
    assert "seed" not in repr(child.get("question"))
    frame = frame_from_snapshot(child, enabled_lessons=["math"])
    assert str(engine.session_seed) not in frame.model_dump_json()


def test_the_child_api_refuses_a_seed_and_the_developer_api_replays_one(tmp_path: Path) -> None:
    app = create_app(Settings(database_path=tmp_path / "api.db", display_adapter="emulator"))
    with TestClient(app) as client:
        refused = client.post(
            "/api/session/start", json={"learner": "seeded", "lesson_type": "math", "seed": 5}
        )
        assert refused.status_code == 409 and "developer" in refused.json()["detail"]
        child = client.post(
            "/api/session/start", json={"learner": "seeded", "lesson_type": "math"}
        ).json()
        assert child["session_seed"] is None
        replayed = client.post(
            "/api/session/start?developer=true",
            json={"learner": "seeded", "lesson_type": "math", "seed": 777},
        ).json()
        assert replayed["session_seed"] == 777
        assert client.get("/api/device/frame").json()["frame"].get("seed") is None


def test_the_parent_session_detail_shows_the_seed_for_replay(tmp_path: Path) -> None:
    database = ProgressDatabase(tmp_path / "parent.db")
    engine = LessonEngine(
        database=database, robot=MockRobot(), speech_output=BrowserTextOrAudio()
    )
    engine.start("seeded", "math")
    seed = engine.session_seed
    session_id = engine.session.session_id
    learner_id = engine.session.learner_id
    engine.submit_answer(engine.session.question.expected_answer)
    engine.stop()

    repository = ParentProgressRepository(database)
    detail = repository.session_detail(learner_id, session_id)
    assert detail["seed"] == seed
