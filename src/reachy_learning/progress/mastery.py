CORRECT_GAIN = 0.12
INCORRECT_PENALTY = 0.05


def update_mastery(current_score: float, correct: bool) -> float:
    """Apply the intentionally simple V0 mastery rule, bounded to [0, 1]."""
    change = CORRECT_GAIN if correct else -INCORRECT_PENALTY
    return round(min(1.0, max(0.0, current_score + change)), 2)

