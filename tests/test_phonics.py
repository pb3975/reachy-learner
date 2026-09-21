from string import ascii_uppercase

from reachy_learning.curriculum.phonics import PhonicsQuestionGenerator
from reachy_learning.curriculum.phonics.questions import _LETTERS, _WORDS


PHONICS_SKILLS = {
    "letter_recognition",
    "letter_sounds",
    "beginning_sounds",
    "cvc_spelling",
    "vowel_sounds",
    "rhyming_words",
}


def _questions_for_one_content_cycle(seed: int = 19, cycles: int = 4):
    generator = PhonicsQuestionGenerator(seed=seed)
    return [generator.next_question() for _ in range(len(PHONICS_SKILLS) * cycles)]


def test_phonics_generator_is_repeatable_and_covers_required_skills() -> None:
    first = _questions_for_one_content_cycle()
    second = _questions_for_one_content_cycle()

    assert first == second
    assert [question.question_id for question in first] == [
        f"phonics-{number:04d}" for number in range(1, len(first) + 1)
    ]
    assert {question.skill for question in first} == PHONICS_SKILLS
    # Each cycle covers every skill once before any of them repeats.
    for start in range(0, len(first), len(PHONICS_SKILLS)):
        cycle = first[start:start + len(PHONICS_SKILLS)]
        assert {question.skill for question in cycle} == PHONICS_SKILLS
    spelled = {q.expected_answer for q in first if q.skill == "cvc_spelling"}
    assert {"CAT", "DOG", "SUN"} <= {word.word for word in _WORDS}
    assert spelled <= {word.word for word in _WORDS}


def test_phonics_bank_covers_the_alphabet_and_twelve_or_more_cvc_words() -> None:
    assert [item.letter for item in _LETTERS] == list(ascii_uppercase)
    assert len(_WORDS) >= 12
    assert {item.vowel for item in _WORDS} == {"a", "e", "i", "o", "u"}
    for item in _LETTERS:
        assert item.sound and item.example and item.emoji
        assert item.sound in item.sound_aliases or item.sound_aliases
        assert item.letter.lower() in {alias.lower() for alias in item.sound_aliases}
    for word in _WORDS:
        assert len(word.word) == 3 and word.word.isupper() and word.emoji
        assert word.beginning_sound == word.word[0]


def test_every_letter_and_word_makes_a_scorable_question() -> None:
    generator = PhonicsQuestionGenerator(seed=41)
    questions = [generator.next_question() for _ in range(1500)]
    letters = {q.expected_answer for q in questions if q.skill == "letter_recognition"}
    sounds = {q.expected_answer for q in questions if q.skill == "letter_sounds"}
    words = {q.expected_answer for q in questions if q.skill == "cvc_spelling"}
    assert letters == set(ascii_uppercase)
    assert sounds == {item.sound for item in _LETTERS}
    assert words == {item.word for item in _WORDS}
    for question in questions:
        assert question.is_correct(question.expected_answer)
        for alias in question.accepted_answers:
            assert question.is_correct(alias)


def test_phonics_answer_aliases_are_exact_and_deterministic() -> None:
    questions = _questions_for_one_content_cycle(seed=5)
    letter_sound = next(q for q in questions if q.skill == "letter_sounds")
    beginning_sound = next(q for q in questions if q.skill == "beginning_sounds")
    cvc_words = [q for q in questions if q.skill == "cvc_spelling"]

    assert letter_sound.is_correct(letter_sound.expected_answer.upper())
    assert letter_sound.is_correct(f"  {letter_sound.accepted_answers[0]}!  ")
    assert not letter_sound.is_correct("zebra")

    assert beginning_sound.is_correct(beginning_sound.expected_answer.lower())
    assert beginning_sound.is_correct(beginning_sound.accepted_answers[0])
    assert not beginning_sound.is_correct("sh")

    for question in cvc_words:
        assert question.is_correct(f"  {question.expected_answer.lower()}. ")
        assert question.is_correct(question.accepted_answers[0])
        assert not question.is_correct(f"{question.expected_answer}S")


def test_every_phonics_question_has_finite_progressive_hints() -> None:
    for question in _questions_for_one_content_cycle():
        assert len(question.hints) >= 2
        assert all(hint.strip() for hint in question.hints)
        assert len(set(question.hints)) == len(question.hints)
