"""Local-only Bengaluru pedestrian routing over a validated GraphML graph.

No network requests are performed by this module. The graph must be supplied
locally through SAFEWALK_GRAPH_PATH or data/offline/bengaluru_walk.graphml.
"""
from __future__ import annotations

from datetime import date
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import time
from typing import Any

from backend.k_shortest_paths import RouteAlgorithmError, RoutePath, generate_local_routes
from backend.pedestrian_access import conservative_pedestrian_view

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GRAPH_PATH = PROJECT_ROOT / "data" / "offline" / "bengaluru_walk.graphml"
MAX_SNAP_DISTANCE_M = 500.0
WALKING_SPEED_MPS = 1.2


class OfflineRoutingError(RuntimeError):
    """Raised when local graph data cannot safely produce an offline route."""


class OfflineGraphUnavailable(OfflineRoutingError):
    """Raised when no validated local graph asset is available."""


class EndpointOutsideGraph(OfflineRoutingError):
    """Raised when an endpoint is too far from the locally covered graph."""


def configured_graph_path() -> Path:
    configured = os.environ.get("SAFEWALK_GRAPH_PATH")
    return Path(configured).expanduser().resolve() if configured else DEFAULT_GRAPH_PATH



def _load_graph_provenance(
    graph_path: Path,
    graph_sha256: str,
    embedded_json: Any = None,
) -> dict[str, Any]:
    """Read embedded provenance and verify the builder's optional checksum sidecar.

    Legacy GraphML without a sidecar remains loadable, but its provenance is
    explicitly marked unverified. A present but invalid sidecar is a hard
    failure: it must never be silently ignored.
    """
    embedded: dict[str, Any] = {}
    if embedded_json not in (None, ""):
        try:
            parsed = json.loads(embedded_json) if isinstance(embedded_json, str) else embedded_json
        except (json.JSONDecodeError, TypeError) as exc:
            raise OfflineGraphUnavailable("Embedded graph provenance JSON is invalid.") from exc
        if not isinstance(parsed, dict):
            raise OfflineGraphUnavailable("Embedded graph provenance must be a JSON object.")
        embedded = parsed

    sidecar = Path(str(graph_path) + ".provenance.json")
    if not sidecar.is_file():
        return {
            **embedded,
            "integrity_status": "embedded_only" if embedded else "legacy_unverified",
            "provenance_sidecar": None,
        }

    try:
        with sidecar.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise OfflineGraphUnavailable(
            f"Graph provenance sidecar is unreadable: {sidecar}"
        ) from exc
    if not isinstance(payload, dict):
        raise OfflineGraphUnavailable("Graph provenance sidecar must contain a JSON object.")

    expected_hash = payload.get("graph_file_sha256")
    if not isinstance(expected_hash, str) or expected_hash.lower() != graph_sha256.lower():
        raise OfflineGraphUnavailable(
            "GraphML checksum does not match its provenance sidecar; rebuild or restore the matching pair."
        )
    expected_size = payload.get("graph_file_size_bytes")
    if isinstance(expected_size, bool) or not isinstance(expected_size, int) or expected_size != graph_path.stat().st_size:
        raise OfflineGraphUnavailable(
            "GraphML file size does not match its provenance sidecar; rebuild or restore the matching pair."
        )

    source_hash = payload.get("source_file_sha256")
    if (
        not isinstance(source_hash, str)
        or len(source_hash) != 64
        or any(character not in "0123456789abcdefABCDEF" for character in source_hash)
    ):
        raise OfflineGraphUnavailable("Graph provenance sidecar has no valid source-file SHA-256.")
    source_url = payload.get("source_url")
    source_url_status = payload.get("source_url_status")
    if source_url is not None:
        if not isinstance(source_url, str) or not source_url.startswith(("https://", "http://")):
            raise OfflineGraphUnavailable("Graph provenance sidecar has an invalid HTTP(S) source URL.")
        if source_url_status not in (None, "recorded"):
            raise OfflineGraphUnavailable("Graph provenance source URL status conflicts with its URL.")
        integrity_status = "verified"
    else:
        description = payload.get("source_description")
        if source_url_status != "not_recorded" or not isinstance(description, str) or not description.strip():
            raise OfflineGraphUnavailable(
                "Graph provenance must include a valid source URL or explicitly state that the URL was not recorded."
            )
        integrity_status = "checksum_verified_source_url_unrecorded"
    try:
        date.fromisoformat(str(payload.get("collection_date")))
    except ValueError as exc:
        raise OfflineGraphUnavailable("Graph provenance sidecar has no valid collection date.") from exc

    return {
        **embedded,
        **payload,
        "source_url": source_url,
        "integrity_status": integrity_status,
        "provenance_sidecar": str(sidecar),
    }

