"""Offline routing and pedestrian graph filtering tests."""
import unittest

import networkx as nx

from backend.offline_osm_service import (
    EndpointOutsideGraph,
    build_offline_route_response,
    snap_endpoint,
)
from backend.pedestrian_access import conservative_pedestrian_view, pedestrian_edge_decision


class PedestrianAccessTests(unittest.TestCase):
    def test_retains_residential_service_paths_and_pedestrian_streets(self):
        for highway in ("residential", "service", "path", "footway", "pedestrian", "living_street"):
            self.assertTrue(pedestrian_edge_decision({"highway": highway})[0], highway)

    def test_explicit_foot_access_overrides_generic_access(self):
        self.assertTrue(pedestrian_edge_decision({"highway": "residential", "access": "no", "foot": "yes"})[0])
        self.assertFalse(pedestrian_edge_decision({"highway": "residential", "access": "no"})[0])

    def test_rejects_motorway_and_explicit_foot_restrictions(self):
        self.assertFalse(pedestrian_edge_decision({"highway": "motorway"})[0])
        self.assertFalse(pedestrian_edge_decision({"highway": "footway", "foot": "no"})[0])

    def test_filter_preserves_direction_and_parallel_keys(self):
        graph = nx.MultiDiGraph()
        graph.add_node("a", x=77.6, y=12.9)
        graph.add_node("b", x=77.601, y=12.9)
        graph.add_edge("a", "b", key="walk", highway="footway", length=10)
        graph.add_edge("a", "b", key="private", highway="residential", access="private", length=8)
        filtered, report = conservative_pedestrian_view(graph)
        self.assertTrue(filtered.has_edge("a", "b", "walk"))
        self.assertFalse(filtered.has_edge("a", "b", "private"))
        self.assertFalse(filtered.has_edge("b", "a"))
        self.assertEqual(report["accepted_edge_count"], 1)


class OfflineRouteTests(unittest.TestCase):
    def setUp(self):
        self.graph = nx.MultiDiGraph(crs="EPSG:4326")
        coords = {
            "s": (77.6000, 12.9700),
            "a": (77.6010, 12.9700),
            "b": (77.6005, 12.9710),
            "t": (77.6020, 12.9700),
        }
        for node, (x, y) in coords.items():
            self.graph.add_node(node, x=x, y=y)
        self.graph.add_edge("s", "a", key="primary", highway="residential", length=100.0)
        self.graph.add_edge("a", "t", key="primary", highway="residential", length=100.0)
        self.graph.add_edge("s", "b", key="foot", highway="footway", length=120.0)
        self.graph.add_edge("b", "t", key="foot", highway="footway", length=120.0)
        # A longer parallel edge must not be substituted for the selected keyed edge.
        self.graph.add_edge("s", "a", key="slow", highway="path", length=180.0)

    def test_endpoint_snap_reports_distance_and_rejects_more_than_500m(self):
        snapped = snap_endpoint(self.graph, 12.9700, 77.6000)
        self.assertEqual(snapped["node"], "s")
        self.assertEqual(snapped["snap_distance_m"], 0.0)
        with self.assertRaises(EndpointOutsideGraph):
            snap_endpoint(self.graph, 13.1, 77.7)

    def test_both_algorithms_return_comparable_candidates_and_explicit_metrics(self):
        result = build_offline_route_response(
            self.graph,
            origin_latitude=12.9700,
            origin_longitude=77.6000,
            destination_latitude=12.9700,
            destination_longitude=77.6020,
            algorithm="both",
            k=3,
        )
        self.assertEqual(result["routing_mode"], "offline")
        self.assertEqual(result["routing_algorithm"], "both")
        self.assertEqual(set(result["algorithm_comparison"]["algorithms"]), {"yen", "mps1999"})
        basis = result["algorithm_comparison"]["comparison_basis"]
        self.assertTrue(basis["same_graph"])
        self.assertEqual(basis["graph_node_count"], self.graph.number_of_nodes())
        self.assertEqual(basis["graph_edge_count"], self.graph.number_of_edges())
        self.assertEqual(basis["edge_weight"], "length")
        self.assertEqual(basis["edge_weight_unit"], "metres")
        self.assertEqual(basis["requested_k_per_algorithm"], 3)
        self.assertEqual(basis["benchmark_repetitions"], 3)
        self.assertEqual(basis["execution_time_statistic"], "median")
        for metrics in result["algorithm_comparison"]["algorithms"].values():
            self.assertEqual(metrics["benchmark_run_count"], 3)
            self.assertLessEqual(
                metrics["execution_time_min_ms"],
                metrics["execution_time_median_ms"],
            )
            self.assertLessEqual(
                metrics["execution_time_median_ms"],
                metrics["execution_time_max_ms"],
            )
        self.assertGreaterEqual(result["navigable_route_count"], 1)
        self.assertTrue(all(route["geometry"]["type"] == "LineString" for route in result["routes"]))
        self.assertTrue(all(route["infrastructure_suitability"]["status"] == "unavailable" for route in result["routes"]))
        for route in result["routes"]:
            if route["algorithm"] == "yen":
                self.assertTrue(route["navigation_eligible"])
                self.assertEqual(route["algorithm_metrics"]["repeated_node_count"], 0)

    def test_same_snapped_endpoint_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "same graph node"):
            build_offline_route_response(
                self.graph,
                origin_latitude=12.9700,
                origin_longitude=77.6000,
                destination_latitude=12.9700,
                destination_longitude=77.6000,
                algorithm="yen",
            )


if __name__ == "__main__":
    unittest.main()
