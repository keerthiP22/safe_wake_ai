"""Rebuild the local pedestrian graph from a provenance-tracked OSM XML extract.

This command reads only a local OSM XML file. It never downloads graph data.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import xml.etree.ElementTree as ET
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
from typing import Any

from backend.offline_osm_service import MAX_SNAP_DISTANCE_M, snap_endpoint
from backend.pedestrian_access import conservative_pedestrian_view

DEFAULT_OUTPUT = Path(__file__).resolve().parent.parent / "data" / "offline" / "bengaluru_walk_candidate.graphml"
REQUIRED_WAY_TAGS = (
    "highway", "foot", "access:foot", "foot:access", "foot:forward", "foot:backward",
    "access", "motor_vehicle", "service", "oneway", "oneway:foot",
    "surface", "width", "sidewalk", "lit",
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_osm_xml_metadata(input_xml: Path) -> dict[str, Any]:
    """Read only the OSM XML header; never infer a snapshot date from the filename or mtime."""
    metadata: dict[str, Any] = {
        "generator": None,
        "root_attributes": {},
        "bounds": None,
        "osm_snapshot_timestamp": None,
        "osm_snapshot_date": None,
    }
    try:
        for _, element in ET.iterparse(input_xml, events=("start",)):
            tag = element.tag.rsplit("}", 1)[-1].lower()
            if tag == "osm":
                metadata["generator"] = element.attrib.get("generator")
                metadata["root_attributes"] = dict(element.attrib)
            elif tag == "bounds":
                metadata["bounds"] = dict(element.attrib)
            elif tag in {"meta", "note"}:
                timestamp = (
                    element.attrib.get("osm_base")
                    or element.attrib.get("timestamp")
                    or element.attrib.get("last_updated")
                )
                if timestamp:
                    try:
                        parsed = datetime.fromisoformat(
                            str(timestamp).replace("Z", "+00:00")
                        )
                    except ValueError:
                        parsed = None
                    if parsed is not None:
                        metadata["osm_snapshot_timestamp"] = str(timestamp)
                        metadata["osm_snapshot_date"] = parsed.date().isoformat()
            # OSM extract-level metadata is in the XML header. Do not scan node
            # timestamps and mistake an individual object's edit date for the
            # extract snapshot date.
            if tag in {"node", "way", "relation"}:
                break
    except (OSError, ET.ParseError) as exc:
        raise ValueError(f"Unable to read OSM XML header metadata: {exc}") from exc
    return metadata


def parse_required_point(value: str) -> tuple[float, float]:
    """Parse a required coverage point as 'latitude,longitude'."""
    try:
        parts = [float(part.strip()) for part in value.split(",")]
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError(
            "Coverage point must be latitude,longitude."
        ) from exc
    if len(parts) != 2:
        raise argparse.ArgumentTypeError(
            "Coverage point must be latitude,longitude."
        )
    latitude, longitude = parts
    if (
        not math.isfinite(latitude)
        or not math.isfinite(longitude)
        or not -90 <= latitude <= 90
        or not -180 <= longitude <= 180
    ):
        raise argparse.ArgumentTypeError(
            "Coverage point coordinates are outside valid geographic bounds."
        )
    return latitude, longitude


def _graph_bounds(graph: Any) -> list[float]:
    xs = [float(data["x"]) for _, data in graph.nodes(data=True)]
    ys = [float(data["y"]) for _, data in graph.nodes(data=True)]
    return [min(xs), min(ys), max(xs), max(ys)]


def validate_and_filter_graph(
    graph: Any,
    required_points: list[tuple[float, float]],
    *,
    max_snap_distance_m: float = MAX_SNAP_DISTANCE_M,
) -> tuple[Any, dict[str, Any], dict[str, Any]]:
    """Validate graph structure, retained edge weights, CRS and demo coverage."""
    if not required_points:
        raise ValueError(
            "At least one --require-point is required; a graph without an explicit "
            "demonstration coverage check must not be published."
        )
    if not graph.is_directed() or not graph.is_multigraph():
        raise ValueError("Input must produce a directed NetworkX MultiDiGraph.")
    if graph.number_of_nodes() == 0 or graph.number_of_edges() == 0:
        raise ValueError("OSM XML extract produced an empty graph.")

    try:
        from pyproj import CRS
        crs = CRS.from_user_input(graph.graph.get("crs"))
    except Exception as exc:
        raise ValueError("Graph CRS is missing or invalid.") from exc
    if crs.to_epsg() != 4326:
        raise ValueError(f"Graph CRS must be EPSG:4326, got {crs.to_string()}.")

    for node, data in graph.nodes(data=True):
        try:
            longitude, latitude = float(data["x"]), float(data["y"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Node {node!r} is missing numeric x/y coordinates.") from exc
        if (
            not math.isfinite(longitude)
            or not math.isfinite(latitude)
            or not -180 <= longitude <= 180
            or not -90 <= latitude <= 90
        ):
            raise ValueError(f"Node {node!r} has invalid WGS84 coordinates.")

    filtered, filter_summary = conservative_pedestrian_view(graph)
    if filtered.number_of_edges() == 0:
        raise ValueError("No edges remain after pedestrian-access filtering.")

    invalid_weights: list[tuple[Any, Any, Any]] = []
    for u, v, key, attributes in filtered.edges(keys=True, data=True):
        raw_length = attributes.get("length")
        try:
            length = float(raw_length)
        except (TypeError, ValueError):
            invalid_weights.append((u, v, key))
            continue
        if isinstance(raw_length, bool) or not math.isfinite(length) or length <= 0:
            invalid_weights.append((u, v, key))
    if invalid_weights:
        raise ValueError(
            f"{len(invalid_weights)} retained graph edges have missing, non-finite "
            "or non-positive length weights."
        )

    snaps = []
    for latitude, longitude in required_points:
        snap = snap_endpoint(
            filtered,
            latitude,
            longitude,
            max_distance_m=max_snap_distance_m,
        )
        snaps.append({
            "requested": {"latitude": latitude, "longitude": longitude},
            "resolved": snap["resolved"],
            "snap_distance_m": snap["snap_distance_m"],
            "within_limit": True,
        })

    validation = {
        "crs": "EPSG:4326",
        "node_count": filtered.number_of_nodes(),
        "edge_count": filtered.number_of_edges(),
        "bounds_west_south_east_north": _graph_bounds(filtered),
        "maximum_endpoint_snap_distance_m": max_snap_distance_m,
        "required_point_snaps": snaps,
        "all_required_points_covered": True,
    }
    return filtered, filter_summary, validation


def build_graph(
    input_xml: Path,
    output_graphml: Path,
    *,
    source_url: str | None,
    collection_date: str | None,
    required_points: list[tuple[float, float]],
) -> dict[str, Any]:
    """Build, validate and atomically publish a GraphML graph from local OSM XML."""
    if not input_xml.is_file():
        raise FileNotFoundError(f"OSM XML extract not found: {input_xml}")
    if input_xml.suffix.lower() not in {".osm", ".xml"}:
        raise ValueError("Input must be a local .osm or .xml extract; PBF is not read directly.")
    if source_url is not None and not source_url.strip().startswith(("https://", "http://")):
        raise ValueError("--source-url, when supplied, must be an original HTTP(S) download URL.")
    xml_metadata = inspect_osm_xml_metadata(input_xml)
    if collection_date is None:
        inferred_date = xml_metadata.get("osm_snapshot_date")
        if not inferred_date:
            raise ValueError(
                "The OSM XML header does not expose an extract snapshot date. "
                "Supply --collection-date using the source extract's actual date; "
                "do not infer it from the filename or file modification time."
            )
        parsed_date = date.fromisoformat(inferred_date)
        collection_date_source = "osm_xml_header"
    else:
        try:
            parsed_date = date.fromisoformat(collection_date)
        except ValueError as exc:
            raise ValueError("--collection-date must use YYYY-MM-DD.") from exc
        collection_date_source = "explicit_user_supplied"

    try:
        import osmnx as ox
    except ImportError as exc:
        raise RuntimeError("OSMnx is required. Install backend/requirements.txt.") from exc

    original_way_tags = list(ox.settings.useful_tags_way)
    ox.settings.useful_tags_way = list(dict.fromkeys(
        [*original_way_tags, *REQUIRED_WAY_TAGS]
    ))
    try:
        # Keep the source's directed edges and all components. This is
        # intentionally conservative: do not infer reverse walking arcs from
        # a motor-vehicle one-way tag. Review oneway:foot and foot directional
        # tags in the source data before relying on a particular corridor.
        graph = ox.graph_from_xml(
            input_xml,
            bidirectional=False,
            simplify=False,
            retain_all=True,
        )
        graph = ox.distance.add_edge_lengths(graph)
        graph = ox.simplification.simplify_graph(graph)
    finally:
        ox.settings.useful_tags_way = original_way_tags

    graph, filter_summary, validation = validate_and_filter_graph(
        graph, required_points
    )
    input_hash = sha256_file(input_xml)
    provenance = {
        "builder": "backend.build_offline_graph",
        "builder_version": 1,
        "source_url": source_url,
        "source_url_status": "recorded" if source_url else "not_recorded",
        "source_description": (
            "Original download URL supplied by the user."
            if source_url else
            "Locally supplied OSM XML extract; original download URL was not recorded."
        ),
        "source_file_name": input_xml.name,
        "source_file_sha256": input_hash,
        "source_file_size_bytes": input_xml.stat().st_size,
        "collection_date": parsed_date.isoformat(),
        "collection_date_source": collection_date_source,
        "osm_xml_header_metadata": xml_metadata,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "input_format": "OSM XML",
        "graph_direction_policy": (
            "OSMnx directed edges retained; no reverse arcs inferred from "
            "motor-vehicle one-way tags"
        ),
        "pedestrian_filter": filter_summary,
        "validation": validation,
    }
    graph.graph["created_date"] = parsed_date.isoformat()
    graph.graph["source"] = source_url or provenance["source_description"]
    graph.graph["safewalk_provenance_json"] = json.dumps(
        provenance, sort_keys=True, separators=(",", ":")
    )
    graph.graph["safewalk_pedestrian_filter_json"] = json.dumps(
        filter_summary, sort_keys=True, separators=(",", ":")
    )

    output_graphml = output_graphml.expanduser().resolve()
    output_graphml.parent.mkdir(parents=True, exist_ok=True)
    sidecar = output_graphml.with_suffix(output_graphml.suffix + ".provenance.json")

    graph_temp: Path | None = None
    sidecar_temp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=output_graphml.name + ".",
            suffix=".tmp.graphml",
            dir=output_graphml.parent,
            delete=False,
        ) as handle:
            graph_temp = Path(handle.name)
        ox.io.save_graphml(graph, filepath=graph_temp)
        graph_hash = sha256_file(graph_temp)
        provenance["graph_file_sha256"] = graph_hash
        provenance["graph_file_size_bytes"] = graph_temp.stat().st_size

        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            prefix=sidecar.name + ".",
            suffix=".tmp",
            dir=sidecar.parent,
            delete=False,
        ) as handle:
            sidecar_temp = Path(handle.name)
            json.dump(provenance, handle, indent=2, sort_keys=True)
            handle.write("\n")

        os.replace(graph_temp, output_graphml)
        graph_temp = None
        os.replace(sidecar_temp, sidecar)
        sidecar_temp = None
    finally:
        for temporary in (graph_temp, sidecar_temp):
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    return {
        "graph_path": str(output_graphml),
        "provenance_path": str(sidecar),
        "graph_sha256": provenance["graph_file_sha256"],
        **validation,
        "pedestrian_filter": filter_summary,
        "source_file_sha256": input_hash,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build a local Bengaluru pedestrian GraphML from an OSM XML extract."
    )
    parser.add_argument("--input", type=Path, required=True, help="Local .osm/.xml extract.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output GraphML path.")
    parser.add_argument("--source-url", default=None, help="Original HTTP(S) download URL, when known; do not invent one.")
    parser.add_argument("--collection-date", default=None, help="Actual OSM extract date (YYYY-MM-DD); if omitted, read from an explicit OSM XML header timestamp when available.")
    parser.add_argument(
        "--require-point",
        action="append",
        type=parse_required_point,
        required=True,
        metavar="LAT,LON",
        help="Required demonstration coverage point; repeat for all start/end areas.",
    )
    return parser


def main() -> int:
    args = _build_parser().parse_args()
    try:
        result = build_graph(
            args.input,
            args.output,
            source_url=args.source_url,
            collection_date=args.collection_date,
            required_points=args.require_point,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Graph build failed: {exc}", file=__import__("sys").stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
