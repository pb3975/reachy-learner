"""Seeded geography questions: recognition and choice first, naming optional.

Every question is a bounded template over one reviewed bank record. The
prompt names the choices aloud in the record's fixed, reviewed order, the
visual shows the same choices beside a picture, and scoring is exact against
the record's canonical answer plus its reviewed spoken aliases. The optional
``capital_naming`` skill (off by default in the curriculum settings) asks for a
free spoken capital name against the bank-wide capital list.
"""
from __future__ import annotations

from dataclasses import dataclass
import random
from typing import Any

from reachy_learning.curriculum.questions import SkillCycle, draw_distinct

from .bank import (
    CONTINENT_BY_KEY,
    CONTINENTS,
    COUNTRIES,
    LAND,
    OCEANS,
    STATES,
    Country,
    Region,
    State,
    normalize_place,
    spoken_aliases,
)


PICTURE_CHOICE = "picture_choice"
PLACE_PICTURE = "place_picture"

CORE_SKILLS = (
    "landmark_recognition",
    "flag_recognition",
    "water_or_land",
    "capital_choice",
    "continent_choice",
)
NAMING_SKILL = "capital_naming"
SKILLS = (*CORE_SKILLS, NAMING_SKILL)

STATE_CAPITAL_HINT = "The capital is the city where the state's leaders work."
COUNTRY_CAPITAL_HINT = "The capital is the city where the country's leaders work."
OCEAN_HINT = "An ocean is a very big sea of salty water."
CONTINENT_HINT = "A continent is a very big piece of land."
WHERE_PROMPT = "Where is this?"
FLAG_PROMPT = "Which country is this flag?"

_ALIASES = spoken_aliases()


def _spoken_choices(choices: tuple[str, ...]) -> str:
    if len(choices) == 2:
        return f"{choices[0]} or {choices[1]}?"
    return f"{', '.join(choices[:-1])}, or {choices[-1]}?"


def _accepted(answer: str) -> tuple[str, ...]:
    return tuple(_ALIASES.get(answer, ()))


@dataclass(frozen=True, slots=True)
class GeographyQuestion:
    question_id: str
    skill: str
    prompt: str
    expected_answer: str
    accepted_answers: tuple[str, ...]
    hints: tuple[str, ...]
    visual: dict[str, Any] | None = None
    domain: str = "geography"

    @property
    def choices(self) -> tuple[str, ...]:
        """The named options in display order (empty for a naming question)."""
        return tuple((self.visual or {}).get("choices") or ())

    def is_correct(self, submitted_answer: str) -> bool:
        submitted = normalize_place(submitted_answer)
        if not submitted:
            return False
        return submitted in {
            normalize_place(answer) for answer in (self.expected_answer, *self.accepted_answers)
        }

    def public_dict(self, *, include_answer: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": self.question_id,
            "domain": self.domain,
            "skill": self.skill,
            "prompt": self.prompt,
            "visual": self.visual,
        }
        if include_answer:
            result["expected_answer"] = self.expected_answer
            result["accepted_answers"] = list(self.accepted_answers)
        return result


_Drawn = tuple[str, str, tuple[str, ...], tuple[str, ...], dict[str, Any]]


def _picture_choice(picture: str, choices: tuple[str, ...], picture_kind: str) -> dict[str, Any]:
    return {"kind": PICTURE_CHOICE, "picture": picture, "picture_kind": picture_kind, "choices": list(choices)}


# ---- templates, one per fact ------------------------------------------------


def landmark_question(country: Country) -> _Drawn:
    prompt = f"{WHERE_PROMPT} {_spoken_choices(country.landmark_choices)}"
    shown = "These are" if country.landmark_plural else "This is"
    where = "They are" if country.landmark_plural else "It is"
    hints = (f"{shown} {country.landmark}.", f"{where} in {country.spoken_name}.")
    return prompt, country.name, _accepted(country.name), hints, _picture_choice(
        country.landmark_picture, country.landmark_choices, "landmark"
    )


def flag_question(country: Country) -> _Drawn:
    prompt = f"{FLAG_PROMPT} {_spoken_choices(country.flag_choices)}"
    hints = (country.flag_hint, f"It is the flag of {country.spoken_name}.")
    return prompt, country.name, _accepted(country.name), hints, _picture_choice(
        country.flag_picture, country.flag_choices, "flag"
    )


def state_feature_question(state: State) -> _Drawn:
    feature = state.feature
    prompt = f"Is {feature.name} {_spoken_choices(state.feature_choices)}"
    hints = (
        f"You can find {feature.name} in {state.name}.",
        f"{feature.name[0].upper()}{feature.name[1:]} is {feature.kind}.",
    )
    return prompt, feature.kind, (), hints, _picture_choice(state.picture, state.feature_choices, "outline")


def region_question(region: Region) -> _Drawn:
    first, second = region.choices
    article = {"ocean": "an", "continent": "a", "mountain": "a", "river": "a", "desert": "a"}
    prompt = f"Is {region.name} {article[first]} {first} or {article[second]} {second}?"
    if region.kind == "ocean":
        hints = (OCEAN_HINT, f"{region.name[0].upper()}{region.name[1:]} is an ocean.")
    else:
        hints = (CONTINENT_HINT, f"{region.name} is a continent.")
    return prompt, region.kind, (), hints, _picture_choice(region.picture, region.choices, "map")


