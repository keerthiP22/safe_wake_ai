"""Tests for the Random Forest inference contract."""

import math
import unittest

from backend.ml_service import FEATURES, predict_safety


class PredictSafetyInputValidationTests(unittest.TestCase):
    def valid_features(self):
        return {feature: 0.5 for feature in FEATURES}

    def test_valid_features_return_a_labeled_suitability_index(self):
        result = predict_safety(self.valid_features())

        self.assertIn(result["safety_class"], {"low", "medium", "high"})
        self.assertGreaterEqual(result["safety_score"], 0.0)
        self.assertLessEqual(result["safety_score"], 100.0)
        self.assertEqual(
            result["score_semantics"],
            "pseudo_label_infrastructure_suitability",
        )
        self.assertFalse(result["ground_truth_validated"])
        self.assertAlmostEqual(sum(result["probabilities"].values()), 1.0, places=5)

    def test_missing_feature_is_rejected(self):
        features = self.valid_features()
        features.pop(FEATURES[0])

        with self.assertRaisesRegex(ValueError, "Missing required ML route features"):
            predict_safety(features)

    def test_non_finite_feature_is_rejected(self):
        features = self.valid_features()
        features[FEATURES[0]] = math.nan

        with self.assertRaisesRegex(ValueError, "finite number"):
            predict_safety(features)

    def test_out_of_range_feature_is_rejected(self):
        features = self.valid_features()
        features[FEATURES[0]] = 1.1

        with self.assertRaisesRegex(ValueError, "between 0 and 1"):
            predict_safety(features)

    def test_non_numeric_feature_is_rejected(self):
        features = self.valid_features()
        features[FEATURES[0]] = "unknown"

        with self.assertRaisesRegex(ValueError, "finite number"):
            predict_safety(features)


if __name__ == "__main__":
    unittest.main()
