"""Shared route-time aggregators that mirror the ML training encodings.

These are infrastructure-suitability feature encodings, not calibrated safety
or accident-risk probabilities.
"""

from __future__ import annotations

from collections.abc import Mapping
import math
import re
from typing import Any


ROAD_TYPE_SCORES: dict[str, float] = {
    "pedestrian": 1.00,
    "footway": 0.90,
    "path": 0.75,
    "living_street": 0.65,
    "residential": 0.60,
    "service": 0.50,
    "tertiary": 0.50,
    "secondary": 0.45,
    "primary": 0.35,
    "major": 0.30,
}

GOOD_SURFACES = {
    "paving_stones", "asphalt", "concrete", "paved",
    "concrete:plates", "tiles", "sett",
}
POOR_SURFACES = {
    "dirt", "earth", "sand", "ground", "gravel",
    "fine_gravel", "unpaved",
}
FOOT_ACCESS_SCORES: dict[str, float] = {
    "yes": 1.00,
    "designated": 1.00,
    "permissive": 0.85,
    "customers": 0.55,
    "permit": 0.45,
    "private": 0.25,
}
EXPLICIT_LIT_SCORES: dict[str, float] = {
    "yes": 1.00,
    "limited": 0.65,
    "no": 0.20,
}



def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and value.strip().lower() in {
        "", "nan", "none", "<na>", "null", "__missing__",
    }:
        return True
    try:
        return math.isnan(float(value))
    except (TypeError, ValueError):
        return False


def score_road_type_value(value: Any) -> float:
    if _is_missing(value):
        return 0.0
    return ROAD_TYPE_SCORES.get(str(value).strip().lower(), 0.50)


def score_surface_value(value: Any) -> float:
    if _is_missing(value):
        return 0.50
    normalized = str(value).strip().lower()
    if normalized in GOOD_SURFACES:
        return 1.00
    if normalized in POOR_SURFACES:
        return 0.35
    return 0.65


def score_foot_access_value(value: Any) -> float:
    if _is_missing(value):
        return 0.50
    return FOOT_ACCESS_SCORES.get(str(value).strip().lower(), 0.50)


def score_explicit_lit_value(value: Any) -> float:
    if _is_missing(value):
        return 0.50
    return EXPLICIT_LIT_SCORES.get(str(value).strip().lower(), 0.50)


def score_width_value(value: Any) -> float:
    if _is_missing(value):
        return 0.50
    if isinstance(value, str):
        numbers = re.findall(r"\d+(?:\.\d+)?", value.strip().lower())
        if not numbers:
            return 0.50
        value = numbers[0]
    try:
        width = float(value)
    except (TypeError, ValueError):
        return 0.50
    if not math.isfinite(width):
        return 0.50
    if width >= 3:
        return 1.00
    if width >= 2:
        return 0.85
    if width >= 1:
        return 0.65
    return 0.35

def weighted_tag_score(
    distribution: Mapping[str, Any] | None,
    scores: Mapping[str, float],
    *,
    default: float = 0.50,
    unknown_score: float = 0.50,
) -> float:
    """Return a count-weighted score for observed tag values."""
    if not distribution:
        return default

    weighted_total = 0.0
    count_total = 0
    for raw_value, raw_count in distribution.items():
        try:
            count = int(raw_count)
        except (TypeError, ValueError):
            continue
        if count <= 0:
            continue
        value = str(raw_value).strip().lower()
        weighted_total += scores.get(value, unknown_score) * count
        count_total += count

    if count_total == 0:
        return default
    return weighted_total / count_total


def surface_score(value: str) -> float:
    normalized = str(value).strip().lower()
    if normalized in {"", "__missing__", "nan", "none"}:
        return 0.50
    if normalized in GOOD_SURFACES:
        return 1.00
    if normalized in POOR_SURFACES:
        return 0.35
    return 0.65



def weighted_score_distribution(
    distribution: Mapping[str, Any] | None,
    scorer,
    *,
    default: float = 0.50,
) -> float:
    """Average scalar feature scores over a value/count distribution."""
    if not distribution:
        return default

    weighted_total = 0.0
    count_total = 0
    for value, raw_count in distribution.items():
        try:
            count = int(raw_count)
        except (TypeError, ValueError):
            continue
        if count <= 0:
            continue
        weighted_total += float(scorer(value)) * count
        count_total += count

    if count_total == 0:
        return default
    return weighted_total / count_total


def weighted_surface_score(
    distribution: Mapping[str, Any] | None,
    *,
    default: float = 0.50,
) -> float:
    if not distribution:
        return default
    values = {
        key: surface_score(key)
        for key in distribution
    }
    return weighted_tag_score(
        distribution,
        values,
        default=default,
        unknown_score=0.65,
    )


def score_width_m(width_m: float | int | None) -> float:
    """Match ml/build_dataset.py width_score() for numeric metre values."""
    return score_width_value(width_m)
