"""Answer interpreter: deterministic rules, model fallback and scrubbing, no scoring."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading
import time
from typing import Any

import pytest

from reachy_learning.config import Settings
from reachy_learning.curriculum.math.questions import MathQuestionGenerator
from reachy_learning.curriculum.phonics.questions import PhonicsQuestionGenerator
from reachy_learning.curriculum.shapes import (
    BEGINNING_SOUND,
    CVC_WORD,
    LETTER,
    LETTER_SOUND,
    NUMBER_0_10,
    NUMBER_0_20,
    SHAPES,
    accepted_forms,
    answer_shape,
    echo_candidates,
    spoken_candidate,
)
from reachy_learning.audio.cache import split_sentences
from reachy_learning.curriculum.utterances import VOICE_NUDGES, VOICE_RETRY, enumerate_spoken_sentences, voice_confirm_line, voice_echo_line
from reachy_learning.speech.interpret import (
    FakeInterpreter,
    Interpretation,
    InterpreterError,
    MuseSparkInterpreter,
    RuleInterpreter,
    RulesFirstInterpreter,
    interpret_yes_no,
)


KEY = "test-only-model-key-0123456789"


# ---- shapes --------------------------------------------------------------------


def test_every_curriculum_question_has_a_shape_whose_forms_exclude_nothing_specific() -> None:
    math = MathQuestionGenerator(seed=3)
    phonics = PhonicsQuestionGenerator(seed=3)
    math_shapes = set()
    for _ in range(24):
        question = math.next_question()
        shape = answer_shape(question)
        assert shape in {NUMBER_0_10, NUMBER_0_20}
        math_shapes.add(shape)
        assert question.expected_answer in accepted_forms(shape)
    # Every math skill uses the tightest number shape that holds its answers.
    assert math_shapes == {NUMBER_0_10, NUMBER_0_20}
    seen = set()
    for _ in range(24):
        question = phonics.next_question()
        shape = answer_shape(question)
        assert shape in {LETTER, LETTER_SOUND, BEGINNING_SOUND, CVC_WORD}
        seen.add(shape)
        forms = accepted_forms(shape)
        if shape == CVC_WORD:
            assert set(question.expected_answer) <= set(forms)
        else:
            assert question.expected_answer in forms
    assert seen == {LETTER, LETTER_SOUND, BEGINNING_SOUND, CVC_WORD}
    assert answer_shape(object()) is None
    with pytest.raises(ValueError):
        accepted_forms("essay")
    assert spoken_candidate("5", NUMBER_0_10) == "five" and spoken_candidate("CAT", CVC_WORD) == "C, A, T"
    assert spoken_candidate("14", NUMBER_0_20) == "fourteen"
    assert accepted_forms(NUMBER_0_20)[-1] == "20" and len(accepted_forms(NUMBER_0_20)) == 21
    assert spoken_candidate("b", LETTER_SOUND) == "B" and spoken_candidate("buh", LETTER_SOUND) == "buh"


def test_voice_lines_are_cached_sentences() -> None:
    sentences = set(enumerate_spoken_sentences())
    for candidate, shape in echo_candidates():
        assert voice_echo_line(candidate, shape) in sentences
        assert voice_confirm_line(candidate, shape) in sentences
    for line in (*VOICE_NUDGES.values(), VOICE_RETRY):
        assert set(split_sentences(line)) <= sentences
    assert set(VOICE_NUDGES) == set(SHAPES)


# ---- rules ---------------------------------------------------------------------


CHILD_PHRASINGS = [
    # (transcript, shape, intent, candidate, at least this confidence)
    ("five", NUMBER_0_10, "answer", "5", 0.9),
    ("5", NUMBER_0_10, "answer", "5", 0.9),
    ("um five", NUMBER_0_10, "answer", "5", 0.9),
    ("I think it's five", NUMBER_0_10, "answer", "5", 0.9),
    ("um I think its seven", NUMBER_0_10, "answer", "7", 0.9),
    ("it's a 7", NUMBER_0_10, "answer", "7", 0.9),
    ("the answer is ten", NUMBER_0_10, "answer", "10", 0.9),
    ("maybe three", NUMBER_0_10, "answer", "3", 0.9),
    ("is it two", NUMBER_0_10, "answer", "2", 0.9),
    ("two!", NUMBER_0_10, "answer", "2", 0.9),
    ("five please", NUMBER_0_10, "answer", "5", 0.9),
    ("hey reachy it's nine", NUMBER_0_10, "answer", "9", 0.9),
    ("zero", NUMBER_0_10, "answer", "0", 0.9),
    ("three, no wait, four", NUMBER_0_10, "answer", "4", 0.9),
    ("two I mean three", NUMBER_0_10, "answer", "3", 0.9),
    ("for", NUMBER_0_10, "answer", "4", 0.8),
    ("say it again", NUMBER_0_10, "repeat", "", 0.9),
    ("what?", NUMBER_0_10, "repeat", "", 0.9),
    ("again", NUMBER_0_10, "repeat", "", 0.9),
    ("one more time", LETTER, "repeat", "", 0.9),
    ("huh", NUMBER_0_10, "repeat", "", 0.9),
    ("can you say it again", CVC_WORD, "repeat", "", 0.9),
    ("what did you say", CVC_WORD, "repeat", "", 0.9),
    ("I don't know", NUMBER_0_10, "help", "", 0.9),
    ("dunno", NUMBER_0_10, "help", "", 0.9),
    ("help me", LETTER, "help", "", 0.9),
    ("I forgot", LETTER, "help", "", 0.9),
    ("I need help", CVC_WORD, "help", "", 0.9),
    ("give me a hint", NUMBER_0_10, "help", "", 0.9),
    ("um I'm not sure", NUMBER_0_10, "help", "", 0.9),
    ("bee", LETTER, "answer", "B", 0.9),
    ("B", LETTER, "answer", "B", 0.9),
    ("the letter b", LETTER, "answer", "B", 0.9),
    ("it's em", LETTER, "answer", "M", 0.9),
    ("ess", LETTER, "answer", "S", 0.9),
    ("tee", LETTER, "answer", "T", 0.9),
    ("buh", LETTER_SOUND, "answer", "buh", 0.9),
    ("the sound is tuh", LETTER_SOUND, "answer", "tuh", 0.9),
    ("mmmm", LETTER_SOUND, "answer", "mmm", 0.9),
    ("ssss", LETTER_SOUND, "answer", "sss", 0.9),
    ("bee", LETTER_SOUND, "answer", "bee", 0.9),
    ("kuh", BEGINNING_SOUND, "answer", "kuh", 0.9),
    ("c", BEGINNING_SOUND, "answer", "C", 0.9),
    ("see", BEGINNING_SOUND, "answer", "see", 0.9),
    ("duh", BEGINNING_SOUND, "answer", "duh", 0.9),
    ("C, A, T", CVC_WORD, "answer", "CAT", 0.9),
    ("see ay tee", CVC_WORD, "answer", "CAT", 0.9),
    ("c... a... t", CVC_WORD, "answer", "CAT", 0.9),
    ("c c a t", CVC_WORD, "answer", "CAT", 0.8),
    ("b a start over s u n", CVC_WORD, "answer", "SUN", 0.9),
    ("d, o, g", CVC_WORD, "answer", "DOG", 0.9),
    ("see", CVC_WORD, "answer", "C", 0.8),
    ("A", CVC_WORD, "answer", "A", 0.8),
    ("bah", LETTER_SOUND, "answer", "buh", 0.9),
    ("hmm", LETTER_SOUND, "answer", "mmm", 0.8),
    ("um", LETTER_SOUND, "answer", "mmm", 0.8),
    ("cuh", BEGINNING_SOUND, "answer", "kuh", 0.9),
    ("kah", BEGINNING_SOUND, "answer", "kuh", 0.9),
]

UNSURE_PHRASINGS = [
    ("four... um... five", NUMBER_0_10, "5"),
    ("five or six", NUMBER_0_10, "6"),
    ("cat", CVC_WORD, "CAT"),
    ("dog", CVC_WORD, "DOG"),
    ("seven bananas", NUMBER_0_10, "7"),
]

UNCLEAR_PHRASINGS = [("banana", NUMBER_0_10), ("um", NUMBER_0_10), ("", LETTER), ("[BLANK_AUDIO]", NUMBER_0_10), ("the", CVC_WORD), ("banana", LETTER_SOUND), ("hmm", NUMBER_0_10), ("um", CVC_WORD)]


@pytest.mark.parametrize(("transcript", "shape", "intent", "candidate", "minimum"), CHILD_PHRASINGS)
def test_rules_understand_child_phrasings(transcript: str, shape: str, intent: str, candidate: str, minimum: float) -> None:
    result = RuleInterpreter().interpret(transcript, shape, accepted_forms(shape))
    assert (result.intent, result.candidate) == (intent, candidate)
    assert result.confidence >= minimum and result.source == "rules"
    assert result == RuleInterpreter().interpret(transcript, shape, accepted_forms(shape))


@pytest.mark.parametrize(("transcript", "shape", "candidate"), UNSURE_PHRASINGS)
def test_rules_report_low_confidence_when_unsure(transcript: str, shape: str, candidate: str) -> None:
    result = RuleInterpreter().interpret(transcript, shape, accepted_forms(shape))
    assert result.intent == "answer" and result.candidate == candidate
    assert result.confidence < 0.8


@pytest.mark.parametrize(("transcript", "shape"), UNCLEAR_PHRASINGS)
def test_rules_return_unclear_without_guessing(transcript: str, shape: str) -> None:
    result = RuleInterpreter().interpret(transcript, shape, accepted_forms(shape))
    assert result.intent == "unclear" and result.candidate == "" and result.confidence == 0.0


def test_rules_are_bounded_and_candidates_stay_inside_the_accepted_forms() -> None:
    assert len(CHILD_PHRASINGS) >= 40
    with pytest.raises(ValueError):
        RuleInterpreter().interpret("x" * 321, NUMBER_0_10, accepted_forms(NUMBER_0_10))
    with pytest.raises(ValueError):
        RuleInterpreter().interpret("five", "essay", ())
    # A shape's forms never leak into another shape: "five" is not a letter.
    assert RuleInterpreter().interpret("five", LETTER, accepted_forms(LETTER)).intent == "unclear"
    for transcript, shape, *_ in CHILD_PHRASINGS:
        result = RuleInterpreter().interpret(transcript, shape, accepted_forms(shape))
        if result.intent == "answer" and shape != CVC_WORD:
            assert result.candidate in accepted_forms(shape)
    with pytest.raises(ValueError):
        Interpretation("answer", "")
    with pytest.raises(ValueError):
        Interpretation("answer", "5", 1.5)
    with pytest.raises(ValueError):
        Interpretation("guess", "5", 0.5)
    with pytest.raises(ValueError):
        Interpretation("answer", "5", 0.5, "muse")


@pytest.mark.parametrize(
    ("transcript", "verdict"),
    [("yes", "yes"), ("yeah", "yes"), ("yep!", "yes"), ("um yes", "yes"), ("that's right", "yes"), ("uh huh", "unclear"), ("mhm", "yes"),
     ("no", "no"), ("nope", "no"), ("no no", "no"), ("wrong", "no"), ("I didn't", "no"), ("yes no", "unclear"), ("five", "unclear"), ("", "unclear")],
)
def test_yes_no_rules(transcript: str, verdict: str) -> None:
    assert interpret_yes_no(transcript) == verdict


# ---- model fallback ---------------------------------------------------------------


class FakeModelServer:
    """Loopback stand-in for the Meta chat completions endpoint."""

    def __init__(self, *, reply: dict[str, Any] | str | None = None, status: int = 200, delay: float = 0.0) -> None:
        self.reply = reply
        self.status = status
        self.delay = delay
        self.requests: list[dict[str, Any]] = []
        self.headers: list[dict[str, str]] = []
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:  # noqa: D401 - silence
                pass

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length))
                server.requests.append(body)
                server.headers.append({key.lower(): value for key, value in self.headers.items()})
                if server.delay:
                    time.sleep(server.delay)
                if server.status != 200:
                    payload = json.dumps({"error": {"message": f"bad request for Bearer {KEY} at https://api.example"}}).encode()
                    self.send_response(server.status)
                else:
                    content = server.reply if isinstance(server.reply, str) or server.reply is None else json.dumps(server.reply)
                    payload = json.dumps({
                        "id": "x", "object": "chat.completion", "created": 1, "model": "muse-spark-1.3",
                        "choices": [{"index": 0, "finish_reason": "stop" if content else "length", "logprobs": None,
                                     "message": {"role": "assistant", "content": content, "refusal": None}}],
                        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                    }).encode()
                    self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}/v1/chat/completions"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()


@pytest.fixture
def model_server():
    created: list[FakeModelServer] = []

    def factory(**kwargs: Any) -> FakeModelServer:
        instance = FakeModelServer(**kwargs)
        created.append(instance)
        return instance

    yield factory
    for instance in created:
        instance.stop()


def test_model_request_shape_and_normalized_reply(model_server) -> None:
    server = model_server(reply={"intent": "answer", "candidate": "five", "confidence": 0.9})
    interpreter = MuseSparkInterpreter(api_key=KEY, url=server.url, timeout_seconds=2.0)
    result = interpreter.interpret("um fi... five-ish", NUMBER_0_10, accepted_forms(NUMBER_0_10))
    assert result == Interpretation("answer", "5", 0.9, "model")
    body = server.requests[0]
    assert body["model"] == "muse-spark-1.3" and body["max_tokens"] <= 2000 and body["temperature"] == 0
    assert body["response_format"]["type"] == "json_schema"
    assert body["messages"][0]["role"] == "system" and "Never guess which value is correct" in body["messages"][0]["content"]
    user = json.loads(body["messages"][1]["content"])
    assert user == {"transcript": "um fi... five-ish", "answer_shape": NUMBER_0_10, "acceptable_values": list(accepted_forms(NUMBER_0_10))}
    assert server.headers[0]["authorization"] == f"Bearer {KEY}"
    described = json.dumps(interpreter.describe())
    assert KEY not in described and interpreter.describe()["calls"] == 1 and interpreter.describe()["failures"] == 0
    assert interpreter.describe()["response_shape"]["choices"][0]["message"]["content"] == "str"


def test_model_candidates_outside_the_forms_become_unclear_and_spelling_is_joined(model_server) -> None:
    server = model_server(reply={"intent": "answer", "candidate": "eleven", "confidence": 0.99})
    interpreter = MuseSparkInterpreter(api_key=KEY, url=server.url)
    assert interpreter.interpret("eleven", NUMBER_0_10, accepted_forms(NUMBER_0_10)) == Interpretation("unclear", "", 0.0, "model")
    server = model_server(reply={"intent": "answer", "candidate": "c a t", "confidence": 0.8})
    interpreter = MuseSparkInterpreter(api_key=KEY, url=server.url)
    assert interpreter.interpret("cat", CVC_WORD, accepted_forms(CVC_WORD)) == Interpretation("answer", "CAT", 0.8, "model")
    server = model_server(reply={"intent": "repeat", "candidate": "", "confidence": 2.0})
    interpreter = MuseSparkInterpreter(api_key=KEY, url=server.url)
    assert interpreter.interpret("hm what", LETTER, accepted_forms(LETTER)) == Interpretation("repeat", "", 1.0, "model")


def test_model_failures_are_bounded_scrubbed_and_fall_back_to_rules(model_server) -> None:
    server = model_server(status=429)
    interpreter = MuseSparkInterpreter(api_key=KEY, url=server.url)
    with pytest.raises(InterpreterError) as excinfo:
        interpreter.interpret("five", NUMBER_0_10, accepted_forms(NUMBER_0_10))
    assert KEY not in str(excinfo.value) and "api.example" not in str(excinfo.value) and "429" in str(excinfo.value)
    assert interpreter.describe()["failures"] == 1 and KEY not in json.dumps(interpreter.describe())

    server = model_server(reply=None)  # ran out of tokens: no content
    with pytest.raises(InterpreterError, match="not usable"):
        MuseSparkInterpreter(api_key=KEY, url=server.url).interpret("five", NUMBER_0_10, accepted_forms(NUMBER_0_10))
    server = model_server(reply="not json {")
    with pytest.raises(InterpreterError, match="not usable"):
        MuseSparkInterpreter(api_key=KEY, url=server.url).interpret("five", NUMBER_0_10, accepted_forms(NUMBER_0_10))

    slow = model_server(reply={"intent": "answer", "candidate": "6", "confidence": 0.9}, delay=1.5)
    started = time.monotonic()
    with pytest.raises(InterpreterError, match="failed"):
        MuseSparkInterpreter(api_key=KEY, url=slow.url, timeout_seconds=0.5).interpret("um six", NUMBER_0_10, accepted_forms(NUMBER_0_10))
    assert time.monotonic() - started < 1.4  # one attempt, no retry

    # Rules first: a sure rule never calls the model; an unsure one does and any failure keeps the rules result.
    failing = model_server(status=500)
    model = MuseSparkInterpreter(api_key=KEY, url=failing.url)
    combined = RulesFirstInterpreter(RuleInterpreter(), model, sure_threshold=0.8)
    assert combined.interpret("five", NUMBER_0_10, accepted_forms(NUMBER_0_10)).source == "rules"
    assert model.calls == 0
    unsure = combined.interpret("four... um... five", NUMBER_0_10, accepted_forms(NUMBER_0_10))
    assert model.calls == 1 and unsure == Interpretation("answer", "5", 0.5, "rules")
    good = model_server(reply={"intent": "answer", "candidate": "4", "confidence": 0.85})
    combined = RulesFirstInterpreter(RuleInterpreter(), MuseSparkInterpreter(api_key=KEY, url=good.url), sure_threshold=0.8)
    assert combined.interpret("four... um... five", NUMBER_0_10, accepted_forms(NUMBER_0_10)) == Interpretation("answer", "4", 0.85, "model")
    assert combined.describe()["model_used"] == 1 and KEY not in json.dumps(combined.describe())
    # Without a model the residue stays with the rules.
    assert RulesFirstInterpreter(RuleInterpreter(), None).interpret("banana", NUMBER_0_10, accepted_forms(NUMBER_0_10)).intent == "unclear"


def test_model_validation_and_settings() -> None:
    for kwargs in ({"api_key": ""}, {"api_key": "has space"}, {"api_key": KEY, "url": "http://api.meta.ai"},
                   {"api_key": KEY, "timeout_seconds": 60}, {"api_key": KEY, "max_tokens": 4}, {"api_key": KEY, "model": "muse-spark-contributor"}):
        with pytest.raises(ValueError):
            MuseSparkInterpreter(**kwargs)
    fake = FakeInterpreter([Interpretation("help")])
    assert fake.interpret("x", LETTER, accepted_forms(LETTER)).intent == "help"
    assert fake.interpret("bee", LETTER, accepted_forms(LETTER)).candidate == "B"  # falls through to rules
    assert fake.calls[1][1] == LETTER
    with pytest.raises(ValueError, match="ANSWER_INTERPRETER"):
        Settings(database_path="/tmp/unused.db", answer_interpreter="muse_spark")
    with pytest.raises(ValueError, match="answer_interpreter"):
        Settings(database_path="/tmp/unused.db", answer_interpreter="gpt")
    with pytest.raises(ValueError, match="auto_listen"):
        Settings(database_path="/tmp/unused.db", auto_listen="yes")
    with pytest.raises(ValueError, match="voice_confirmation"):
        Settings(database_path="/tmp/unused.db", voice_confirmation="shout")
    with pytest.raises(ValueError, match="threshold"):
        Settings(database_path="/tmp/unused.db", voice_confidence_threshold=1.5)
    with pytest.raises(ValueError, match="contributor"):
        Settings(database_path="/tmp/unused.db", muse_spark_model="muse-spark-contributor")
    settings = Settings(database_path="/tmp/unused.db", answer_interpreter="muse_spark", muse_api_key=KEY, auto_listen="on", voice_confirmation="voice")
    assert settings.auto_listen == "on" and settings.voice_confirmation == "voice" and KEY not in repr(settings)
