"""K-shortest route generation for directed, keyed road graphs.

Yen returns loopless paths. Martins–Pascoal–Santos (1999), Algorithm 3,
ranks unconstrained walks and may repeat internal nodes. Both preserve
MultiDiGraph edge keys and accept an edge-weight attribute such as "length".
"""
from __future__ import annotations

from dataclasses import dataclass
import heapq
import itertools
import math
from typing import Any, Hashable, Iterable, Literal

Node = Hashable
Edge = tuple[Node, Node, Hashable]
Algorithm = Literal["yen", "mps1999"]


@dataclass(frozen=True)
class RoutePath:
    nodes: tuple[Node, ...]
    edges: tuple[Edge, ...]
    cost: float
    loopless: bool


class RouteAlgorithmError(ValueError):
    """Invalid graph, edge weight, or algorithm configuration."""


def _edge_rows(graph: Any, node: Node) -> Iterable[tuple[Node, Node, Hashable, dict[str, Any]]]:
    try:
        rows = graph.out_edges(node, keys=True, data=True)
    except (AttributeError, TypeError) as exc:
        raise RouteAlgorithmError(
            "The graph must expose directed keyed out_edges(..., keys=True, data=True)."
        ) from exc
    yield from rows


def _weight(data: dict[str, Any], weight: str) -> float:
    raw = data.get(weight)
    if isinstance(raw, bool):
        raise RouteAlgorithmError(f"Edge weight {weight!r} must be a finite number.")
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise RouteAlgorithmError(f"Every edge must contain numeric {weight!r} weight.") from exc
    if not math.isfinite(value):
        raise RouteAlgorithmError(f"Edge weight {weight!r} must be finite.")
    if value < 0:
        raise RouteAlgorithmError("K-shortest routing requires non-negative edge weights.")
    return value


def _shortest_path(
    graph: Any,
    source: Node,
    target: Node,
    *,
    weight: str,
    banned_nodes: frozenset[Node] = frozenset(),
    banned_edges: frozenset[Edge] = frozenset(),
) -> RoutePath | None:
    """Dijkstra with edge-key-aware exclusions."""
    if source in banned_nodes or target in banned_nodes:
        return None
    if source == target:
        return RoutePath((source,), (), 0.0, True)

    counter = itertools.count()
    queue: list[tuple[float, int, Node]] = [(0.0, next(counter), source)]
    distances: dict[Node, float] = {source: 0.0}
    predecessor: dict[Node, tuple[Node, Edge]] = {}
    settled: set[Node] = set()

    while queue:
        distance, _, node = heapq.heappop(queue)
        if node in settled or distance > distances.get(node, math.inf):
            continue
        settled.add(node)
        if node == target:
            break
        for u, v, key, data in _edge_rows(graph, node):
            edge = (u, v, key)
            if edge in banned_edges or v in banned_nodes or v in settled:
                continue
            candidate = distance + _weight(data, weight)
            if candidate < distances.get(v, math.inf):
                distances[v] = candidate
                predecessor[v] = (u, edge)
                heapq.heappush(queue, (candidate, next(counter), v))

    if target not in distances:
        return None

    nodes_reversed: list[Node] = [target]
    edges_reversed: list[Edge] = []
    cursor = target
    while cursor != source:
        previous = predecessor.get(cursor)
        if previous is None:
            return None
        parent, edge = previous
        edges_reversed.append(edge)
        nodes_reversed.append(parent)
        cursor = parent
    nodes = tuple(reversed(nodes_reversed))
    edges = tuple(reversed(edges_reversed))
    return RoutePath(nodes, edges, float(distances[target]), len(set(nodes)) == len(nodes))


def _path_cost(graph: Any, edges: tuple[Edge, ...], weight: str) -> float:
    values: dict[Edge, float] = {}
    for u in dict.fromkeys(edge[0] for edge in edges):
        for edge_u, edge_v, key, data in _edge_rows(graph, u):
            edge = (edge_u, edge_v, key)
            if edge in edges:
                values[edge] = _weight(data, weight)
    missing = [edge for edge in edges if edge not in values]
    if missing:
        raise RouteAlgorithmError(f"Generated route contains missing graph edges: {missing[:3]!r}")
    return math.fsum(values[edge] for edge in edges)


