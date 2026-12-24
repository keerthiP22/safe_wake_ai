"""Shared route ranking for normal and night-context preferences.

Scores describe mapped infrastructure suitability, not real-world safety.
The night profile deliberately gives mapped lighting an additional direct
weight even though lighting is also one input to the existing RF model.
Establishment counts are context only and never treated as proof of activity.
"""
from __future__ import annotations

import math
from typing import Any

CONTEXT_WEIGHTS = {
    "normal": {
        "infrastructure": 0.80,
        "lighting": 0.0,
        "distance": 0.20,
    },
    "night": {
        "infrastructure": 0.65,
        "lighting": 0.20,
        "distance": 0.15,
    },
}


def _finite_score(
    value: Any,
    *,
    minimum: float = 0.0,
    maximum: float | None = 100.0,
) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        score = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(score) or score < minimum:
        return None
    if maximum is not None and score > maximum:
        return None
    return score


def _infrastructure_score(route: dict[str, Any]) -> float | None:
    suitability = route.get("infrastructure_suitability")
    if isinstance(suitability, dict) and suitability.get("status") == "available":
        score = _finite_score(suitability.get("score"))
        if score is not None:
            return score

    osm_features = route.get("osm_features")
    if not isinstance(osm_features, dict):
        return None
    prediction = osm_features.get("safety_prediction")
    if isinstance(prediction, dict):
        return _finite_score(prediction.get("safety_score"))
    return None


def _lighting_score(route: dict[str, Any]) -> float | None:
    value = route.get("lighting_score")
    if value is None:
        osm_features = route.get("osm_features")
        ml_features = osm_features.get("ml_features") if isinstance(osm_features, dict) else None
        if isinstance(ml_features, dict):
            value = ml_features.get("lighting_score")
    # The feature contract stores lighting_score on a 0–1 scale.
    fraction = _finite_score(value, minimum=0.0, maximum=1.0)
    return None if fraction is None else fraction * 100.0


def score_and_rank_routes(
    routes: list[dict[str, Any]],
    context_mode: str = "normal",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Rank routes with mode-specific weights; preserve unscored candidates.

    Normal: 80% infrastructure suitability + 20% relative distance.
    Night: 65% infrastructure suitability + 20% mapped lighting + 15%
    relative distance. Night candidates without lighting evidence are not
    scored; missing data is never silently converted to zero.
    """
    if context_mode not in CONTEXT_WEIGHTS:
        raise ValueError("context_mode must be 'normal' or 'night'.")

    weights = CONTEXT_WEIGHTS[context_mode]
    eligible: list[tuple[dict[str, Any], float, float, float | None]] = []
    unscored: list[dict[str, Any]] = []

    for original in routes:
        route = dict(original)
        # Distances are measured in metres and routinely exceed 100; only
        # normalized component scores have an upper bound of 100.
        distance = _finite_score(
            route.get("distance_m"),
            minimum=0.000001,
            maximum=None,
        )
        infrastructure = _infrastructure_score(route)
        lighting = _lighting_score(route)
        route["lighting_score"] = None if lighting is None else round(lighting / 100.0, 4)

        reason = None
        if route.get("navigation_eligible") is False:
            reason = "Candidate is not eligible for navigation."
        elif infrastructure is None:
            reason = "Infrastructure suitability evidence is unavailable."
        elif distance is None:
            reason = "Route distance is unavailable."
        elif context_mode == "night" and lighting is None:
            reason = "Mapped lighting evidence is unavailable; Night ranking was withheld."

        if reason:
            route["route_score"] = None
            route["route_rank_status"] = "insufficient_data"
            route["ranking_reason"] = reason
            route.pop("rank", None)
            unscored.append(route)
            continue

        eligible.append((route, infrastructure, distance, lighting))

    if not eligible:
        return unscored, {
            "context_mode": context_mode,
            "weights": dict(weights),
            "ranked_candidate_count": 0,
            "unranked_candidate_count": len(unscored),
            "ranking_status": "insufficient_data",
            "score_semantics": "relative_mapped_infrastructure_preference_not_real_world_safety",
        }

    distances = [item[2] for item in eligible]
    min_distance, max_distance = min(distances), max(distances)
    ranked: list[dict[str, Any]] = []

    for route, infrastructure, distance, lighting in eligible:
        distance_score = (
            100.0
            if max_distance == min_distance
            else (max_distance - distance) / (max_distance - min_distance) * 100.0
        )
        lighting_points = 0.0 if lighting is None else lighting
        final_score = (
            weights["infrastructure"] * infrastructure
            + weights["lighting"] * lighting_points
            + weights["distance"] * distance_score
        )
        route["distance_efficiency"] = round(distance_score / 100.0, 4)
        route["route_score"] = round(final_score, 2)
        route["route_rank_status"] = "scored"
        route["score_breakdown"] = {
            "context_mode": context_mode,
            "infrastructure_score": round(infrastructure, 2),
            "lighting_score": None if lighting is None else round(lighting, 2),
            "distance_score": round(distance_score, 2),
            "weights": dict(weights),
            "distance_min_m": round(min_distance, 2),
            "distance_max_m": round(max_distance, 2),
        }
        ranked.append(route)

    ranked.sort(key=lambda item: item["route_score"], reverse=True)
    for rank, route in enumerate(ranked, start=1):
        route["rank"] = rank

    ranked.extend(unscored)
    best = next((route for route in ranked if route.get("route_rank_status") == "scored"), None)
    recommendation = None
    if best:
        breakdown = best["score_breakdown"]
        recommendation = {
            "title": "Night-mode route preference" if context_mode == "night" else "Normal-mode route preference",
            "route_id": best["route_id"],
            "route_score": best["route_score"],
            "infrastructure_score": breakdown["infrastructure_score"],
            "lighting_score": breakdown["lighting_score"],
            "distance_m": best.get("distance_m"),
            "reason": (
                "Ranked using mapped infrastructure suitability, mapped lighting evidence, "
                "and relative distance. This is a preference score, not a guarantee of safety."
                if context_mode == "night"
                else "Ranked using mapped infrastructure suitability and relative distance. "
                "This is a preference score, not a guarantee of safety."
            ),
            "score_semantics": "pseudo_label_infrastructure_suitability",
            "ranking_semantics": "relative_mapped_infrastructure_preference_not_real_world_safety",
            "ranking_method": dict(weights),
        }

    return ranked, {
        "context_mode": context_mode,
        "weights": dict(weights),
        "ranked_candidate_count": len(eligible),
        "unranked_candidate_count": len(unscored),
        "ranking_status": "available",
        "recommended_route_id": None if best is None else best["route_id"],
        "score_semantics": "relative_mapped_infrastructure_preference_not_real_world_safety",
        "recommendation": recommendation,
        "distance_normalization": "min_max_across_scoreable_candidates",
    }
