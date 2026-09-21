from __future__ import annotations

from dataclasses import asdict, dataclass
from string import ascii_uppercase
from typing import Any


@dataclass(frozen=True, slots=True)
class MovementMetadata:
    kind: str
    cue: str | None = None
    path: str | None = None

    @property
    def is_moving(self) -> bool:
        return self.kind != "static"


@dataclass(frozen=True, slots=True)
class ASLReferenceCard:
    activity_id: str
    letter: str
    asset_path: str
    instruction: str
    alt_text: str
    movement: MovementMetadata

    def public_dict(self) -> dict[str, Any]:
        return {
            "id": self.activity_id,
            "letter": self.letter,
            "asset": self.asset_path,
            "instruction": self.instruction,
            "alt_text": self.alt_text,
            "movement": {
                **asdict(self.movement),
                "is_moving": self.movement.is_moving,
            },
        }


def _movement_for(letter: str) -> MovementMetadata:
    if letter == "J":
        return MovementMetadata(
            kind="trace",
            cue="Move your pinky to draw a J in the air.",
            path="j",
        )
    if letter == "Z":
        return MovementMetadata(
            kind="trace",
            cue="Move your index finger to draw a Z in the air.",
            path="z",
        )
    return MovementMetadata(kind="static")


def _instruction_for(letter: str) -> str:
    movement = _movement_for(letter)
    if movement.cue:
        return f"This is the letter {letter}. {movement.cue} Try it!"
    return f"This is the letter {letter}. Make your hand look like the picture. Try it!"


def _alt_text_for(letter: str) -> str:
    movement = _movement_for(letter)
    if movement.is_moving:
        return (
            f"Black-and-white reference drawing for ASL fingerspelled {letter}, "
            f"with an arrow showing the {letter}-shaped movement."
        )
    return (
        f"Black-and-white reference drawing of a hand forming the ASL "
        f"fingerspelled letter {letter}."
    )


ASL_FINGERSPELLING_CARDS = tuple(
    ASLReferenceCard(
        activity_id=f"asl-fingerspelling-{letter.lower()}",
        letter=letter,
        asset_path=f"/static/asl/letter-{letter.lower()}.png",
        instruction=_instruction_for(letter),
        alt_text=_alt_text_for(letter),
        movement=_movement_for(letter),
    )
    for letter in ascii_uppercase
)


def get_asl_card(activity_id: str) -> ASLReferenceCard:
    for card in ASL_FINGERSPELLING_CARDS:
        if card.activity_id == activity_id:
            return card
    raise KeyError(activity_id)
