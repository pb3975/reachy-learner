from reachy_learning.curriculum.math import MathQuestion, MathQuestionGenerator
from reachy_learning.curriculum.math.questions import MAX_PICTURE_COUNT


def test_math_question_scoring_is_deterministic() -> None:
    question = MathQuestion(
        question_id="test-1",
        skill="addition_within_5",
        prompt="What is 2 + 2?",
        expected_answer="4",
    )

    assert question.is_correct("4")
    assert question.is_correct(" four ")
    assert not question.is_correct("5")


MATH_SKILLS = {
    "number_identification",
    "counting",
    "larger_number",
    "addition_within_5",
    "subtraction_within_5",
    "visual_quantity",
    "addition_within_10",
    "subtraction_within_10",
    "one_more",
    "one_less",
    "smallest_number",
    "number_pattern",
}


def test_generator_covers_every_math_skill_in_a_repeatable_shuffled_cycle() -> None:
    first = MathQuestionGenerator(seed=11)
    second = MathQuestionGenerator(seed=11)
    first_questions = [first.next_question() for _ in range(len(MATH_SKILLS))]
    second_questions = [second.next_question() for _ in range(len(MATH_SKILLS))]

    assert first_questions == second_questions
    # One cycle asks every skill exactly once, in a seed-determined order.
    assert [question.skill for question in first_questions] != sorted(MATH_SKILLS)
    assert {question.skill for question in first_questions} == MATH_SKILLS
    assert len({question.skill for question in first_questions}) == len(first_questions)


def test_math_numbers_reach_twenty_and_pictures_stop_at_fifteen() -> None:
    generator = MathQuestionGenerator(seed=5)
    counts: list[int] = []
    answers: list[int] = []
    for _ in range(600):
        question = generator.next_question()
        answers.append(int(question.expected_answer))
        visual = question.visual or {}
        if visual.get("kind") == "objects":
            counts.append(int(visual["count"]))
    assert max(answers) == 20 and min(answers) == 0
    assert counts and max(counts) == MAX_PICTURE_COUNT and MAX_PICTURE_COUNT == 15


def test_no_two_consecutive_questions_share_a_prompt_or_an_answer() -> None:
    generator = MathQuestionGenerator(seed=23)
    previous = None
    for _ in range(300):
        question = generator.next_question()
        if previous is not None:
            assert question.prompt != previous.prompt
            assert question.expected_answer != previous.expected_answer
        previous = question

