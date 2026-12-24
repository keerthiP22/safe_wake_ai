"""Tests for Normal/Night route preference ranking."""
import unittest

from backend.route_comparison import score_and_rank_routes


def _route(route_id, distance, infrastructure, lighting=0.5):
    return {
        "route_id": route_id,
        "distance_m": distance,
        "navigation_eligible": True,
        "infrastructure_suitability": {
            "status": "available",
            "score": infrastructure,
        },
        "lighting_score": lighting,
    }


class RouteComparisonTests(unittest.TestCase):
    def test_normal_mode_preserves_existing_80_20_formula(self):
        routes = [
            _route("short", 1000, 60),
            _route("better", 1500, 90),
        ]
        ranked, summary = score_and_rank_routes(routes, "normal")
        self.assertEqual(summary["weights"], {
            "infrastructure": 0.80,
            "lighting": 0.0,
            "distance": 0.20,
        })
        # Best infra route gets distance score 0 and total 72; short route gets 100 and total 68.
        self.assertEqual(ranked[0]["route_id"], "better")
        self.assertEqual(ranked[0]["route_score"], 72.0)
        self.assertEqual(ranked[1]["route_score"], 68.0)

    def test_night_mode_gives_direct_weight_to_lighting_evidence(self):
        routes = [
            _route("bright", 1200, 70, 0.95),
            _route("dark", 1000, 70, 0.10),
        ]
        ranked, summary = score_and_rank_routes(routes, "night")
        self.assertEqual(summary["context_mode"], "night")
        self.assertEqual(summary["weights"], {
            "infrastructure": 0.65,
            "lighting": 0.20,
            "distance": 0.15,
        })
        self.assertEqual(ranked[0]["route_id"], "bright")
        self.assertEqual(ranked[0]["score_breakdown"]["lighting_score"], 95.0)

    def test_night_mode_withholds_score_when_lighting_is_unknown(self):
        route = _route("unknown-lighting", 1000, 80, None)
        ranked, summary = score_and_rank_routes([route], "night")
        self.assertEqual(summary["ranking_status"], "insufficient_data")
        self.assertIsNone(ranked[0]["route_score"])
        self.assertIn("lighting evidence is unavailable", ranked[0]["ranking_reason"])

    def test_unavailable_or_invalid_candidates_are_preserved_but_not_ranked(self):
        routes = [
            _route("valid", 1000, 80, 0.7),
            {
                "route_id": "no-ml",
                "distance_m": 900,
                "infrastructure_suitability": {"status": "insufficient_data", "score": None},
            },
            {**_route("loop", 800, 99), "navigation_eligible": False},
        ]
        ranked, summary = score_and_rank_routes(routes, "normal")
        self.assertEqual(summary["ranked_candidate_count"], 1)
        self.assertEqual([route["route_id"] for route in ranked], ["valid", "no-ml", "loop"])
        self.assertIsNone(ranked[1]["route_score"])
        self.assertIsNone(ranked[2]["route_score"])

    def test_equal_distance_candidates_share_full_distance_score(self):
        routes = [_route("a", 1000, 50), _route("b", 1000, 60)]
        ranked, _ = score_and_rank_routes(routes, "normal")
        self.assertEqual(ranked[1]["score_breakdown"]["distance_score"], 100.0)

    def test_invalid_context_mode_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "context_mode"):
            score_and_rank_routes([_route("a", 1000, 50)], "evening")


if __name__ == "__main__":
    unittest.main()
