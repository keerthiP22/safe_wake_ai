"""Normalize raw tiled OSM GeoJSON into SafeWalk's cleaned CSV datasets.

No attribute is inferred from missing OSM tags. The original OSM element type,
ID, full geometry and tags are retained alongside the model-compatible columns.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import tempfile
from typing import Any

import pandas as pd
from shapely.geometry import shape
from shapely.validation import explain_validity

from backend.pedestrian_access import pedestrian_edge_decision
from data_pipeline.collect_osm import atomic_write_json, sha256_file


CATEGORY_FILES = {
    "pedestrian_roads": "cleaned_bengaluru_pedestrian_roads.csv",
    "crossings": "cleaned_bengaluru_crossings.csv",
    "lit_features": "cleaned_bengaluru_lit_features.csv",
    "street_lamps": "cleaned_bengaluru_street_lamps.csv",
    "buildings": "cleaned_bengaluru_buildings.csv",
    "establishments": "cleaned_bengaluru_establishments.csv",
}

ROAD_TAG_FIELDS = (
    "highway", "foot", "access", "access:foot", "foot:access", "service",
    "surface", "width", "sidewalk", "sidewalk:both", "sidewalk:left",
    "sidewalk:right", "lit", "oneway", "oneway:foot", "foot:forward",
    "foot:backward", "access:forward", "access:backward", "bridge", "tunnel",
    "smoothness", "tracktype", "incline",
)

CROSSING_TAG_FIELDS = (
    "crossing", "crossing:signals", "crossing:markings", "crossing:island",
    "kerb", "tactile_paving", "highway", "footway", "traffic_signals", "button_operated",
)

LAMP_TAG_FIELDS = ("man_made", "highway", "lamp_type", "light:method", "support", "height")
LIT_TAG_FIELDS = ("lit", "highway", "building", "amenity", "landuse", "leisure", "tourism", "name")
BUILDING_TAG_FIELDS = ("building", "building:levels", "building:use", "amenity", "name", "shop", "office")
ESTABLISHMENT_TAG_FIELDS = (
    "amenity", "healthcare", "shop", "tourism", "leisure", "office",
    "public_transport", "name", "brand", "operator", "opening_hours", "building",
)
SOURCE_METADATA_FIELDS = ("version", "timestamp", "changeset", "uid", "user")
BASE_COLUMNS = (
    "osm_id", "element_type", "geometry_type", "geometry",
    "original_tags_json", "source_osm_metadata_json",
    "source_tile_id", "source_query_hash",
)
CATEGORY_COLUMNS = {
    "pedestrian_roads": BASE_COLUMNS + (
        "road_type", "foot_access", "access", "access_foot", "sidewalk",
        "sidewalk_both", "sidewalk_left", "sidewalk_right", "lit", "surface",
        "width", "service", "oneway", "oneway_foot", "foot_forward",
        "foot_backward", "bridge", "tunnel",
    ),
    "crossings": BASE_COLUMNS + (
        "crossing_type", "highway", "footway", "signals", "markings", "crossing_island",
        "kerb", "tactile_paving", "longitude", "latitude",
    ),
    "street_lamps": BASE_COLUMNS + (
        "lamp_type", "man_made", "highway", "light_method", "support",
        "height", "longitude", "latitude",
    ),
    "lit_features": BASE_COLUMNS + LIT_TAG_FIELDS,
    "buildings": BASE_COLUMNS + BUILDING_TAG_FIELDS,
    "establishments": BASE_COLUMNS + ("primary_category", "subcategory") + ESTABLISHMENT_TAG_FIELDS,
}


def _normal_scalar(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (list, tuple, set)):
        cleaned = [_normal_scalar(item) for item in value]
        cleaned = [item for item in cleaned if item is not None]
        return ";".join(str(item) for item in cleaned) if cleaned else None
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return value


def _parse_osm_identity(properties: dict[str, Any]) -> tuple[str, str]:
    element_type = properties.get("element") or properties.get("osm_type") or properties.get("type")
    raw_id = properties.get("id") or properties.get("osm_id")
    if isinstance(raw_id, str) and "/" in raw_id and not element_type:
        prefix, raw_id = raw_id.split("/", 1)
        element_type = prefix
    element_type = str(element_type or "").strip().lower()
    if element_type in {"relation", "rel"}:
        element_type = "relation"
    elif element_type in {"way", "node"}:
        pass
    else:
        raise ValueError("OSM element type is missing or unsupported.")
    if raw_id is None:
        raise ValueError("OSM element ID is missing.")
    try:
        numeric_id = str(int(raw_id))
    except (TypeError, ValueError):
        numeric_id = str(raw_id).strip()
    if not numeric_id:
        raise ValueError("OSM element ID is empty.")
    return element_type, numeric_id


def _read_raw_features(path: Path) -> list[dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Unable to read raw OSM GeoJSON {path}: {exc}") from exc
    if payload.get("type") != "FeatureCollection" or not isinstance(payload.get("features"), list):
        raise ValueError(f"Raw OSM file is not a GeoJSON FeatureCollection: {path}")
    return payload["features"]


def _iter_raw_records(raw_root: Path, run_id: str, category: str, collection_manifest: dict[str, Any]):
    root = raw_root.expanduser().resolve() / run_id / "raw" / category
    successful = [
        item for item in collection_manifest.get("successful_queries", [])
        if item.get("category") == category
    ]
    for item in successful:
        relative = item.get("feature_file")
        path = raw_root.expanduser().resolve() / run_id / relative if relative else (
            root / f"{item.get('tile_id')}.geojson"
        )
        if not path.is_file():
            raise FileNotFoundError(
                f"Manifest marks {category}/{item.get('tile_id')} as successful but file is missing: {path}"
            )
        expected_hash = item.get("feature_file_sha256")
        if not isinstance(expected_hash, str) or len(expected_hash) != 64:
            raise ValueError(
                f"Raw OSM checkpoint manifest entry for {category}/{item.get('tile_id')} "
                "is missing a valid SHA-256 checksum."
            )
        actual_hash = sha256_file(path)
        if actual_hash.lower() != expected_hash.lower():
            raise ValueError(
                f"Raw OSM checkpoint checksum mismatch for {category}/{item.get('tile_id')}: "
                f"expected {expected_hash}, found {actual_hash}"
            )
        for feature in _read_raw_features(path):
            properties = dict(feature.get("properties") or {})
            geometry = feature.get("geometry")
            yield {
                "properties": properties,
                "geometry": geometry,
                "tile_id": item.get("tile_id"),
                "query_hash": item.get("query_hash"),
            }


def _feature_key(element_type: str, osm_id: str) -> tuple[str, str]:
    return element_type, osm_id


def _geometry_from_geojson(value: Any):
    if not isinstance(value, dict):
        raise ValueError("Feature geometry is missing.")
    geometry = shape(value)
    if geometry.is_empty:
        raise ValueError("Feature geometry is empty.")
    if not geometry.is_valid:
        raise ValueError("Invalid geometry: " + explain_validity(geometry))
    min_x, min_y, max_x, max_y = geometry.bounds
    if (
        not all(math.isfinite(v) for v in (min_x, min_y, max_x, max_y))
        or min_x < -180 or max_x > 180 or min_y < -90 or max_y > 90
    ):
        raise ValueError("Geometry is outside EPSG:4326 coordinate bounds.")
    return geometry


def _record_from_raw(
    raw_record: dict[str, Any],
    *,
    category: str,
) -> dict[str, Any]:
    properties = raw_record["properties"]
    element_type, numeric_id = _parse_osm_identity(properties)
    osm_id = f"{element_type}/{numeric_id}"
    tags = {
        str(key): _normal_scalar(value)
        for key, value in properties.items()
        if key not in {"element", "id", "osm_type", "type", "geometry", *SOURCE_METADATA_FIELDS}
        and _normal_scalar(value) is not None
    }
    geometry = _geometry_from_geojson(raw_record["geometry"])
    return {
        "category": category,
        "element_type": element_type,
        "osm_id": osm_id,
        "osm_id_numeric": numeric_id,
        "geometry": geometry,
        "geometry_type": geometry.geom_type,
        "tags": tags,
        "source_osm_metadata": {key: _normal_scalar(properties.get(key)) for key in SOURCE_METADATA_FIELDS if properties.get(key) is not None},
        "source_tile_id": raw_record.get("tile_id"),
        "source_query_hash": raw_record.get("query_hash"),
    }


def _select_columns(tags: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    return {field: tags.get(field) for field in fields}


def _base_record(record: dict[str, Any]) -> dict[str, Any]:
    geometry = record["geometry"]
    return {
        "osm_id": record["osm_id"],
        "element_type": record["element_type"],
        "geometry_type": record["geometry_type"],
        "geometry": json.dumps(geometry.__geo_interface__, ensure_ascii=False, separators=(",", ":")),
        "original_tags_json": json.dumps(record["tags"], ensure_ascii=False, sort_keys=True),
        "source_osm_metadata_json": json.dumps(record["source_osm_metadata"], ensure_ascii=False, sort_keys=True),
        "source_tile_id": record["source_tile_id"],
        "source_query_hash": record["source_query_hash"],
    }


def _build_category_row(record: dict[str, Any]) -> dict[str, Any]:
    tags = record["tags"]
    base = _base_record(record)
    category = record["category"]
    if category == "pedestrian_roads":
        return {
            **base,
            "road_type": tags.get("highway"),
            "foot_access": tags.get("foot"),
            "access": tags.get("access"),
            "access_foot": tags.get("access:foot") or tags.get("foot:access"),
            "sidewalk": tags.get("sidewalk"),
            "sidewalk_both": tags.get("sidewalk:both"),
            "sidewalk_left": tags.get("sidewalk:left"),
            "sidewalk_right": tags.get("sidewalk:right"),
            "lit": tags.get("lit"),
            "surface": tags.get("surface"),
            "width": tags.get("width"),
            "service": tags.get("service"),
            "oneway": tags.get("oneway"),
            "oneway_foot": tags.get("oneway:foot"),
            "foot_forward": tags.get("foot:forward"),
            "foot_backward": tags.get("foot:backward"),
            "bridge": tags.get("bridge"),
            "tunnel": tags.get("tunnel"),
        }
    if category == "crossings":
        point = record["geometry"].representative_point()
        return {
            **base,
            "crossing_type": tags.get("crossing"),
            "highway": tags.get("highway"),
            "footway": tags.get("footway"),
            "signals": tags.get("crossing:signals") or tags.get("traffic_signals"),
            "markings": tags.get("crossing:markings"),
            "crossing_island": tags.get("crossing:island"),
            "kerb": tags.get("kerb"),
            "tactile_paving": tags.get("tactile_paving"),
            "longitude": point.x,
            "latitude": point.y,
        }
    if category == "street_lamps":
        point = record["geometry"].representative_point()
        return {
            **base,
            "lamp_type": tags.get("lamp_type"),
            "man_made": tags.get("man_made"),
            "highway": tags.get("highway"),
            "light_method": tags.get("light:method"),
            "support": tags.get("support"),
            "height": tags.get("height"),
            "longitude": point.x,
            "latitude": point.y,
        }
    if category == "lit_features":
        return {**base, **_select_columns(tags, LIT_TAG_FIELDS)}
    if category == "buildings":
        return {**base, **_select_columns(tags, BUILDING_TAG_FIELDS)}
    if category == "establishments":
        primary = next(
            ((key, tags[key]) for key in (
                "amenity", "healthcare", "shop", "tourism", "leisure",
                "office", "public_transport",
            ) if tags.get(key) is not None),
            (None, None),
        )
        return {
            **base,
            "primary_category": primary[0],
            "subcategory": primary[1],
            **_select_columns(tags, ESTABLISHMENT_TAG_FIELDS),
        }
    raise ValueError(f"Unsupported data category: {category}")


def _atomic_csv(frame: pd.DataFrame, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.tmp")
    try:
        frame.to_csv(temporary, index=False, encoding="utf-8")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def _audit_category(frame: pd.DataFrame, geometry_column: str = "geometry") -> dict[str, Any]:
    geometry_types: Counter[str] = Counter()
    missing_tags: Counter[str] = Counter()
    bounds: list[tuple[float, float, float, float]] = []
    invalid_rows = 0
    if geometry_column in frame.columns:
        for value in frame[geometry_column]:
            try:
                geometry = shape(json.loads(value)) if isinstance(value, str) else None
                if geometry is None or geometry.is_empty or not geometry.is_valid:
                    invalid_rows += 1
                    continue
                geometry_types[geometry.geom_type] += 1
                bounds.append(geometry.bounds)
            except (ValueError, TypeError, json.JSONDecodeError):
                invalid_rows += 1
    for column in frame.columns:
        if column in {"osm_id", "element_type", "geometry", "geometry_type", "source_tile_id", "source_query_hash", "original_tags_json", "source_osm_metadata_json"}:
            continue
        if frame[column].isna().any():
            missing_tags[column] = int(frame[column].isna().sum())
    bbox = None
    if bounds:
        bbox = [
            min(item[0] for item in bounds),
            min(item[1] for item in bounds),
            max(item[2] for item in bounds),
            max(item[3] for item in bounds),
        ]
    return {
        "rows": int(len(frame)),
        "geometry_type_counts": dict(sorted(geometry_types.items())),
        "invalid_geometry_rows": invalid_rows,
        "bbox_wsen": bbox,
        "missing_tag_counts": dict(sorted(missing_tags.items())),
    }


def prepare(
    *,
    raw_root: Path,
    run_id: str,
    output_directory: Path | None = None,
    report_path: Path | None = None,
) -> dict[str, Any]:
    # Never overwrite the legacy cleaned CSVs currently used by Objective 2.
    # Each collection run gets an isolated, reproducible output directory.
    output_directory = (
        output_directory.expanduser().resolve()
        if output_directory is not None
        else (Path("data/processed") / run_id / "cleaned").resolve()
    )
    report_path = (
        report_path.expanduser().resolve()
        if report_path is not None
        else (Path("data/processed") / run_id / "objective1_data_quality_report.json").resolve()
    )
    raw_root = raw_root.expanduser().resolve()
    run_directory = raw_root / run_id
    manifest_path = run_directory / "collection_metadata.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Collection manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("run_id") != run_id:
        raise ValueError("Collection manifest run_id does not match requested run.")

    outputs: dict[str, pd.DataFrame] = {}
    dedup_stats: dict[str, Any] = {}
    filter_stats: dict[str, Any] = {}
    errors: dict[str, int] = {}
    for category, filename in CATEGORY_FILES.items():
        if category not in manifest.get("query_definitions", {}):
            continue
        records: dict[tuple[str, str], dict[str, Any]] = {}
        duplicate_count = 0
        invalid_geometry_count = 0
        identity_errors = 0
        rejected_access: Counter[str] = Counter()
        raw_count = 0
        for raw_record in _iter_raw_records(raw_root, run_id, category, manifest):
            raw_count += 1
            try:
                record = _record_from_raw(raw_record, category=category)
            except (ValueError, TypeError):
                invalid_geometry_count += 1
                continue
            if category == "pedestrian_roads":
                # The OSM highway tag can occur on nodes (crossings, signals,
                # lamps) as well as ways. Only highway ways are road-segment
                # geometries for route matching and the per-road ML contract.
                if record["element_type"] != "way":
                    rejected_access["non_way_highway_element"] += 1
                    continue
                allowed, reason = pedestrian_edge_decision(record["tags"])
                if not allowed:
                    rejected_access[reason] += 1
                    continue
            key = _feature_key(record["element_type"], record["osm_id_numeric"])
            if key in records:
                duplicate_count += 1
                # Preserve the first complete record. Tile query polygons are
                # clipped but OSMnx returns the full intersecting OSM feature.
                continue
            records[key] = record

        rows = [_build_category_row(record) for record in records.values()]
        frame = pd.DataFrame(rows, columns=CATEGORY_COLUMNS[category])
        target = output_directory.expanduser().resolve() / filename
        _atomic_csv(frame, target)
        outputs[category] = frame
        dedup_stats[category] = {
            "raw_feature_rows": raw_count,
            "unique_feature_rows": len(frame),
            "duplicate_osm_elements_removed": duplicate_count,
        }
        filter_stats[category] = {
            "invalid_geometry_or_identity_rows": invalid_geometry_count,
            "pedestrian_access_rejections": dict(sorted(rejected_access.items())),
        }

    quality = {
        "schema_version": 1,
        "pipeline_version": "1.0.0",
        "run_id": run_id,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "output_directory": str(output_directory),
        "source_collection_manifest": str(manifest_path),
        "source_collection_timestamp_utc": manifest.get("collection_timestamp_utc"),
        "source_snapshot_timestamp": manifest.get("osm_snapshot_timestamp"),
        "source_snapshot_status": (
            "available" if manifest.get("osm_snapshot_timestamp")
            else "not_exposed_by_osmnx_features_query"
        ),
        "study_area_bounds_wsen": manifest.get("study_area_bounds_wsen"),
        "coordinate_reference_system": "EPSG:4326",
        "query_completion": manifest.get("query_completion", {}),
        "failed_or_incomplete_queries": manifest.get("failed_or_incomplete_queries", []),
        "deduplication": dedup_stats,
        "filtering": filter_stats,
        "datasets": {},
    }
    for category, frame in outputs.items():
        filename = CATEGORY_FILES[category]
        target = output_directory.expanduser().resolve() / filename
        category_audit = _audit_category(frame)
        category_audit.update({
            "filename": filename,
            "size_bytes": target.stat().st_size,
            "sha256": sha256_file(target),
        })
        quality["datasets"][category] = category_audit

    quality["quality_report_path"] = str(report_path)
    atomic_write_json(report_path, quality)
    return quality


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw/osm"))
    parser.add_argument("--run-id", required=True)
    parser.add_argument(
        "--output-directory",
        type=Path,
        default=None,
        help="Defaults to data/processed/<run-id>/cleaned to avoid overwriting existing Objective 2 datasets.",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        help="Defaults to data/processed/<run-id>/objective1_data_quality_report.json.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    report = prepare(
        raw_root=args.raw_root,
        run_id=args.run_id,
        output_directory=args.output_directory,
        report_path=args.report,
    )
    print(json.dumps({
        "run_id": report["run_id"],
        "datasets": report["datasets"],
        "incomplete_query_count": len(report["failed_or_incomplete_queries"]),
        "output_directory": report["output_directory"],
        "quality_report": report["quality_report_path"],
    }, indent=2))
    return 0 if not report["failed_or_incomplete_queries"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
