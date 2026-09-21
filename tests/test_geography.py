"""Geography: the reviewed bank, deterministic generation, scoring, interpretation, engine, surfaces."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

import pytest
from fastapi.testclient import TestClient

from reachy_learning.config import Settings
from reachy_learning.curriculum.geography import GeographyQuestionGenerator
from reachy_learning.curriculum.geography.bank import (
    CONTINENTS,
    COUNTRIES,
    LAND,
    OCEANS,
    STATES,
    WATER,
    capital_names,
    choice_names,
    normalize_place,
    picture_names,
    spoken_aliases,
)
from reachy_learning.curriculum.geography.questions import CORE_SKILLS, NAMING_SKILL, every_question
from reachy_learning.curriculum.shapes import (
    CHOICE_NAMED,
    PLACE_NAME,
    accepted_forms,
    answer_shape,
    question_forms,
    spoken_candidate,
)
from reachy_learning.curriculum.utterances import VOICE_NUDGES, enumerate_spoken_sentences
from reachy_learning.display.labels import LESSON_LABELS, MAX_LABEL_LENGTH, SEGMENT_LABELS
from reachy_learning.display.mapper import frame_from_snapshot
from reachy_learning.display.protocol import DeviceAction, DeviceActivity, DeviceFrame, DeviceLifecycle, FrameEnvelope, FrameKind, encode_server_message
from reachy_learning.robot.behaviors import RobotBehavior
from reachy_learning.lessons import LessonEngine, MixedLessonPlan, SessionState
from reachy_learning.progress import CurriculumConfiguration, ProgressDatabase, build_learner_export
from reachy_learning.progress.parent import DashboardQuery, ParentProgressRepository
from reachy_learning.robot.mock import MockRobot
from reachy_learning.speech.fake import FakeReachySpeaker
from reachy_learning.speech.interpret import RuleInterpreter
from reachy_learning.speech.output import BrowserTextOrAudio
from reachy_learning.web.app import create_app


ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "reachy_learning" / "web" / "static" / "geography"
FIRMWARE = ROOT / "firmware" / "esp32"


# ---- the bank -------------------------------------------------------------------


def test_bank_is_reviewed_bounded_and_sourced() -> None:
    assert len(STATES) == 50 and len(COUNTRIES) == 12 and len(CONTINENTS) == 7 and len(OCEANS) == 5
    assert len({state.name for state in STATES}) == 50 and len({state.capital for state in STATES}) == 50
    for state in STATES:
        assert state.capital != state.capital_distractor
        assert state.capital_source.startswith("https://") and state.feature.source.startswith("https://")
        assert state.feature.kind in (WATER, LAND)
        assert set(state.feature_choices) == {WATER, LAND} and set(state.capital_choices) == {state.capital, state.capital_distractor}
    for country in COUNTRIES:
        assert country.capital_source.startswith("https://") and country.landmark_source.startswith("https://") and country.flag_source.startswith("https://")
        assert country.landmark_choices.count(country.name) == 1 and country.flag_choices.count(country.name) == 1
        assert len(set(country.landmark_choices)) == 3 and len(set(country.flag_choices)) == 3
        assert set(country.landmark_choices) <= {item.name for item in COUNTRIES}
        assert country.continent != country.continent_distractor
        assert len(country.flag_emoji) == 2 and all(0x1F1E6 <= ord(char) <= 0x1F1FF for char in country.flag_emoji)
        assert country.flag_hint.endswith(".")
    for region in (*CONTINENTS, *OCEANS):
        assert region.choices.count(region.kind) == 1 and region.source.startswith("https://")
    # The answer is not always the first option, on any template.
    assert 15 <= sum(state.capital_first for state in STATES) <= 35
    assert 15 <= sum(state.feature_choice_first == state.feature.kind for state in STATES) <= 35
    assert 3 <= sum(country.capital_first for country in COUNTRIES) <= 9
    assert 3 <= sum(country.landmark_choices.index(country.name) == 0 for country in COUNTRIES) <= 6
    assert 3 <= sum(region.choices.index(region.kind) == 0 for region in (*CONTINENTS, *OCEANS)) <= 9
    # Every name fits a protocol visual value and a choice card, and never
    # carries a sentence-ending mark that would split a cached sentence.
    for name in (*choice_names(), *capital_names(), *picture_names()):
        assert 1 <= len(name) <= 24, name
        assert not any(mark in name for mark in ".!?<>/")
    for name in picture_names():
        assert re.fullmatch(r"[a-z0-9-]{1,24}", name), name
    assert len(set(picture_names())) == len(picture_names())
    aliases = spoken_aliases()
    for canonical, forms in aliases.items():
        assert canonical not in forms and len(set(forms)) == len(forms), canonical
    assert normalize_place("The United States!") == "united states" and normalize_place("Washington, D.C.") == "washington d c"


# ---- deterministic generation -------------------------------------------------------


def _drain(generator: GeographyQuestionGenerator, count: int) -> list:
    return [generator.next_question() for _ in range(count)]


def test_generator_is_seeded_covers_every_fact_and_never_repeats_consecutively() -> None:
    first = _drain(GeographyQuestionGenerator(seed=21), 60)
    again = _drain(GeographyQuestionGenerator(seed=21), 60)
    assert [item.prompt for item in first] == [item.prompt for item in again]
    assert [item.prompt for item in _drain(GeographyQuestionGenerator(seed=22), 60)] != [item.prompt for item in first]
    # Every core skill appears once before any repeats, and naming stays off by default.
    skills = [item.skill for item in first]
    assert set(skills[: len(CORE_SKILLS)]) == set(CORE_SKILLS)
    assert NAMING_SKILL not in skills
    for previous, current in zip(first, first[1:]):
        assert current.prompt != previous.prompt and current.expected_answer != previous.expected_answer
    # Over a long run every reviewed fact is used, and every choice list holds the answer exactly once.
    seen_prompts = {item.prompt for item in _drain(GeographyQuestionGenerator(seed=5, naming=True), 4000)}
    for skill, (prompt, answer, _accepted, hints, visual) in every_question():
        assert prompt in seen_prompts, prompt
        if visual["kind"] == "picture_choice":
            assert visual["choices"].count(answer) == 1, prompt
            assert 2 <= len(visual["choices"]) <= 3
        else:
            assert skill == NAMING_SKILL and visual["kind"] == "place_picture"
        assert visual["picture"] in picture_names()
        assert len(hints) == 2 and all(hint.endswith(".") for hint in hints)
        assert prompt.endswith("?")
    naming = _drain(GeographyQuestionGenerator(seed=9, naming=True), 24)
    assert NAMING_SKILL in {item.skill for item in naming}
    question = first[0]
    assert question.question_id == "geography-0001" and question.domain == "geography"
    public = question.public_dict()
    assert "expected_answer" not in public and public["visual"]["choices"] == list(question.choices)


# ---- scoring and shapes ---------------------------------------------------------------


def test_scoring_accepts_reviewed_spoken_forms_only() -> None:
    by_prompt = {prompt: (answer, accepted) for _, (prompt, answer, accepted, _h, _v) in every_question()}
    generator = GeographyQuestionGenerator(seed=3, naming=True)
    questions = {q.skill: q for q in _drain(generator, 40)}
    assert set(questions) == set(CORE_SKILLS) | {NAMING_SKILL}
    for question in questions.values():
        answer, accepted = by_prompt[question.prompt]
        assert question.is_correct(answer) and question.is_correct(f"  {answer.upper()}! ")
        for alias in accepted:
            assert question.is_correct(alias), (question.prompt, alias)
        assert not question.is_correct("banana") and not question.is_correct("")
        for wrong in question.choices:
            if wrong != answer:
                assert not question.is_correct(wrong)
    usa = next(q for _, q in [(s, x) for s, x in every_question() if x[0].startswith("Where is this? United States")])
    from reachy_learning.curriculum.geography.questions import GeographyQuestion

    question = GeographyQuestion("g", "landmark_recognition", usa[0], usa[1], usa[2], usa[3], usa[4])
    assert question.is_correct("america") and question.is_correct("the USA") and not question.is_correct("France")


def test_shapes_forms_and_echo_candidates_cover_geography() -> None:
    generator = GeographyQuestionGenerator(seed=4, naming=True)
    for question in _drain(generator, 30):
        shape = answer_shape(question)
        if question.skill == NAMING_SKILL:
            assert shape == PLACE_NAME
            assert question_forms(question) == accepted_forms(PLACE_NAME)
            assert question.expected_answer in question_forms(question)
        else:
            assert shape == CHOICE_NAMED
            assert question_forms(question) == question.choices
            assert question.expected_answer in question_forms(question)
    assert set(choice_names()) == set(accepted_forms(CHOICE_NAMED))
    assert set(capital_names()) == set(accepted_forms(PLACE_NAME))
    assert spoken_candidate("Washington DC", PLACE_NAME) == "Washington DC"
    assert CHOICE_NAMED in VOICE_NUDGES and PLACE_NAME in VOICE_NUDGES
    sentences = set(enumerate_spoken_sentences())
    for name in (*choice_names(), *capital_names()):
        assert f"I heard {name}!" in sentences and f"Did you say {name}?" in sentences
    for _, (prompt, answer, _accepted, hints, _visual) in every_question():
        assert prompt in sentences or all(part in sentences for part in _split(prompt)), prompt
        assert f"The answer is {answer}." in sentences  # after the shared splitter
        for hint in hints:
            assert all(part in sentences for part in _split(hint)), hint


def _split(line: str) -> list[str]:
    from reachy_learning.audio.cache import split_sentences

    return split_sentences(line)


# ---- interpreter ------------------------------------------------------------------------


CHOICE_PHRASINGS = [
    # (transcript, offered choices, intent, candidate, minimum confidence)
    ("Austin", ("Austin", "Dallas"), "answer", "Austin", 0.9),
    ("I think Texas", ("Texas", "Ohio"), "answer", "Texas", 0.9),
    ("the first one", ("Austin", "Dallas"), "answer", "Austin", 0.85),
    ("the second one", ("Austin", "Dallas"), "answer", "Dallas", 0.85),
    ("the last one", ("Japan", "United States", "Mexico"), "answer", "Mexico", 0.85),
    ("the middle one", ("Japan", "United States", "Mexico"), "answer", "United States", 0.85),
    ("number two", ("Austin", "Dallas"), "answer", "Dallas", 0.85),
    ("um it's Dallas", ("Austin", "Dallas"), "answer", "Dallas", 0.9),
    ("America", ("Japan", "United States", "Mexico"), "answer", "United States", 0.9),
    ("the USA", ("Japan", "United States", "Mexico"), "answer", "United States", 0.9),
    ("Great Britain", ("Japan", "United Kingdom", "Brazil"), "answer", "United Kingdom", 0.9),
    ("Austen", ("Austin", "Dallas"), "answer", "Austin", 0.9),
    ("water", ("land", "water"), "answer", "water", 0.9),
    ("its an ocean", ("ocean", "mountain"), "answer", "ocean", 0.9),
    ("north america", ("North America", "South America"), "answer", "North America", 0.9),
    ("Kyro", ("Alexandria", "Cairo"), "answer", "Cairo", 0.9),
    ("Dallas no Austin", ("Austin", "Dallas"), "answer", "Austin", 0.9),
    ("say it again", ("Austin", "Dallas"), "repeat", "", 0.9),
    ("I don't know", ("Austin", "Dallas"), "help", "", 0.9),
]


@pytest.mark.parametrize(("transcript", "choices", "intent", "candidate", "minimum"), CHOICE_PHRASINGS)
def test_rules_match_named_choices(transcript: str, choices: tuple[str, ...], intent: str, candidate: str, minimum: float) -> None:
    result = RuleInterpreter().interpret(transcript, CHOICE_NAMED, choices)
    assert (result.intent, result.candidate) == (intent, candidate)
    assert result.confidence >= minimum and result.source == "rules"
    if intent == "answer":
        assert result.candidate in choices


def test_rules_stay_unsure_or_unclear_without_a_named_choice() -> None:
    rules = RuleInterpreter()
    assert rules.interpret("banana", CHOICE_NAMED, ("Austin", "Dallas")).intent == "unclear"
    assert rules.interpret("the middle one", CHOICE_NAMED, ("Austin", "Dallas")).intent == "unclear"
    assert rules.interpret("the third one", CHOICE_NAMED, ("Austin", "Dallas")).intent == "unclear"
    both = rules.interpret("Austin or Dallas", CHOICE_NAMED, ("Austin", "Dallas"))
    assert both.intent == "answer" and both.confidence < 0.8
    extra = rules.interpret("Austin Texas", CHOICE_NAMED, ("Austin", "Dallas"))
    assert extra.candidate == "Austin" and extra.confidence < 0.8
    # Place names: the bank-wide capital list, aliases, and close spellings; no ordinals.
    forms = accepted_forms(PLACE_NAME)
    assert rules.interpret("washington dc", PLACE_NAME, forms).candidate == "Washington DC"
    assert rules.interpret("saint paul", PLACE_NAME, forms).candidate == "Saint Paul"
    close = rules.interpret("Ottowa", PLACE_NAME, forms)
    assert close.candidate == "Ottawa" and close.confidence < 0.8
    assert rules.interpret("the first one", PLACE_NAME, forms).intent == "unclear"
    assert rules.interpret("Texas", PLACE_NAME, forms).intent == "unclear"


# ---- engine, mixed plan, review, dashboards, export -------------------------------------


def make_engine(path: Path, **kwargs):
    return LessonEngine(database=ProgressDatabase(path), robot=MockRobot(), speech_output=BrowserTextOrAudio(), random_seed=17, **kwargs)


def test_standalone_geography_session_scores_hints_and_persists(tmp_path: Path) -> None:
    engine = make_engine(tmp_path / "geo.db")
    state = engine.start("geo-kid", "geography")
    assert state["lesson_type"] == "geography" and state["active_domain"] == "geography"
    question = state["question"]
    assert question["domain"] == "geography" and question["visual"]["kind"] in {"picture_choice", "place_picture"}
    assert question["skill"] in CORE_SKILLS  # naming is off until a parent turns it on
    hinted = engine.hint()
    assert hinted["feedback"] == engine.session.question.hints[0]
    scored = engine.submit_answer(question["expected_answer"])
    assert scored["last_attempt"]["correct"] is True and scored["attempts"] == 1
    wrong = engine.submit_answer("banana")
    assert wrong["last_attempt"]["correct"] is False
    progress = engine.database.get_progress("geo-kid")
    assert {item.skill for item in progress} <= set(CORE_SKILLS)
    engine.stop()
    dashboard = ParentProgressRepository(engine.database).dashboard(DashboardQuery(engine.database.get_profile_by_slug("geo-kid").learner_id, "geography"))
    session = dashboard["sessions"][0]
    assert session["lesson_type"] == "geography" and session["scored"]["geography"] == {"attempts": 2, "correct_attempts": 1}
    assert {item["domain"] for item in dashboard["mastery"]} == {"geography"}


def test_curriculum_naming_flag_reaches_the_generator(tmp_path: Path) -> None:
    database = ProgressDatabase(tmp_path / "naming.db")
    learner_id = database.ensure_learner("namer")
    database.save_curriculum(learner_id, CurriculumConfiguration(geography_naming=True))
    engine = LessonEngine(database=database, robot=MockRobot(), speech_output=BrowserTextOrAudio(), random_seed=2)
    engine.start("namer", "geography")
    assert NAMING_SKILL in engine.question_generators["geography"].skills
    engine.stop()
    engine.start("someone-else", "geography")
    assert NAMING_SKILL not in engine.question_generators["geography"].skills


def test_mixed_geography_segment_is_optional_ordered_and_reviewed(tmp_path: Path) -> None:
    plan = MixedLessonPlan(math_items=1, phonics_items=1, geography_items=2, asl_items=1, review_items=3, seed=13, breaks_after=("geography",))
    assert plan.active_segments() == ("math", "phonics", "geography", "asl")
    assert plan.public_dict()["segment_lengths"]["geography"] == 2
    with pytest.raises(ValueError, match="no items"):
        MixedLessonPlan(geography_items=0, breaks_after=("geography",))
    with pytest.raises(ValueError, match="geography_items"):
        MixedLessonPlan(geography_items=11)
    engine = make_engine(tmp_path / "mixed.db")
    state = engine.start("mixer", "mixed", plan)
    segments: list[str] = []
    for _ in range(40):
        if state["state"] is SessionState.SESSION_SUMMARY:
            break
        if state["state"] in {SessionState.SEGMENT_TRANSITION, SessionState.BREAK, SessionState.REVIEW_INTRODUCTION}:
            state = engine.continue_lesson()
        elif state["state"] is SessionState.WAITING_FOR_ANSWER:
            segments.append(state["current_segment"])
            if state["active_domain"] == "geography":
                state = engine.submit_answer("not-a-place")  # wrong: eligible for review
            else:
                state = engine.submit_answer(state["question"]["expected_answer"])
        elif state["state"] is SessionState.WAITING_FOR_CONFIRMATION:
            state = engine.skip()
    assert state["state"] is SessionState.SESSION_SUMMARY
    assert segments[:4] == ["math", "phonics", "geography", "geography"]
    summary = state["mixed_summary"]
    assert summary["segments"]["completed"]["geography"] == 2
    assert summary["scored"]["geography"] == {"attempts": 4, "correct_attempts": 0}  # 2 core + 2 reviewed
    assert [item["domain"] for item in summary["review"]["queue"]][:2] == ["geography", "geography"]
    assert "maps" in state["feedback"]
    transitions = [item for item in state["event_log"] if item["event"] == "segment_transition"]
    assert [item["next_segment"] for item in transitions] == ["math", "phonics", "geography"]
    assert any(item["event"] == "break_started" and item["after_segment"] == "geography" for item in state["event_log"])
    # The default plan still skips geography entirely.
    engine.start("mixer", "mixed", MixedLessonPlan(seed=1))
    assert engine.session.mixed.plan.segment_after("phonics") == "asl"
    engine.stop()


def test_export_schema_1_2_carries_geography(tmp_path: Path) -> None:
    engine = make_engine(tmp_path / "export.db")
    engine.start("exporter", "geography")
    engine.submit_answer(engine.session.question.expected_answer)
    engine.stop()
    learner_id = engine.database.get_profile_by_slug("exporter").learner_id
    engine.database.save_curriculum(learner_id, CurriculumConfiguration(geography_items=3, geography_naming=True))
    import csv
    import io
    from zipfile import ZipFile

    with ZipFile(io.BytesIO(build_learner_export(engine.database, learner_id))) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["schema_version"] == "1.2"
        curriculum = json.loads(archive.read("curriculum.json"))
        assert curriculum["mixed"]["geography_items"] == 3 and curriculum["geography"] == {"naming": True}
        rows = list(csv.DictReader(io.StringIO(archive.read("sessions.csv").decode("utf-8"))))
        assert rows[0]["geography_attempts"] == "1" and rows[0]["geography_correct_attempts"] == "1"
        assert list(rows[0]).index("geography_attempts") == list(rows[0]).index("phonics_correct_attempts") + 1
        attempts = list(csv.DictReader(io.StringIO(archive.read("attempts.csv").decode("utf-8"))))
        assert attempts[0]["domain"] == "geography"


# ---- labels, protocol, frames, assets ----------------------------------------------------


def test_labels_protocol_and_frame_carry_geography() -> None:
    assert LESSON_LABELS["geography"] == "Map games" and SEGMENT_LABELS["geography"] == "Map games"
    assert len(LESSON_LABELS["geography"]) <= MAX_LABEL_LENGTH
    activity = DeviceActivity(domain="geography", activity_id="geography-0001", skill="flag_recognition", visual_kind="picture_choice", visual_values=["flag-japan", "Brazil", "United Kingdom", "Japan"])
    frame = DeviceFrame(revision=3, kind=FrameKind.QUESTION, lifecycle=DeviceLifecycle.COMPLETED, spoken_text="Which country is this flag?", display_text="Which country is this flag?", robot_behavior=RobotBehavior.LISTEN, activity=activity, available_lessons=[], actions=[DeviceAction.REPEAT, DeviceAction.SKIP, DeviceAction.HINT, DeviceAction.STOP])
    encoded = encode_server_message(FrameEnvelope(frame=frame))
    assert len(encoded.encode("utf-8")) < 4096 and '"picture_choice"' in encoded
    with pytest.raises(ValueError):
        DeviceActivity(domain="history")
    with pytest.raises(ValueError):
        DeviceActivity(visual_kind="picture_chance")
    choice = dict(revision=0, kind=FrameKind.LESSON_CHOICE, lifecycle=DeviceLifecycle.IDLE, spoken_text=None, display_text="x", robot_behavior=RobotBehavior.IDLE)
    with pytest.raises(ValueError):
        DeviceFrame(**choice, available_lessons=["math", "phonics", "geography", "asl", "mixed", "math"])
    with pytest.raises(ValueError):
        DeviceFrame(**choice, available_lessons=["math", "math"])
    DeviceFrame(**choice, available_lessons=["math", "phonics", "geography", "asl", "mixed"])


def test_frames_map_geography_visuals_and_every_frame_fits(tmp_path: Path) -> None:
    engine = make_engine(tmp_path / "frames.db")
    engine.start("framed", "geography")
    seen: set[str] = set()
    for _ in range(30):
        snapshot = engine.snapshot(developer=False)
        frame = frame_from_snapshot(snapshot, enabled_lessons=["math", "phonics", "geography", "asl", "mixed"])
        assert frame.activity is not None and frame.activity.domain == "geography"
        values = frame.activity.visual_values
        assert values[0] in picture_names()
        if frame.activity.visual_kind == "picture_choice":
            assert list(values[1:]) == snapshot["question"]["visual"]["choices"]
        seen.add(frame.activity.visual_kind)
        assert len(encode_server_message(FrameEnvelope(frame=frame)).encode("utf-8")) <= 4096
        assert "session_seed" not in encode_server_message(FrameEnvelope(frame=frame))
        engine.submit_answer("nope")
    assert seen == {"picture_choice"}


def test_every_bank_picture_exists_on_both_surfaces_with_provenance() -> None:
    web_manifest = json.loads((STATIC / "landmark-photos.json").read_text(encoding="utf-8"))
    for entry in web_manifest["assets"]:
        assert entry["license_short"] in {"CC0", "Public domain"}, entry["title"]
        assert entry["page_url"].startswith("https://commons.wikimedia.org/")
        path = STATIC / entry["file"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == entry["sha256"], entry["file"]
    firmware = json.loads((FIRMWARE / "assets" / "GEOGRAPHY_PROVENANCE.json").read_text(encoding="utf-8"))
    natural_earth = firmware["sources"]["natural_earth"]
    assert natural_earth["license"] == "Public domain" and re.fullmatch(r"[0-9a-f]{40}", natural_earth["commit"])
    for item in natural_earth["files"].values():
        assert re.fullmatch(r"[0-9a-f]{64}", item["sha256"]) and item["url"].startswith("https://")
    assert firmware["sources"]["noto_color_emoji"]["license"].startswith("SIL Open Font License")
    by_name = {asset["name"]: asset for asset in firmware["assets"]}
    for name in picture_names():
        asset = by_name[name]
        board = ROOT / asset["output"]
        assert board.is_file() and hashlib.sha256(board.read_bytes()).hexdigest() == asset["output_sha256"], name
        width, height = int(asset["width"]), int(asset["height"])
        assert 8 <= width <= 120 and 8 <= height <= 120
        expected = 1024 + width * height if asset["kind"] == "image" else width * height
        assert board.stat().st_size == expected == int(asset["bytes"]), name
        web = STATIC / asset["web_file"]
        assert web.is_file() and hashlib.sha256(web.read_bytes()).hexdigest() == asset["web_sha256"], name
        assert asset["source"] in {"natural_earth", "noto_color_emoji", "wikimedia_commons"}
        if asset["kind"] == "map":
            assert by_name["map-world"]["kind"] == "mask"
    generated = (FIRMWARE / "main" / "generated" / "geo_assets.c").read_text(encoding="utf-8")
    cmake = (FIRMWARE / "main" / "CMakeLists.txt").read_text(encoding="utf-8")
    for name in (*picture_names(), "map-world"):
        assert f'"{name}"' in generated and f'"assets/geography/{name}.bin"' in cmake, name
    assert "LV_IMG_CF_INDEXED_8BIT" in generated and "LV_IMG_CF_ALPHA_8BIT" in generated
    # Nothing in the static directory is a stray: every file is a bank picture, a photo manifest, or the world base.
    allowed = {f"{name}.png" for name in picture_names()} | {f"{name}.jpg" for name in picture_names() if name.startswith("landmark-")} | {"map-world.png", "landmark-photos.json"}
    assert {path.name for path in STATIC.iterdir()} <= allowed


def test_api_child_config_curriculum_and_session_start_with_geography(tmp_path: Path) -> None:
    app = create_app(Settings(database_path=tmp_path / "api.db", display_adapter="emulator"))
    with TestClient(app) as client:
        config = client.get("/api/child/config").json()
        assert "geography" in config["curriculum"]["enabled_lessons"] and config["labels"]["lessons"]["geography"] == "Map games"
        learner = client.get("/api/parent/profiles").json()["active_profile_id"]
        saved = client.put(
            f"/api/parent/learners/{learner}/curriculum",
            json={"enabled_lessons": ["math", "geography", "mixed"], "default_lesson": "geography",
                  "mixed": {"math_items": 1, "phonics_items": 1, "geography_items": 2, "asl_items": 1, "review_items": 0, "breaks_after": ["geography"]},
                  "geography": {"naming": True}},
        ).json()
        assert saved["mixed"]["geography_items"] == 2 and saved["geography"] == {"naming": True}
        bad = client.put(
            f"/api/parent/learners/{learner}/curriculum",
            json={"enabled_lessons": ["geography", "math"], "default_lesson": "math",
                  "mixed": {"math_items": 1, "phonics_items": 1, "asl_items": 1, "review_items": 0, "breaks_after": []}},
        )
        assert bad.status_code == 409
        started = client.post("/api/session/start?developer=true", json={}).json()
        assert started["lesson_type"] == "geography" and started["question"]["domain"] == "geography"
        frame = client.get("/api/device/frame").json()["frame"]
        assert frame["activity"]["domain"] == "geography"
        dashboard = client.get(f"/api/parent/learners/{learner}/dashboard?lesson_type=geography").json()
        assert dashboard["filters"]["lesson_type"] == "geography"
        client.post("/api/session/stop")
        stopped = client.get("/api/state").json()
        revision = stopped["presentation"]["active"]["revision"]
        for action in ("start", "complete"):
            client.post("/api/presentation/ack", json={"revision": revision, "action": action, "client_id": "geo-test"})
        summary = client.get("/api/device/frame").json()["frame"]
        assert summary["kind"] == "session_summary" and summary["available_lessons"] == ["math", "geography", "mixed"]