def _load_graph_cached(path_text: str, modified_ns: int, sidecar_modified_ns: int):
    # Both asset timestamps participate in the cache key so replacing only the
    # provenance sidecar cannot leave stale verification metadata in memory.
    del modified_ns, sidecar_modified_ns
    try:
        import osmnx as ox
    except ImportError as exc:
        raise OfflineGraphUnavailable(
            "Offline routing requires OSMnx. Install backend/requirements.txt."
        ) from exc
    try:
        graph = ox.load_graphml(Path(path_text))
    except Exception as exc:
        raise OfflineGraphUnavailable(
            f"Unable to load the configured GraphML pedestrian graph: {exc}"
        ) from exc

    if not graph.is_directed() or not graph.is_multigraph():
        raise OfflineGraphUnavailable("The offline graph must be a directed keyed MultiDiGraph.")
    if not graph.number_of_nodes() or not graph.number_of_edges():
        raise OfflineGraphUnavailable("The offline graph contains no routable nodes or edges.")

    try:
        from pyproj import CRS
        crs = CRS.from_user_input(graph.graph.get("crs", "EPSG:4326"))
        if crs.to_epsg() != 4326:
            raise OfflineGraphUnavailable(
                f"Offline graph CRS must be EPSG:4326; found {crs.to_string()}."
            )
    except OfflineGraphUnavailable:
        raise
    except Exception as exc:
        raise OfflineGraphUnavailable("Offline graph CRS is missing or invalid.") from exc

    for node, data in graph.nodes(data=True):
        try:
            x, y = float(data["x"]), float(data["y"])
        except (KeyError, TypeError, ValueError) as exc:
            raise OfflineGraphUnavailable(
                f"Offline graph node {node!r} is missing numeric longitude/latitude."
            ) from exc
        if not math.isfinite(x) or not math.isfinite(y) or not -180 <= x <= 180 or not -90 <= y <= 90:
            raise OfflineGraphUnavailable(f"Offline graph node {node!r} has invalid coordinates.")

    graph, filter_summary = conservative_pedestrian_view(graph)
    if not graph.number_of_nodes() or not graph.number_of_edges():
        raise OfflineGraphUnavailable("No edges remain after conservative pedestrian-access filtering.")

    digest = hashlib.sha256()
    try:
        with Path(path_text).open("rb") as graph_file:
            for chunk in iter(lambda: graph_file.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise OfflineGraphUnavailable(f"Unable to hash the configured GraphML asset: {exc}") from exc

    graph.graph["safewalk_pedestrian_filter"] = filter_summary
    graph_hash = digest.hexdigest()
    embedded_provenance = graph.graph.get("safewalk_provenance_json")
    verified_provenance = _load_graph_provenance(
        Path(path_text),
        graph_hash,
        embedded_provenance,
    )
    graph.graph["safewalk_graph_provenance"] = {
        "asset_path": path_text,
        "sha256": graph_hash,
        "file_size_bytes": Path(path_text).stat().st_size,
        "graph_crs": "EPSG:4326",
        "osm_data_date": graph.graph.get("created_date") or graph.graph.get("osm_data_date"),
        "source": graph.graph.get("source") or graph.graph.get("created_with"),
        **verified_provenance,
    }
    return graph


def load_offline_graph(graph_path: str | Path | None = None):
    """Load and validate the configured local graph; never downloads data."""
    path = Path(graph_path).expanduser().resolve() if graph_path else configured_graph_path()
    if not path.is_file():
        raise OfflineGraphUnavailable(
            f"Offline walking graph not found at {path}. Configure SAFEWALK_GRAPH_PATH "
            "or provide data/offline/bengaluru_walk.graphml."
        )
    stat = path.stat()
    sidecar = Path(str(path) + ".provenance.json")
    sidecar_mtime_ns = sidecar.stat().st_mtime_ns if sidecar.is_file() else 0
    return _load_graph_cached(str(path), stat.st_mtime_ns, sidecar_mtime_ns)


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    value = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(value)))


