import sqlite3
from pathlib import Path

from reachy_learning.lessons import LessonEngine, SessionState
from reachy_learning.progress import ProgressDatabase
from reachy_learning.robot.behaviors import RobotBehavior
from reachy_learning.robot.mock import MockRobot
from reachy_learning.speech.output import BrowserTextOrAudio


def make_engine(
    database_path: Path,
) -> tuple[LessonEngine, MockRobot, BrowserTextOrAudio]:
    robot = MockRobot()
    speech = BrowserTextOrAudio()
    engine = LessonEngine(
        database=ProgressDatabase(database_path),
        robot=robot,
        speech_output=speech,
        random_seed=7,
    )
    return engine, robot, speech


def test_complete_vertical_slice_persists_and_advances(tmp_path: Path) -> None:
    database_path = tmp_path / "progress.db"
    engine, robot, speech = make_engine(database_path)

    started = engine.start("ada")
    first_question_id = started["question"]["id"]
    expected = started["question"]["expected_answer"]
    answered = engine.submit_answer(expected)

    assert answered["state"] is SessionState.WAITING_FOR_ANSWER
    assert answered["latest_result"] is True
    assert answered["question"]["id"] != first_question_id
    assert answered["progress"][0]["attempts"] == 1
    assert answered["progress"][0]["correct_attempts"] == 1
    assert answered["progress"][0]["mastery_score"] == 0.12
    assert RobotBehavior.SUCCESS in robot.behavior_log
    assert "You got it!" in speech.latest_text
    assert answered["question"]["prompt"] in speech.latest_text

    persisted = ProgressDatabase(database_path).get_progress("ada")
    assert persisted[0].attempts == 1
    assert persisted[0].mastery_score == 0.12
    with sqlite3.connect(database_path) as connection:
        history = connection.execute(
            "SELECT attempts, correct_attempts FROM session_history"
        ).fetchone()
    assert history == (1, 1)


def test_incorrect_answer_requests_encouragement(tmp_path: Path) -> None:
    engine, robot, _ = make_engine(tmp_path / "progress.db")
    engine.start()

    answered = engine.submit_answer("definitely-wrong")

    assert answered["latest_result"] is False
    assert answered["last_attempt"]["correct"] is False
    assert RobotBehavior.ENCOURAGE in robot.behavior_log


def test_hint_returns_to_waiting_state(tmp_path: Path) -> None:
    engine, _, speech = make_engine(tmp_path / "progress.db")
    engine.start()

    state = engine.hint()

    assert state["state"] is SessionState.WAITING_FOR_ANSWER
    assert state["feedback"]
    assert speech.latest_text == state["feedback"]


def test_repeat_replays_current_spoken_question(tmp_path: Path) -> None:
    engine, _, speech = make_engine(tmp_path / "progress.db")
    started = engine.start()
    first_revision = speech.revision

    repeated = engine.repeat()

    assert speech.revision == first_revision + 1
    assert speech.latest_text == started["question"]["prompt"]
    assert repeated["speech"]["text"] == started["question"]["prompt"]


def test_phonics_session_hints_advance_stop_and_reset(tmp_path: Path) -> None:
    engine, _, speech = make_engine(tmp_path / "progress.db")
    started = engine.start("ada", "phonics")
    assert started["lesson_type"] == "phonics"
    assert started["state"] is SessionState.WAITING_FOR_ANSWER
    assert engine.session is not None and engine.session.question is not None
    first_hints = engine.session.question.hints

    received = [engine.hint()["feedback"] for _ in range(len(first_hints) + 2)]

    assert received[: len(first_hints)] == list(first_hints)
    assert received[-2:] == [first_hints[-1], first_hints[-1]]
    assert speech.latest_text == first_hints[-1]

    advanced = engine.skip()
    assert advanced["hint_position"] == 0
    assert engine.session.question is not None
    next_first_hint = engine.session.question.hints[0]
    hinted = engine.hint()
    assert hinted["feedback"] == next_first_hint
    assert hinted["hint_position"] == 1


def test_phonics_attempt_persists_domain_skill_and_session_type(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "phonics.db"
    engine, robot, _ = make_engine(database_path)
    state = engine.start("lin", "phonics")
    while state["question"]["skill"] != "cvc_spelling":
        state = engine.skip()

    answered = engine.submit_answer(state["question"]["expected_answer"])

    assert answered["latest_result"] is True
    assert answered["state"] is SessionState.WAITING_FOR_ANSWER
    assert RobotBehavior.SUCCESS in robot.behavior_log
    progress = ProgressDatabase(database_path).get_progress("lin")
    assert [(item.skill, item.attempts, item.mastery_score) for item in progress] == [
        ("cvc_spelling", 1, 0.12)
    ]
    with sqlite3.connect(database_path) as connection:
        skill = connection.execute(
            "SELECT domain, slug FROM skills"
        ).fetchone()
        history = connection.execute(
            "SELECT lesson_type, attempts, correct_attempts FROM session_history"
        ).fetchone()
    assert skill == ("phonics", "cvc_spelling")
    assert history == ("phonics", 1, 1)


def test_every_spoken_lesson_event_is_the_event_exposed_for_display(
    tmp_path: Path,
) -> None:
    engine, _, _ = make_engine(tmp_path / "events.db")

    states = [engine.start("ada", "phonics"), engine.hint(), engine.repeat()]
    expected = states[-1]["question"]["expected_answer"]
    states.append(engine.submit_answer(expected))
    states.append(engine.stop())

    for state in states:
        assert state["speech"]["text"] == state["lesson_event"]["text"]
        assert state["speech"]["revision"] == state["lesson_event"]["revision"]
        assert state["lesson_event"] == state["presentation"]["active"]
        assert state["lesson_event"]["spoken_text"] == state["lesson_event"]["display_text"]
        assert state["lesson_event"]["robot_behavior"] == state["robot_behavior"]
        assert state["lesson_event"]["voice_profile_id"] == state["voice_profile"]["id"]
