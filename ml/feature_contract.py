"""Canonical feature contract for the existing per-road Random Forest model."""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from ml.feature_scoring import ROAD_TYPE_SCORES

FEATURE_SEMANTICS = "training_per_road_v1"
# Route-time validation must accept exactly the highway values that the
# training pipeline encodes through score_road_type_value(). Keeping this
# contract derived from the shared mapping prevents valid OSM classes such as
# residential/service/tertiary from being rejected only at inference time.
SUPPORTED_ROAD_TYPES = frozenset(ROAD_TYPE_SCORES)

FEATURES = (
    "road_type_score",
    "foot_access_score",
    "surface_score",
    "width_score",
    "sidewalk_known",
    "sidewalk_positive",
    "explicit_lit_score",
    "crossing_density",
    "lamp_density",
    "lit_feature_density",
    "pedestrian_infrastructure_score",
    "crossing_score",
    "lighting_score",
)


class FeatureSemanticsError(ValueError):
    """A route cannot be mapped to the feature semantics used in training."""


class FeatureValidationError(ValueError):
    """A feature vector violates the persisted model input contract."""


def validate_per_road_features(
    features: Mapping[str, Any],
    *,
    feature_semantics: str = FEATURE_SEMANTICS,
) -> dict[str, float]:
    if feature_semantics != FEATURE_SEMANTICS:
        raise FeatureSemanticsError(
            f"Unsupported feature semantics {feature_semantics!r}; expected {FEATURE_SEMANTICS!r}."
        )
    if not isinstance(features, Mapping):
        raise FeatureValidationError("Per-road features must be a mapping.")

    missing = [name for name in FEATURES if name not in features]
    if missing:
        raise FeatureValidationError(
            "Missing required ML route features: " + ", ".join(missing)
        )

    validated: dict[str, float] = {}
    for name in FEATURES:
        try:
            value = float(features[name])
        except (TypeError, ValueError) as exc:
            raise FeatureValidationError(
                f"Feature {name!r} must be a finite number."
            ) from exc
        if not math.isfinite(value) or not 0.0 <= value <= 1.0:
            raise FeatureValidationError(
                f"Feature {name!r} must be a finite number and between 0 and 1."
            )
        validated[name] = value
    return validated
