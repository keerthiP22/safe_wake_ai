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


from ml.feature_contract import (
    FEATURES,
    FEATURE_SEMANTICS,
    validate_per_road_features,
)



MODEL = joblib.load(MODEL_FILE)


def predict_safety(
    features: dict,
    *,
    feature_semantics: str = FEATURE_SEMANTICS,
) -> dict:
    """Predict infrastructure suitability from a complete normalized feature set."""
    normalized = validate_per_road_features(
        features,
        feature_semantics=feature_semantics,
    )
    normalized_values = [normalized[feature] for feature in FEATURES]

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