def state_capital_question(state: State) -> _Drawn:
    prompt = f"What is the capital of {state.name}: {_spoken_choices(state.capital_choices)}"
    hints = (STATE_CAPITAL_HINT, f"The capital of {state.name} is {state.capital}.")
    return prompt, state.capital, _accepted(state.capital), hints, _picture_choice(
        state.picture, state.capital_choices, "outline"
    )


def country_capital_question(country: Country) -> _Drawn:
    prompt = f"What is the capital of {country.spoken_name}: {_spoken_choices(country.capital_choices)}"
    hints = (COUNTRY_CAPITAL_HINT, f"The capital of {country.spoken_name} is {country.capital}.")
    return prompt, country.capital, _accepted(country.capital), hints, _picture_choice(
        country.flag_picture, country.capital_choices, "flag"
    )


def continent_question(country: Country) -> _Drawn:
    continent = CONTINENT_BY_KEY[country.continent]
    prompt = f"Is {country.spoken_name} in {_spoken_choices(country.continent_choices)}"
    spoken = country.spoken_name[0].upper() + country.spoken_name[1:]
    hints = ("Look at the map. The colored part is the country.", f"{spoken} is in {continent.name}.")
    return prompt, continent.name, _accepted(continent.name), hints, _picture_choice(
        country.map_picture, country.continent_choices, "map"
    )


def naming_question(place: State | Country) -> _Drawn:
    picture = place.picture if isinstance(place, State) else place.flag_picture
    spoken = place.name if isinstance(place, State) else place.spoken_name
    prompt = f"What is the capital of {spoken}?"
    hints = (f"It starts with the letter {place.capital[0]}.", f"The capital of {spoken} is {place.capital}.")
    visual = {"kind": PLACE_PICTURE, "picture": picture, "picture_kind": "outline" if isinstance(place, State) else "flag", "name": place.name}
    return prompt, place.capital, _accepted(place.capital), hints, visual


class GeographyQuestionGenerator:
    """Seeded generator over the reviewed geography bank.

    Skills are drawn in a per-session shuffle: every skill is asked once before
    any of them comes back, and no two consecutive questions share a prompt or
    an answer. Facts inside a skill are drawn uniformly by the seeded source.
    """

    _skills = CORE_SKILLS
    _hints: dict[str, tuple[str, ...]] = {}  # hints are per fact; kept for API symmetry

    def __init__(self, seed: int = 7, *, naming: bool = False) -> None:
        self._random = random.Random(seed)
        self._sequence = 0
        self.naming = bool(naming)
        skills = (*CORE_SKILLS, NAMING_SKILL) if self.naming else CORE_SKILLS
        self._cycle = SkillCycle(skills, self._random)
        self._previous: tuple[str, str] | None = None

    @property
    def skills(self) -> tuple[str, ...]:
        return self._cycle.skills

    def next_question(self) -> GeographyQuestion:
        skill = self._cycle.next_skill()
        self._sequence += 1
        builder = getattr(self, f"_{skill}")
        prompt, answer, accepted, hints, visual = draw_distinct(builder, self._previous)
        self._previous = (prompt, answer)
        return GeographyQuestion(
            question_id=f"geography-{self._sequence:04d}",
            skill=skill,
            prompt=prompt,
            expected_answer=answer,
            accepted_answers=accepted,
            hints=hints,
            visual=visual,
        )

    def _landmark_recognition(self) -> _Drawn:
        return landmark_question(self._random.choice(COUNTRIES))

    def _flag_recognition(self) -> _Drawn:
        return flag_question(self._random.choice(COUNTRIES))

    def _water_or_land(self) -> _Drawn:
        # States carry fifty facts and the world set twelve; draw the source
        # first so the world regions are not drowned out by the states.
        if self._random.random() < 0.35:
            return region_question(self._random.choice((*CONTINENTS, *OCEANS)))
        return state_feature_question(self._random.choice(STATES))

    def _capital_choice(self) -> _Drawn:
        if self._random.random() < 0.3:
            return country_capital_question(self._random.choice(COUNTRIES))
        return state_capital_question(self._random.choice(STATES))

    def _continent_choice(self) -> _Drawn:
        return continent_question(self._random.choice(COUNTRIES))

    def _capital_naming(self) -> _Drawn:
        if self._random.random() < 0.3:
            return naming_question(self._random.choice(COUNTRIES))
        return naming_question(self._random.choice(STATES))


def every_question() -> list[tuple[str, _Drawn]]:
    """Every (skill, drawn question) the templates can produce, for tests and the voice cache."""
    items: list[tuple[str, _Drawn]] = []
    for country in COUNTRIES:
        items.append(("landmark_recognition", landmark_question(country)))
        items.append(("flag_recognition", flag_question(country)))
        items.append(("capital_choice", country_capital_question(country)))
        items.append(("continent_choice", continent_question(country)))
        items.append((NAMING_SKILL, naming_question(country)))
    for state in STATES:
        items.append(("water_or_land", state_feature_question(state)))
        items.append(("capital_choice", state_capital_question(state)))
        items.append((NAMING_SKILL, naming_question(state)))
    for region in (*CONTINENTS, *OCEANS):
        items.append(("water_or_land", region_question(region)))
    return items


__all__ = [
    "GeographyQuestion", "GeographyQuestionGenerator", "CORE_SKILLS", "NAMING_SKILL", "SKILLS",
    "PICTURE_CHOICE", "PLACE_PICTURE", "every_question", "LAND",
]