def snap_endpoint(graph: Any, latitude: float, longitude: float, *, max_distance_m: float = MAX_SNAP_DISTANCE_M) -> dict[str, Any]:
    if not math.isfinite(latitude) or not math.isfinite(longitude):
        raise ValueError("Endpoint coordinates must be finite.")
    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise ValueError("Endpoint coordinates are outside valid geographic bounds.")
    try:
        import osmnx as ox
        node = ox.distance.nearest_nodes(graph, X=longitude, Y=latitude)
    except Exception:
        # OSMnx's nearest_nodes expects integer OSM node IDs in several
        # versions. String-keyed GraphML fixtures and valid custom graphs
        # use the deterministic coordinate scan below instead.
        node = None

    if node is None:
        best_node, best_distance = None, math.inf
        for candidate, data in graph.nodes(data=True):
            distance = _haversine_m(latitude, longitude, float(data["y"]), float(data["x"]))
            if distance < best_distance:
                best_node, best_distance = candidate, distance
        node, snap_distance = best_node, best_distance
    else:
        data = graph.nodes[node]
        snap_distance = _haversine_m(latitude, longitude, float(data["y"]), float(data["x"]))

    if node is None or not math.isfinite(snap_distance):
        raise OfflineRoutingError("The offline graph has no usable snap candidates.")
    if snap_distance > max_distance_m:
        raise EndpointOutsideGraph(
            f"Endpoint is {snap_distance:.1f} m from the nearest graph node; "
            f"the maximum permitted snap distance is {max_distance_m:.0f} m."
        )
    snapped = graph.nodes[node]
    return {
        "node": node,
        "requested": {"latitude": latitude, "longitude": longitude},
        "resolved": {"latitude": float(snapped["y"]), "longitude": float(snapped["x"])},
        "snap_distance_m": round(float(snap_distance), 2),
        "adjusted": snap_distance > 1.0,
    }


def _edge_data(graph: Any, edge: tuple[Any, Any, Any]) -> dict[str, Any]:
    u, v, key = edge
    data = graph.get_edge_data(u, v, key)
    if data is None:
        raise OfflineRoutingError(f"Generated route references missing keyed edge {edge!r}.")
    return data


def _edge_coordinates(graph: Any, edge: tuple[Any, Any, Any]) -> list[list[float]]:
    u, v, _ = edge
    data = _edge_data(graph, edge)
    geometry = data.get("geometry")
    coords: list[list[float]] = []
    if geometry is not None:
        try:
            raw = list(geometry.coords)
            coords = [[float(x), float(y)] for x, y in raw]
        except (AttributeError, TypeError, ValueError):
            if isinstance(geometry, str):
                try:
                    parsed = json.loads(geometry)
                    raw = parsed.get("coordinates", [])
                    coords = [[float(x), float(y)] for x, y in raw]
                except (json.JSONDecodeError, TypeError, ValueError):
                    coords = []
    if len(coords) < 2:
        start, end = graph.nodes[u], graph.nodes[v]
        coords = [
            [float(start["x"]), float(start["y"])],
            [float(end["x"]), float(end["y"])],
        ]
    start, end = graph.nodes[u], graph.nodes[v]
    forward_error = _haversine_m(float(start["y"]), float(start["x"]), coords[0][1], coords[0][0])
    reverse_error = _haversine_m(float(start["y"]), float(start["x"]), coords[-1][1], coords[-1][0])
    if reverse_error < forward_error:
        coords.reverse()
    return coords


def route_geometry(graph: Any, path: RoutePath) -> dict[str, Any]:
    coordinates: list[list[float]] = []
    for edge in path.edges:
        edge_coords = _edge_coordinates(graph, edge)
        if coordinates and edge_coords and coordinates[-1] == edge_coords[0]:
            coordinates.extend(edge_coords[1:])
        else:
            coordinates.extend(edge_coords)
    if len(coordinates) < 2:
        raise OfflineRoutingError("The generated route has no valid line geometry.")
    return {"type": "LineString", "coordinates": coordinates}


