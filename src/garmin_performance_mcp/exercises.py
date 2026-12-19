"""Garmin's exercise catalogue from the FIT profile, for strength workout steps.

Watches identify an exercise by its ``exercise_category`` and an ``exercise_name`` number from the
category's ``<category>_exercise_name`` enum, and show their own localized title for it.
"""

from __future__ import annotations

import re
from functools import cache

from garmin_fit_sdk import Profile
from pydantic import BaseModel

# Categories that describe cardio machines or modes rather than strength exercises.
CARDIO_CATEGORIES = frozenset(
    {
        "run",
        "bike",
        "cardio_sensors",
        "elliptical",
        "floor_climb",
        "indoor_bike",
        "indoor_row",
        "stair_stepper",
        "run_indoor",
        "bike_outdoor",
    }
)


class Exercise(BaseModel):
    category: str
    name: str
    title: str


def title(name: str) -> str:
    """A readable title from a catalogue name, within the watch's step-name length."""
    return name.replace("_", " ").capitalize()[:40]


def normalize(value: str) -> str:
    """Accept the common spellings "Goblet squat" and "goblet-squat" for catalogue keys."""
    return re.sub(r"[\s-]+", "_", value.strip().lower())


@cache
def catalogue() -> dict[tuple[str, str], int]:
    """Map (category, name) to the FIT exercise_name number."""
    types = Profile["types"]
    entries: dict[tuple[str, str], int] = {}
    for category in types["exercise_category"].values():
        names = types.get(f"{category}_exercise_name")
        if not names or category in CARDIO_CATEGORIES:
            continue
        for number, name in names.items():
            entries[(category, name)] = number
    return entries


@cache
def categories() -> tuple[str, ...]:
    return tuple(sorted({category for category, _ in catalogue()}))


def _words(text: str) -> list[str]:
    return [word for word in re.split(r"[^a-z0-9]+", text.lower()) if word]


def search(query: str, category: str | None = None, limit: int = 20) -> tuple[list[Exercise], int]:
    """Exercises whose name contains every query word, best matches first. Returns (page, total)."""
    words = _words(query)
    matches: list[tuple[int, bool, int, str, str]] = []
    for item_category, name in catalogue():
        if category is not None and item_category != category:
            continue
        haystack = f"{item_category} {name}"
        if not all(word in haystack for word in words):
            continue
        name_words = name.split("_")
        # Exact word matches first, then the category the words name (so "squat" prefers the
        # squat category over banded or suspension variants), then shorter names.
        exact = sum(word in name_words for word in words)
        in_category = any(word in item_category.split("_") for word in words)
        matches.append((-exact, not in_category, len(name_words), item_category, name))
    matches.sort()
    page = [
        Exercise(category=entry[3], name=entry[4], title=title(entry[4]))
        for entry in matches[:limit]
    ]
    return page, len(matches)
