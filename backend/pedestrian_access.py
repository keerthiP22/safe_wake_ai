"""Conservative pedestrian-access filtering for OSMnx directed graphs."""
from __future__ import annotations

from collections import Counter
from typing import Any

DISALLOWED_HIGHWAYS = {
    "motorway", "motorway_link", "trunk", "trunk_link",
    "construction", "proposed", "raceway", "bus_guideway",
}
RESTRICTED_ACCESS = {"no", "private"}
RESTRICTED_FOOT = {"no", "private", "agricultural", "forestry"}
RESTRICTED_SERVICE = {"driveway", "parking_aisle"}


def _values(value: Any) -> set[str]:
    if value is None:
        return set()
    if isinstance(value, (list, tuple, set)):
        return {str(item).strip().lower() for item in value if str(item).strip()}
    return {part.strip().lower() for part in str(value).split(";") if part.strip()}


def pedestrian_edge_decision(data: dict[str, Any]) -> tuple[bool, str]:
    """Return (accepted, reason) without inferring pedestrian access from motor access."""
    highways = _values(data.get("highway"))
    if not highways:
        return False, "missing_highway_tag"
    if highways & DISALLOWED_HIGHWAYS:
        return False, "motorway_or_non_walkable_road_class"

    # OSM's pedestrian-specific key is access:foot. Keep the legacy
    # foot:access spelling as a compatibility fallback, then use the common
    # foot tag. Any explicit pedestrian access value overrides generic access.
    foot_access = (
        _values(data.get("foot"))
        or _values(data.get("access:foot"))
        or _values(data.get("foot:access"))
    )
    generic_access = _values(data.get("access"))

    # Explicit pedestrian access takes precedence over the generic access tag.
    if foot_access & RESTRICTED_FOOT:
        return False, "explicit_pedestrian_access_restriction"
    if not foot_access and generic_access & RESTRICTED_ACCESS:
        return False, "generic_access_restriction_without_foot_override"

    services = _values(data.get("service"))
    if services & RESTRICTED_SERVICE and not (
        foot_access & {"yes", "designated", "permissive"}
    ):
        return False, "restricted_service_road_without_foot_override"

    # Residential, service roads, paths, living streets and pedestrian streets
    # are retained unless their pedestrian access tags explicitly prohibit use.
    return True, "pedestrian_access_not_explicitly_prohibited"


def conservative_pedestrian_view(graph: Any) -> tuple[Any, dict[str, Any]]:
    """Copy a directed keyed graph and remove edges explicitly unsuitable for walking."""
    if not callable(getattr(graph, "is_directed", None)) or not graph.is_directed():
        raise ValueError("Pedestrian filtering requires a directed graph.")
    if not callable(getattr(graph, "is_multigraph", None)) or not graph.is_multigraph():
        raise ValueError("Pedestrian filtering requires a keyed MultiDiGraph.")

    filtered = graph.copy()
    rejected: Counter[str] = Counter()
    accepted = 0
    to_remove: list[tuple[Any, Any, Any]] = []

    for u, v, key, data in graph.edges(keys=True, data=True):
        keep, reason = pedestrian_edge_decision(data)
        if keep:
            accepted += 1
        else:
            rejected[reason] += 1
            to_remove.append((u, v, key))

    filtered.remove_edges_from(to_remove)
    isolated = list(__import__("networkx").isolates(filtered))
    filtered.remove_nodes_from(isolated)

    summary = {
        "accepted_edge_count": accepted,
        "rejected_edge_count": len(to_remove),
        "rejected_by_reason": dict(sorted(rejected.items())),
        "removed_isolated_node_count": len(isolated),
        "direction_preserved": True,
        "parallel_edge_keys_preserved": True,
    }
    return filtered, summary