def _yen_paths(graph: Any, source: Node, target: Node, k: int, weight: str) -> list[RoutePath]:
    first = _shortest_path(graph, source, target, weight=weight)
    if first is None or not first.edges:
        return []
    accepted = [first]
    accepted_keys = {first.edges}
    candidate_keys: set[tuple[Edge, ...]] = set()
    heap: list[tuple[float, int, RoutePath]] = []
    counter = itertools.count()

    while len(accepted) < k:
        previous = accepted[-1]
        for spur_index in range(len(previous.nodes) - 1):
            root_nodes = previous.nodes[: spur_index + 1]
            root_edges = previous.edges[:spur_index]
            spur_node = root_nodes[-1]
            banned_edges: set[Edge] = set()
            for path in accepted:
                if (
                    len(path.edges) > spur_index
                    and path.nodes[: spur_index + 1] == root_nodes
                    and path.edges[:spur_index] == root_edges
                ):
                    banned_edges.add(path.edges[spur_index])
            spur = _shortest_path(
                graph,
                spur_node,
                target,
                weight=weight,
                banned_nodes=frozenset(root_nodes[:-1]),
                banned_edges=frozenset(banned_edges),
            )
            if spur is None or not spur.edges:
                continue
            combined_edges = root_edges + spur.edges
            if combined_edges in accepted_keys or combined_edges in candidate_keys:
                continue
            combined_nodes = root_nodes + spur.nodes[1:]
            if len(set(combined_nodes)) != len(combined_nodes):
                continue
            candidate = RoutePath(
                combined_nodes,
                combined_edges,
                _path_cost(graph, combined_edges, weight),
                True,
            )
            candidate_keys.add(combined_edges)
            heapq.heappush(heap, (candidate.cost, next(counter), candidate))

        next_path = None
        while heap:
            _, _, candidate = heapq.heappop(heap)
            if candidate.edges not in accepted_keys:
                next_path = candidate
                break
        if next_path is None:
            break
        accepted.append(next_path)
        accepted_keys.add(next_path.edges)
    return accepted


