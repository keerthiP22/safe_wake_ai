"""Tests for training-contract per-road route feature construction."""
import unittest

from backend.route_ml_features import (
    aggregate_road_predictions,
    build_route_road_feature_vectors,
)
from ml.feature_scoring import ROAD_TYPE_SCORES, score_road_type_value
from ml.feature_contract import (
    FEATURES,
    FEATURE_SEMANTICS,
    SUPPORTED_ROAD_TYPES,
    FeatureSemanticsError,
    FeatureValidationError,
    validate_per_road_features,
)


class FeatureContractTests(unittest.TestCase):
    def test_contract_rejects_incomplete_and_non_finite_vectors(self):
        with self.assertRaises(FeatureValidationError):
            validate_per_road_features({"road_type_score": 1.0})
        vector = {feature: 0.5 for feature in FEATURES}
        vector["surface_score"] = float("nan")
        with self.assertRaises(FeatureValidationError):
            validate_per_road_features(vector)

    def test_contract_rejects_unknown_semantics_version(self):
        with self.assertRaises(FeatureSemanticsError):
            validate_per_road_features({feature: 0.5 for feature in FEATURES}, feature_semantics="legacy")


class RouteFeatureTests(unittest.TestCase):
    def _route(self):
        return {
            "type": "LineString",
            "coordinates": [[77.6000, 12.9700], [77.6010, 12.9710]],
        }

    def _osm(self):
        return {
            "elements": [
                {
                    "type": "way", "id": 100,
                    "tags": {
                        "highway": "footway", "surface": "asphalt",
                        "width": "4", "sidewalk": "both",
                        "foot": "designated", "lit": "yes",
                    },
                    "geometry": [
                        {"lon": 77.6000, "lat": 12.9700},
                        {"lon": 77.6005, "lat": 12.9705},
                    ],
                },
                {
                    "type": "way", "id": 101,
                    "tags": {
                        "highway": "footway", "surface": "paving_stones",
                        "foot": "yes",
                    },
                    "geometry": [
                        {"lon": 77.6005, "lat": 12.9705},
                        {"lon": 77.6010, "lat": 12.9710},
                    ],
                },
                {
                    "type": "node", "id": 102,
                    "lat": 12.9702, "lon": 77.6002,
                    "tags": {"highway": "crossing"},
                },
                {
                    "type": "node", "id": 103,
                    "lat": 12.9708, "lon": 77.6008,
                    "tags": {"highway": "street_lamp"},
                },
            ]
        }

    def test_matches_complete_route_and_builds_per_road_training_vectors(self):
        result = build_route_road_feature_vectors(self._osm(), self._route())
        self.assertEqual(result["feature_semantics"], FEATURE_SEMANTICS)
        self.assertAlmostEqual(result["coverage_fraction"], 1.0)
        self.assertEqual(len(result["roads"]), 2)
        self.assertAlmostEqual(
            sum(road["route_share"] for road in result["roads"]),
            1.0,
            places=6,
        )
        self.assertEqual(set(result["roads"][0]["features"]), set(FEATURES))
        self.assertAlmostEqual(result["route_features"]["sidewalk_known"], 0.5, delta=0.05)
        self.assertAlmostEqual(result["route_features"]["width_score"], 0.75, delta=0.05)

    def test_withholds_scoring_when_route_is_not_fully_matched(self):
        raw = {"elements": [self._osm()["elements"][0]]}
        with self.assertRaisesRegex(FeatureSemanticsError, "coverage gap"):
            build_route_road_feature_vectors(raw, self._route())

    def test_supported_road_types_match_the_training_encoder(self):
        self.assertEqual(SUPPORTED_ROAD_TYPES, frozenset(ROAD_TYPE_SCORES))

    def test_every_training_encoded_road_type_is_accepted_at_route_time(self):
        for highway, expected_score in ROAD_TYPE_SCORES.items():
            with self.subTest(highway=highway):
                raw = self._osm()
                raw["elements"][0]["tags"]["highway"] = highway
                raw["elements"][1]["tags"]["highway"] = highway
                result = build_route_road_feature_vectors(raw, self._route())
                self.assertAlmostEqual(
                    result["route_features"]["road_type_score"],
                    score_road_type_value(highway),
                )

    def test_withholds_scoring_for_unmapped_road_types(self):
        raw = self._osm()
        raw["elements"][0]["tags"]["highway"] = "unknown_road_class"
        with self.assertRaisesRegex(FeatureSemanticsError, "unsupported training road type"):
            build_route_road_feature_vectors(raw, self._route())

    def test_polygon_geometry_is_used_without_inventing_area_tag(self):
        raw = {
            "elements": [
                {
                    "type": "way", "id": 500,
                    "tags": {"highway": "pedestrian"},
                    "geometry_type": "Polygon",
                    "geometry_geojson": {
                        "type": "Polygon",
                        "coordinates": [[
                            [77.5999, 12.9699], [77.6011, 12.9699],
                            [77.6011, 12.9711], [77.5999, 12.9711],
                            [77.5999, 12.9699],
                        ]],
                    },
                }
            ]
        }
        result = build_route_road_feature_vectors(raw, self._route())
        self.assertEqual(result["roads"][0]["geometry_type"], "Polygon")
        self.assertNotIn("area", result["roads"][0]["observed_tags"])

    def test_local_category_crossing_ways_and_lit_nodes_are_matched_as_points(self):
        raw = self._osm()
        # Local road rows are explicitly classified and must not be counted
        # again as independent lit-feature records just because lit=yes exists.
        raw["elements"][0]["source_category"] = "roads"
        raw["elements"].extend([
            {
                "type": "way", "id": 104,
                "source_category": "crossings",
                "tags": {"highway": "footway", "footway": "crossing"},
                "geometry_type": "LineString",
                "geometry_geojson": {
                    "type": "LineString",
                    "coordinates": [[77.6001, 12.9701], [77.6003, 12.9703]],
                },
            },
            {
                "type": "node", "id": 105,
                "source_category": "lit_features",
                "lat": 12.9704, "lon": 77.6004,
                "tags": {"lit": "yes"},
                "geometry_type": "Point",
                "geometry_geojson": {
                    "type": "Point", "coordinates": [77.6004, 12.9704]
                },
            },
        ])
        result = build_route_road_feature_vectors(raw, self._route())
        self.assertEqual(len(result["roads"]), 2)
        self.assertEqual(
            sum(road["infrastructure_counts"]["crossing"] for road in result["roads"]),
            2,
        )
        self.assertEqual(
            sum(road["infrastructure_counts"]["lit_feature"] for road in result["roads"]),
            1,
        )
        self.assertEqual(
            sum(road["infrastructure_counts"]["street_lamp"] for road in result["roads"]),
            1,
        )

    def test_aggregates_predictions_by_matched_route_length(self):
        feature_data = {
            "coverage_fraction": 1.0,
            "roads": [
                {"route_length_m": 75.0},
                {"route_length_m": 25.0},
            ],
        }
        predictions = [
            {"safety_score": 80.0, "probabilities": {"low": 0.1, "medium": 0.1, "high": 0.8}},
            {"safety_score": 40.0, "probabilities": {"low": 0.2, "medium": 0.4, "high": 0.4}},
        ]
        result = aggregate_road_predictions(feature_data, predictions)
        self.assertAlmostEqual(result["safety_score"], 70.0)
        self.assertAlmostEqual(result["probabilities"]["high"], 0.7)
        self.assertEqual(result["aggregation"], "route_length_weighted_per_road_probabilities")


if __name__ == "__main__":
    unittest.main()