def _route_overlap(left: RoutePath, right: RoutePath) -> float:
    left_set, right_set = set(left.edges), set(right.edges)
    union = left_set | right_set
    return len(left_set & right_set) / len(union) if union else 1.0


def build_offline_route_response(
    graph: Any,
    *,
    origin_latitude: float,
    origin_longitude: float,
    destination_latitude: float,
    destination_longitude: float,
    algorithm: str = "both",
    k: int = 3,
) -> dict[str, Any]:
    """Generate raw algorithm candidates plus explicitly navigation-eligible routes."""
    if algorithm not in {"yen", "mps1999", "both"}:
        raise ValueError("algorithm must be 'yen', 'mps1999', or 'both'.")
    if isinstance(k, bool) or not isinstance(k, int) or not 1 <= k <= 6:
        raise ValueError("k must be an integer between 1 and 6.")

    origin = snap_endpoint(graph, origin_latitude, origin_longitude)
    destination = snap_endpoint(graph, destination_latitude, destination_longitude)
    if origin["node"] == destination["node"]:
        raise ValueError("Origin and destination snap to the same graph node.")

    algorithms = ["yen", "mps1999"] if algorithm == "both" else [algorithm]
    algorithm_results: dict[str, dict[str, Any]] = {}
    candidates: list[tuple[str, int, RoutePath]] = []
    benchmark_runs = 3

    for name in algorithms:
        elapsed_samples: list[float] = []
        paths: list[RoutePath] = []
        try:
            for _ in range(benchmark_runs):
                started = time.perf_counter()
                measured_paths = generate_local_routes(
                    graph,
                    origin["node"],
                    destination["node"],
                    name,
                    k,
                    weight="length",
                )
                elapsed_samples.append((time.perf_counter() - started) * 1000.0)
                paths = measured_paths

            median_ms = statistics.median(elapsed_samples)
            algorithm_results[name] = {
                "status": "ok" if paths else "no_route",
                "execution_time_ms": round(median_ms, 3),
                "execution_time_median_ms": round(median_ms, 3),
                "execution_time_min_ms": round(min(elapsed_samples), 3),
                "execution_time_max_ms": round(max(elapsed_samples), 3),
                "benchmark_run_count": len(elapsed_samples),
                "returned_candidate_count": len(paths),
                "requested_candidate_count": k,
                "path_semantics": "loopless_paths" if name == "yen" else "unconstrained_walks",
                "error": None,
            }
            candidates.extend((name, rank, path) for rank, path in enumerate(paths, start=1))
        except RouteAlgorithmError as exc:
            elapsed_ms = (sum(elapsed_samples) / len(elapsed_samples)) if elapsed_samples else 0.0
            algorithm_results[name] = {
                "status": "unavailable",
                "execution_time_ms": round(elapsed_ms, 3),
                "execution_time_median_ms": round(statistics.median(elapsed_samples), 3) if elapsed_samples else 0.0,
                "execution_time_min_ms": round(min(elapsed_samples), 3) if elapsed_samples else 0.0,
                "execution_time_max_ms": round(max(elapsed_samples), 3) if elapsed_samples else 0.0,
                "benchmark_run_count": len(elapsed_samples),
                "returned_candidate_count": 0,
                "requested_candidate_count": k,
                "path_semantics": "loopless_paths" if name == "yen" else "unconstrained_walks",
                "error": str(exc),
            }

    algorithm_paths = {
        name: [path for candidate_name, _, path in candidates if candidate_name == name]
        for name in algorithms
    }

    route_records: list[dict[str, Any]] = []
    for name, rank, path in candidates:
        geometry = route_geometry(graph, path)
        repeated_nodes = len(path.nodes) - len(set(path.nodes))
        navigation_eligible = path.loopless and len(path.edges) > 0 and len(geometry["coordinates"]) >= 2
        comparisons = {
            other: round(_route_overlap(path, other_path), 4)
            for other in algorithms
            if other != name
            for other_path in algorithm_paths.get(other, [])[:1]
        }
        route_records.append({
            "route_id": f"{name}_route_{rank}",
            "algorithm": name,
            "algorithm_rank": rank,
            "distance_m": round(float(path.cost), 2),
            "duration_s": round(float(path.cost) / WALKING_SPEED_MPS, 1),
            "duration_estimate": "distance / 1.2 m/s; not a live ETA",
            "geometry": geometry,
            "segments": [],
            "osm_status": "unavailable",
            "osm_features": None,
            "infrastructure_suitability": {
                "status": "unavailable",
                "reason": "Local SQLite feature enrichment has not yet been checked for this route.",
                "score": None,
            },
            "algorithm_metrics": {
                "execution_time_ms": algorithm_results[name]["execution_time_ms"],
                "execution_time_median_ms": algorithm_results[name]["execution_time_median_ms"],
                "execution_time_min_ms": algorithm_results[name]["execution_time_min_ms"],
                "execution_time_max_ms": algorithm_results[name]["execution_time_max_ms"],
                "benchmark_run_count": algorithm_results[name]["benchmark_run_count"],
                "returned_candidate_count": algorithm_results[name]["returned_candidate_count"],
                "repeated_node_count": repeated_nodes,
                "loopless": path.loopless,
                "navigation_eligible": navigation_eligible,
                "route_overlap_with_other_algorithm": comparisons,
            },
            "navigation_eligible": navigation_eligible,
            "rejection_reason": None if navigation_eligible else (
                "MPS 1999 ranks unconstrained walks; this candidate repeats nodes and is not suitable for turn-by-turn navigation."
            ),
        })

    eligible = [record for record in route_records if record["navigation_eligible"]]
    recommended = min(eligible, key=lambda record: record["distance_m"]) if eligible else None

    all_edges = [set(path.edges) for _, _, path in candidates]
    diversity = 0.0
    if all_edges:
        union = set().union(*all_edges)
        diversity = len(union) / max(1, sum(len(edges) for edges in all_edges))

    return {
        "status": "ok" if eligible else "no_navigable_route",
        "profile": "foot-walking",
        "routing_mode": "offline",
        "routing_algorithm": algorithm,
        "route_count": len(route_records),
        "navigable_route_count": len(eligible),
        "origin": {
            "requested_name": None,
            "requested": origin["requested"],
            "resolved": origin["resolved"],
            "snap_distance_m": origin["snap_distance_m"],
            "adjusted": origin["adjusted"],
            "warning": (
                f"Origin snapped {origin['snap_distance_m']:.1f} m to the local pedestrian graph."
                if origin["adjusted"] else None
            ),
        },
        "destination": {
            "requested": destination["requested"],
            "resolved": destination["resolved"],
            "snap_distance_m": destination["snap_distance_m"],
            "adjusted": destination["adjusted"],
            "adjustment_reason": (
                f"Destination snapped {destination['snap_distance_m']:.1f} m to the local pedestrian graph."
                if destination["adjusted"] else None
            ),
        },
        "recommended_route_id": recommended["route_id"] if recommended else None,
        "recommendation": ({
            "title": "Shortest navigation-eligible local candidate",
            "route_id": recommended["route_id"],
            "distance_m": recommended["distance_m"],
            "reason": "Selected by length among generated candidates. Infrastructure suitability is not available for this route.",
            "ranking_method": {"weight": "length", "semantics": "shortest among returned algorithm candidates"},
        } if recommended else None),
        "algorithm_comparison": {
            "algorithms": algorithm_results,
            "comparison_basis": {
                "same_graph": True,
                "graph_node_count": graph.number_of_nodes(),
                "graph_edge_count": graph.number_of_edges(),
                "origin_node": str(origin["node"]),
                "destination_node": str(destination["node"]),
                "edge_weight": "length",
                "edge_weight_unit": "metres",
                "requested_k_per_algorithm": k,
                "benchmark_repetitions": benchmark_runs,
                "execution_time_statistic": "median",
            },
            "route_diversity": round(diversity, 4),
            "candidate_count": len(route_records),
            "navigation_eligible_count": len(eligible),
        },
        "graph": {
            "path": str(configured_graph_path()),
            "node_count": graph.number_of_nodes(),
            "edge_count": graph.number_of_edges(),
            "pedestrian_filter": graph.graph.get("safewalk_pedestrian_filter"),
            "provenance": graph.graph.get("safewalk_graph_provenance"),
            "max_endpoint_snap_distance_m": MAX_SNAP_DISTANCE_M,
            "network_requests_made": False,
        },
        "routes": route_records,
    }
