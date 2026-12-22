import unittest

from backend.k_shortest_paths import RouteAlgorithmError, generate_local_routes


class FakeMultiDiGraph:
    """Small NetworkX MultiDiGraph-compatible fixture with keyed directed arcs."""

    def __init__(self, edges):
        self._edges = list(edges)
        self.nodes = list(dict.fromkeys(
            node for u, v, key, data in self._edges for node in (u, v)
        ))

    def is_directed(self):
        return True

    def edges(self, keys=False, data=False):
        for u, v, key, attrs in self._edges:
            row = (u, v)
            if keys:
                row += (key,)
            if data:
                row += (attrs,)
            yield row

    def out_edges(self, node, keys=False, data=False):
        for u, v, key, attrs in self._edges:
            if u != node:
                continue
            row = (u, v)
            if keys:
                row += (key,)
            if data:
                row += (attrs,)
            yield row


class KShortestPathTests(unittest.TestCase):
    def test_yen_returns_loopless_routes_in_non_decreasing_cost_order(self):
        graph = FakeMultiDiGraph([
            ("s", "a", 0, {"length": 1.0}),
            ("a", "t", 0, {"length": 1.0}),
            ("s", "b", 0, {"length": 1.2}),
            ("b", "t", 0, {"length": 1.0}),
            ("s", "t", 0, {"length": 3.0}),
            ("a", "b", 0, {"length": 0.3}),
        ])
        routes = generate_local_routes(graph, "s", "t", "yen", 3)
        self.assertEqual(len(routes), 3)
        self.assertEqual([round(route.cost, 5) for route in routes], [2.0, 2.2, 2.3])
        self.assertTrue(all(route.loopless for route in routes))
        self.assertEqual(len({route.edges for route in routes}), 3)

    def test_yen_preserves_parallel_edge_keys_as_distinct_routes(self):
        graph = FakeMultiDiGraph([
            ("s", "a", "footway", {"length": 1.0}),
            ("s", "a", "path", {"length": 1.1}),
            ("a", "t", 0, {"length": 1.0}),
        ])
        routes = generate_local_routes(graph, "s", "t", "yen", 2)
        self.assertEqual(len(routes), 2)
        self.assertEqual(routes[0].edges[0], ("s", "a", "footway"))
        self.assertEqual(routes[1].edges[0], ("s", "a", "path"))

    def test_mps_ranks_unconstrained_walks_and_preserves_edge_keys(self):
        graph = FakeMultiDiGraph([
            ("s", "t", "direct", {"length": 1.0}),
            ("s", "a", "short", {"length": 1.0}),
            ("a", "t", "finish", {"length": 1.0}),
            ("a", "b", "cycle-out", {"length": 1.0}),
            ("b", "a", "cycle-back", {"length": 1.0}),
        ])
        routes = generate_local_routes(graph, "s", "t", "mps1999", 4)
        self.assertEqual(len(routes), 4)
        self.assertEqual([route.cost for route in routes], [1.0, 2.0, 4.0, 6.0])
        self.assertEqual(routes[0].edges, (("s", "t", "direct"),))
        self.assertEqual(routes[2].nodes, ("s", "a", "b", "a", "t"))
        self.assertEqual(routes[3].nodes, ("s", "a", "b", "a", "b", "a", "t"))
        self.assertFalse(routes[2].loopless)
        self.assertFalse(routes[3].loopless)

    def test_mps_rejects_zero_length_edges(self):
        graph = FakeMultiDiGraph([
            ("s", "t", 0, {"length": 1.0}),
            ("s", "a", 0, {"length": 0.0}),
            ("a", "t", 0, {"length": 1.0}),
        ])
        with self.assertRaisesRegex(RouteAlgorithmError, "strictly positive"):
            generate_local_routes(graph, "s", "t", "mps1999", 3)

    def test_missing_route_or_unreachable_target_returns_empty_list(self):
        graph = FakeMultiDiGraph([("s", "a", 0, {"length": 1.0})])
        self.assertEqual(generate_local_routes(graph, "s", "t", "yen", 3), [])
        self.assertEqual(generate_local_routes(graph, "s", "t", "mps1999", 3), [])

    def test_rejects_invalid_algorithm_and_candidate_count(self):
        graph = FakeMultiDiGraph([("s", "t", 0, {"length": 1.0})])
        with self.assertRaises(RouteAlgorithmError):
            generate_local_routes(graph, "s", "t", "eppstein", 3)
        with self.assertRaises(RouteAlgorithmError):
            generate_local_routes(graph, "s", "t", "yen", 0)


if __name__ == "__main__":
    unittest.main()