def _mps_paths(graph: Any, source: Node, target: Node, k: int, weight: str) -> list[RoutePath]:
    """MPS 1999 Algorithm 3 (sorted forward-star form).

    The paper's unconstrained variant ranks walks, not only loopless paths.
    Strictly positive edge weights rule out zero-cost cycles and guarantee a
    finite ranking of walks.
    """
    if source == target:
        return []

    reverse: dict[Node, list[tuple[Node, Edge, float]]] = {}
    all_rows: dict[Node, list[tuple[Node, Node, Hashable, float]]] = {}
    try:
        nodes = list(graph.nodes)
        edges_iter = graph.edges(keys=True, data=True)
    except (AttributeError, TypeError) as exc:
        raise RouteAlgorithmError("MPS requires a directed keyed graph with nodes and edges.") from exc

    for u, v, key, data in edges_iter:
        edge_weight = _weight(data, weight)
        if edge_weight <= 0:
            raise RouteAlgorithmError(
                "MPS1999 requires strictly positive edge weights; zero-cost cycles make the walk ranking non-finite."
            )
        edge = (u, v, key)
        reverse.setdefault(v, []).append((u, edge, edge_weight))
        all_rows.setdefault(u, []).append((u, v, key, edge_weight))

    # Shortest-path tree rooted at target, found by Dijkstra on reversed arcs.
    counter = itertools.count()
    queue: list[tuple[float, int, Node]] = [(0.0, next(counter), target)]
    distance_to_target: dict[Node, float] = {target: 0.0}
    shortest_next: dict[Node, Edge] = {}
    settled: set[Node] = set()
    while queue:
        distance, _, node = heapq.heappop(queue)
        if node in settled or distance > distance_to_target.get(node, math.inf):
            continue
        settled.add(node)
        for predecessor, edge, edge_weight in reverse.get(node, ()):
            if predecessor in settled:
                continue
            candidate = distance + edge_weight
            if candidate < distance_to_target.get(predecessor, math.inf):
                distance_to_target[predecessor] = candidate
                shortest_next[predecessor] = edge
                heapq.heappush(queue, (candidate, next(counter), predecessor))
    if source not in distance_to_target:
        return []

    # Sorted forward-star form: each node's arcs are sorted by reduced cost.
    sorted_outgoing: dict[Node, list[tuple[float, int, Edge, float]]] = {}
    stable_index = 0
    for u in nodes:
        for _, v, key, edge_weight in all_rows.get(u, ()):
            if v not in distance_to_target or u not in distance_to_target:
                continue
            reduced = edge_weight + distance_to_target[v] - distance_to_target[u]
            if reduced < 0 and abs(reduced) < 1e-8:
                reduced = 0.0
            if reduced < 0:
                raise RouteAlgorithmError("MPS reduced cost became negative; shortest-path tree is inconsistent.")
            edge = (u, v, key)
            sorted_outgoing.setdefault(u, []).append((reduced, stable_index, edge, edge_weight))
            stable_index += 1
        sorted_outgoing.setdefault(u, []).sort(key=lambda item: (item[0], item[1]))

    def shortest_tree_path(start: Node) -> RoutePath | None:
        if start not in distance_to_target:
            return None
        path_nodes: list[Node] = [start]
        path_edges: list[Edge] = []
        current = start
        seen: set[Node] = set()
        while current != target:
            if current in seen:
                raise RouteAlgorithmError("Shortest-path tree contains a cycle.")
            seen.add(current)
            edge = shortest_next.get(current)
            if edge is None:
                return None
            path_edges.append(edge)
            current = edge[1]
            path_nodes.append(current)
        return RoutePath(tuple(path_nodes), tuple(path_edges), distance_to_target[start], True)

    first = shortest_tree_path(source)
    if first is None or not first.edges:
        return []

    # Repeated graph-node visits are separate nodes in the MPS pseudo-tree.
    # Track outgoing arcs by full path prefix, not merely by graph node.
    tree_outgoing: dict[tuple[Edge, ...], set[Edge]] = {}

    def add_to_tree(prefix: tuple[Edge, ...], suffix: tuple[Edge, ...]) -> None:
        current_prefix = prefix
        for edge in suffix:
            tree_outgoing.setdefault(current_prefix, set()).add(edge)
            current_prefix = current_prefix + (edge,)

    add_to_tree((), first.edges)

    candidates: list[tuple[float, int, RoutePath, int]] = []
    candidate_keys: set[tuple[Edge, ...]] = set()
    selected_keys: set[tuple[Edge, ...]] = {first.edges}
    serial = itertools.count()
    ranked = [first]
    selected = first
    deviation_index = 0

    while len(ranked) < k:
        prefix_costs = [0.0]
        for edge in selected.edges:
            edge_weight = next(
                item[3] for item in sorted_outgoing[edge[0]] if item[2] == edge
            )
            prefix_costs.append(prefix_costs[-1] + edge_weight)

        # The terminal target is not a deviation node: every walk terminates
        # at its first arrival there, consistent with the paper's definition.
        for index in range(deviation_index, len(selected.nodes) - 1):
            node = selected.nodes[index]
            prefix = selected.edges[:index]
            available = next(
                (
                    item for item in sorted_outgoing.get(node, ())
                    if item[2] not in tree_outgoing.get(prefix, set())
                ),
                None,
            )
            if available is None:
                continue
            _, _, deviation_edge, edge_weight = available
            head = deviation_edge[1]
            suffix = shortest_tree_path(head)
            if suffix is None:
                continue

            new_edges = prefix + (deviation_edge,) + suffix.edges
            if new_edges in candidate_keys or new_edges in selected_keys:
                add_to_tree(prefix, (deviation_edge,) + suffix.edges)
                continue
            new_nodes = selected.nodes[: index + 1] + (head,) + suffix.nodes[1:]
            candidate = RoutePath(
                new_nodes,
                new_edges,
                float(prefix_costs[index] + edge_weight + suffix.cost),
                len(set(new_nodes)) == len(new_nodes),
            )
            heapq.heappush(candidates, (candidate.cost, next(serial), candidate, index))
            candidate_keys.add(new_edges)
            add_to_tree(prefix, (deviation_edge,) + suffix.edges)

        if not candidates:
            break
        _, _, selected, deviation_index = heapq.heappop(candidates)
        candidate_keys.discard(selected.edges)
        if selected.edges in selected_keys:
            continue
        selected_keys.add(selected.edges)
        ranked.append(selected)
    return ranked


def generate_local_routes(
    graph: Any,
    source: Node,
    target: Node,
    algorithm: Algorithm | str = "yen",
    k: int = 3,
    *,
    weight: str = "length",
) -> list[RoutePath]:
    """Return up to k ranked routes, retaining directed multigraph edge keys.

    Yen returns loopless paths. MPS 1999 ranks unconstrained walks, which may
    repeat internal nodes. Both algorithms rank by the requested weight.
    """
    if algorithm not in {"yen", "mps1999"}:
        raise RouteAlgorithmError("algorithm must be 'yen' or 'mps1999'.")
    if isinstance(k, bool) or not isinstance(k, int) or k < 1 or k > 20:
        raise RouteAlgorithmError("k must be an integer between 1 and 20.")
    if not isinstance(weight, str) or not weight.strip():
        raise RouteAlgorithmError("weight must be a non-empty edge attribute name.")
    is_directed = getattr(graph, "is_directed", None)
    if callable(is_directed) and not is_directed():
        raise RouteAlgorithmError("K-shortest route generation requires a directed graph.")
    if algorithm == "yen":
        return _yen_paths(graph, source, target, k, weight)
    return _mps_paths(graph, source, target, k, weight)
