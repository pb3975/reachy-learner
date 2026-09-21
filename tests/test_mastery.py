from reachy_learning.progress.mastery import update_mastery


def test_mastery_rule_is_bounded_and_inspectable() -> None:
    assert update_mastery(0.0, True) == 0.12
    assert update_mastery(0.12, False) == 0.07
    assert update_mastery(0.98, True) == 1.0
    assert update_mastery(0.02, False) == 0.0

