from pathlib import Path
import math

import joblib
import pandas as pd


PROJECT_ROOT = Path(__file__).resolve().parent.parent

MODEL_FILE = (
    PROJECT_ROOT
    / "ml"
    / "models"
    / "safewalk_random_forest.joblib"
)


FEATURES = [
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
]


MODEL = joblib.load(MODEL_FILE)


def predict_safety(features: dict) -> dict:
    """Predict infrastructure suitability from a complete normalized feature set."""
    if not isinstance(features, dict):
        raise TypeError("ML route features must be provided as a dictionary.")

    missing = [feature for feature in FEATURES if feature not in features]
    if missing:
        raise ValueError(
            "Missing required ML route features: " + ", ".join(missing)
        )

    normalized_values: list[float] = []
    for feature in FEATURES:
        try:
            value = float(features[feature])
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"ML route feature '{feature}' must be a finite number."
            ) from exc

        if not math.isfinite(value):
            raise ValueError(
                f"ML route feature '{feature}' must be a finite number."
            )
        if not 0.0 <= value <= 1.0:
            raise ValueError(
                f"ML route feature '{feature}' must be between 0 and 1."
            )
        normalized_values.append(value)

    row = pd.DataFrame(
        [normalized_values],
        columns=FEATURES,
    )

    prediction = MODEL.predict(row)[0]

    probabilities = MODEL.predict_proba(row)[0]

    classes = MODEL.classes_

    probability_map = {
        str(cls): float(probability)
        for cls, probability in zip(
            classes,
            probabilities,
        )
    }

    # ---------------------------------------------------------
    # Model-derived suitability score
    # ---------------------------------------------------------
    #
    # This is NOT accident probability.
    #
    # It represents relative pedestrian-infrastructure
    # suitability based on the model's class probabilities.
    #
    # low    -> 0
    # medium -> 50
    # high   -> 100
    # ---------------------------------------------------------

    safety_score = (
        probability_map.get("low", 0.0) * 0
        + probability_map.get("medium", 0.0) * 50
        + probability_map.get("high", 0.0) * 100
    )

    return {
        # Kept for backward compatibility with the current frontend.
        # This is a pseudo-label-derived infrastructure suitability index,
        # not an observed safety score or accident probability.
        "safety_score": round(
            float(safety_score),
            2,
        ),
        "score_label": "Infrastructure suitability index",
        "score_semantics": "pseudo_label_infrastructure_suitability",
        "ground_truth_validated": False,

        "safety_class": str(
            prediction
        ),

        "confidence": round(
            float(max(probabilities)),
            4,
        ),

        "probabilities": probability_map,
    }