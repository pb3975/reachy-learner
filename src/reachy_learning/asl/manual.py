from .recognizer import ASLRecognizer


class ManualConfirmationRecognizer(ASLRecognizer):
    def __init__(self) -> None:
        self._is_confirmed = False

    def confirm(self) -> None:
        self._is_confirmed = True

    def confirmed(self, expected_letter: str) -> bool:
        result, self._is_confirmed = self._is_confirmed, False
        return result

