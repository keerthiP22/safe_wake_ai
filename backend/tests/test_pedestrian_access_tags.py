"""Tests for explicit OSM pedestrian access handling."""
import unittest

from backend.pedestrian_access import pedestrian_edge_decision


class PedestrianAccessFootTagTests(unittest.TestCase):
    def test_access_foot_no_is_respected(self):
        keep, reason = pedestrian_edge_decision({
            "highway": "residential",
            "access:foot": "no",
        })
        self.assertFalse(keep)
        self.assertEqual(reason, "explicit_pedestrian_access_restriction")

    def test_explicit_foot_yes_overrides_generic_access_no(self):
        keep, reason = pedestrian_edge_decision({
            "highway": "residential",
            "access": "no",
            "access:foot": "yes",
        })
        self.assertTrue(keep)
        self.assertEqual(reason, "pedestrian_access_not_explicitly_prohibited")

    def test_legacy_foot_access_spelling_remains_supported(self):
        keep, reason = pedestrian_edge_decision({
            "highway": "service",
            "foot:access": "private",
        })
        self.assertFalse(keep)
        self.assertEqual(reason, "explicit_pedestrian_access_restriction")


if __name__ == "__main__":
    unittest.main()
