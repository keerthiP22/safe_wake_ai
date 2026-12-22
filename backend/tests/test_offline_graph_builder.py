"""Validation tests for the local OSM XML-to-GraphML builder."""
import unittest

import networkx as nx

from backend.build_offline_graph import (
    parse_required_point,
    validate_and_filter_graph,
)


class OfflineGraphBuilderTests(unittest.TestCase):
    def _graph(self):
        graph = nx.MultiDiGraph(crs="EPSG:4326")
        graph.add_node("a", x=77.6000, y=12.9700)
        graph.add_node("b", x=77.6010, y=12.9700)
        graph.add_edge(
            "a", "b", key="walk",
            highway="footway",
            length=110.0,
            foot="designated",
            oneway="yes",
        )
        return graph

    def test_default_output_uses_candidate_name_not_existing_demo_graph(self):
        from backend.build_offline_graph import DEFAULT_OUTPUT
        self.assertEqual(DEFAULT_OUTPUT.name, "bengaluru_walk_candidate.graphml")

    def test_extract_date_is_read_only_from_xml_header_metadata(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from backend.build_offline_graph import inspect_osm_xml_metadata

        with TemporaryDirectory() as temp:
            xml = Path(temp) / "extract.osm"
            xml.write_text(
                '<?xml version="1.0"?>'
                '<osm version="0.6" generator="osmium">'
                '<bounds minlat="12.7" minlon="77.3" maxlat="13.4" maxlon="77.9"/>'
                '<meta osm_base="2026-12-01T00:00:00Z"/>'
                '<node id="1" lat="12.9" lon="77.5"/>'
                '</osm>',
                encoding="utf-8",
            )
            metadata = inspect_osm_xml_metadata(xml)
            self.assertEqual(metadata["generator"], "osmium")
            self.assertEqual(metadata["osm_snapshot_date"], "2026-12-01")
            self.assertEqual(metadata["osm_snapshot_timestamp"], "2026-12-01T00:00:00Z")

    def test_extract_date_is_not_guessed_from_file_when_xml_has_no_snapshot_metadata(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from backend.build_offline_graph import inspect_osm_xml_metadata

        with TemporaryDirectory() as temp:
            xml = Path(temp) / "bengaluru_region_261201.osm"
            xml.write_text(
                '<osm version="0.6" generator="osmium">'
                '<bounds minlat="12.7" minlon="77.3" maxlat="13.4" maxlon="77.9"/>'
                '<node id="1" lat="12.9" lon="77.5"/>'
                '</osm>',
                encoding="utf-8",
            )
            metadata = inspect_osm_xml_metadata(xml)
            self.assertIsNone(metadata["osm_snapshot_date"])

    def test_parse_required_point_and_reject_invalid_coordinates(self):
        self.assertEqual(parse_required_point("12.97, 77.6"), (12.97, 77.6))
        with self.assertRaises(Exception):
            parse_required_point("12.97")
        with self.assertRaises(Exception):
            parse_required_point("91,77.6")

    def test_validates_graph_and_required_coverage(self):
        filtered, report, validation = validate_and_filter_graph(
            self._graph(), [(12.9700, 77.6000)]
        )
        self.assertTrue(filtered.is_directed())
        self.assertTrue(filtered.is_multigraph())
        self.assertEqual(filtered.number_of_edges(), 1)
        self.assertEqual(report["accepted_edge_count"], 1)
        self.assertTrue(validation["all_required_points_covered"])
        self.assertEqual(validation["required_point_snaps"][0]["snap_distance_m"], 0.0)

    def test_requires_at_least_one_coverage_checkpoint(self):
        with self.assertRaisesRegex(ValueError, "--require-point"):
            validate_and_filter_graph(self._graph(), [])

    def test_rejects_wrong_crs(self):
        graph = self._graph()
        graph.graph["crs"] = "EPSG:3857"
        with self.assertRaisesRegex(ValueError, "EPSG:4326"):
            validate_and_filter_graph(graph, [(12.97, 77.6)])

    def test_rejects_missing_or_non_positive_lengths(self):
        graph = self._graph()
        graph["a"]["b"]["walk"]["length"] = 0
        with self.assertRaisesRegex(ValueError, "non-positive length"):
            validate_and_filter_graph(graph, [(12.97, 77.6)])

    def test_rejects_edges_without_pedestrian_access_classification(self):
        graph = self._graph()
        graph["a"]["b"]["walk"].pop("highway")
        with self.assertRaisesRegex(ValueError, "No edges remain"):
            validate_and_filter_graph(graph, [(12.97, 77.6)])


if __name__ == "__main__":
    unittest.main()
