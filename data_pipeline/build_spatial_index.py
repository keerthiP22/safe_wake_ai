"""Build the SafeWalk read-only SQLite spatial index from cleaned OSM datasets."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import sqlite3
import tempfile
import time
from typing import Any

import pandas as pd
import shapely
from shapely import wkb
from shapely.geometry import shape

from data_pipeline.collect_osm import atomic_write_json, sha256_file


CATEGORY_INPUTS = {
    "roads": ("cleaned_bengaluru_pedestrian_roads.csv", "pedestrian_roads"),
    "crossings": ("cleaned_bengaluru_crossings.csv", "crossings"),
    "street_lamps": ("cleaned_bengaluru_street_lamps.csv", "street_lamps"),
    "lit_features": ("cleaned_bengaluru_lit_features.csv", "lit_features"),
    "buildings": ("cleaned_bengaluru_buildings.csv", "buildings"),
    "establishments": ("cleaned_bengaluru_establishments.csv", "establishments"),
}
REQUIRED_CONTEXT_CATEGORIES = ("roads", "crossings", "street_lamps", "lit_features")
REQUIRED_OBJECTIVE1_SOURCE_CATEGORIES = (
    "pedestrian_roads", "crossings", "lit_features",
    "street_lamps", "buildings", "establishments",
)
REQUIRED_OBJECTIVE1_DATASET_CATEGORIES = tuple(CATEGORY_INPUTS)
SCHEMA_VERSION = 2


def _metadata_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _parse_geometry(value: Any):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Geometry value is missing.")
    geometry = shape(json.loads(value))
    if geometry.is_empty or not geometry.is_valid:
        raise ValueError("Geometry is empty or invalid.")
    return geometry


def _safe_numeric_osm_id(osm_id: Any) -> str | None:
    text = str(osm_id or "").strip()
    if "/" in text:
        text = text.rsplit("/", 1)[-1]
    try:
        return str(int(text))
    except (TypeError, ValueError):
        return None


def _category_source_manifest(
    category: str,
    path: Path,
    frame: pd.DataFrame,
    invalid_rows: int,
    inserted_rows: int,
) -> dict[str, Any]:
    geometry_types: Counter[str] = Counter()
    missing_tags: Counter[str] = Counter()
    bounds: list[tuple[float, float, float, float]] = []
    if "geometry" in frame.columns:
        for raw in frame["geometry"].tolist():
            try:
                geometry = _parse_geometry(raw)
                geometry_types[geometry.geom_type] += 1
                bounds.append(geometry.bounds)
            except (ValueError, TypeError, json.JSONDecodeError):
                continue
    for column in frame.columns:
        if column in {"osm_id", "element_type", "geometry", "geometry_type", "source_tile_id", "source_query_hash", "original_tags_json"}:
            continue
        if frame[column].isna().any():
            missing_tags[column] = int(frame[column].isna().sum())
    bbox = None
    if bounds:
        bbox = [
            min(v[0] for v in bounds),
            min(v[1] for v in bounds),
            max(v[2] for v in bounds),
            max(v[3] for v in bounds),
        ]
    return {
        "category": category,
        "filename": path.name,
        "sha256": sha256_file(path),
        "size_bytes": path.stat().st_size,
        "input_rows": int(len(frame)),
        "inserted_rows": int(inserted_rows),
        "invalid_geometry_rows": int(invalid_rows),
        "bbox_wsen": bbox,
        "geometry_type_counts": dict(sorted(geometry_types.items())),
        "missing_tag_counts": dict(sorted(missing_tags.items())),
    }


def _read_collection_manifest(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Collection manifest not found: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("tiles"), list):
        raise ValueError("Collection manifest is missing its tile definitions.")
    definitions = payload.get("query_definitions")
    if not isinstance(definitions, dict):
        raise ValueError("Collection manifest is missing query_definitions.")
    successful = payload.get("successful_queries")
    unresolved = payload.get("failed_or_incomplete_queries")
    if not isinstance(successful, list) or not isinstance(unresolved, list):
        raise ValueError("Collection manifest is missing query outcome records.")
    return payload



def _collection_scope_complete(collection: dict[str, Any], categories: tuple[str, ...]) -> tuple[bool, int, int]:
    """Verify one and only one successful outcome per required tile/category pair."""
    tiles = collection.get("tiles")
    definitions = collection.get("query_definitions")
    successes = collection.get("successful_queries")
    unresolved = collection.get("failed_or_incomplete_queries")
    if not isinstance(tiles, list) or not tiles:
        return False, 0, 0
    if not isinstance(definitions, dict) or not set(categories).issubset(definitions):
        return False, 0, len(tiles) * len(categories)
    tile_ids = [
        str(tile.get("tile_id"))
        for tile in tiles
        if isinstance(tile, dict) and tile.get("tile_id") is not None
    ]
    expected = {(tile_id, category) for tile_id in tile_ids for category in categories}
    if len(tile_ids) != len(tiles) or len(expected) != len(tiles) * len(categories):
        return False, 0, len(tiles) * len(categories)
    successful_statuses = {
        "downloaded", "resumed", "empty", "resumed_empty",
        "success", "ok", "complete", "completed", "valid_empty",
    }
    successful_pairs: list[tuple[str, str]] = []
    invalid_outcome = False
    for item in successes if isinstance(successes, list) else []:
        if not isinstance(item, dict):
            invalid_outcome = True
            continue
        category = str(item.get("category") or "")
        tile_id = item.get("tile_id")
        pair = (str(tile_id), category) if tile_id is not None else None
        if pair not in expected:
            continue
        if str(item.get("status") or "").strip().lower() not in successful_statuses:
            invalid_outcome = True
            continue
        successful_pairs.append(pair)
    successful_set = set(successful_pairs)
    has_duplicates = len(successful_pairs) != len(successful_set)
    unresolved_items = unresolved if isinstance(unresolved, list) else [unresolved]
    has_unresolved = False
    for item in unresolved_items:
        if not isinstance(item, dict) or item.get("tile_id") is None:
            has_unresolved = True
            continue
        pair = (str(item.get("tile_id")), str(item.get("category") or ""))
        # A separately collected optional category must not invalidate a
        # narrower route-context scope; the full six-category scope includes it.
        if pair in expected:
            has_unresolved = True
    completed = len(expected & successful_set)
    complete = (
        bool(expected)
        and expected.issubset(successful_set)
        and not has_duplicates
        and not invalid_outcome
        and not has_unresolved
    )
    return complete, completed, len(expected)


def _context_coverage_manifest(collection: dict[str, Any]) -> dict[str, Any]:
    """Validate every required tile/category pair for local route context."""
    required_aliases = {
        "pedestrian_roads": "roads",
        "crossings": "crossings",
        "street_lamps": "street_lamps",
        "lit_features": "lit_features",
    }
    accepted_statuses = {"downloaded", "resumed", "empty", "resumed_empty"}
    tiles = collection.get("tiles", [])
    query_definitions = collection.get("query_definitions", {})
    successful = collection.get("successful_queries", [])
    unresolved = collection.get("failed_or_incomplete_queries", [])

    retained_definitions = {
        source: query_definitions[source]
        for source in required_aliases
        if source in query_definitions
    }
    retained_successful = [
        item for item in successful
        if isinstance(item, dict) and item.get("category") in required_aliases
    ]
    retained_unresolved = [
        item for item in unresolved
        if isinstance(item, dict) and item.get("category") in required_aliases
    ]

    expected_pairs = {
        (str(tile.get("tile_id")), category)
        for tile in tiles
        if isinstance(tile, dict) and tile.get("tile_id") is not None
        for category in required_aliases
    }
    successful_pairs: list[tuple[str, str]] = [
        (str(item.get("tile_id")), str(item.get("category")))
        for item in retained_successful
        if item.get("status") in accepted_statuses
    ]
    successful_pair_set = set(successful_pairs)
    duplicate_pairs = sorted(
        f"{tile_id}:{category}"
        for tile_id, category in set(successful_pairs)
        if successful_pairs.count((tile_id, category)) > 1
    )
    missing_pairs = sorted(
        f"{tile_id}:{category}"
        for tile_id, category in expected_pairs - successful_pair_set
    )
    invalid_status_pairs = [
        f"{item.get('tile_id')}:{item.get('category')}"
        for item in retained_successful
        if item.get("status") not in accepted_statuses
    ]
    unresolved_pairs = [
        f"{item.get('tile_id')}:{item.get('category')}"
        for item in retained_unresolved
    ]

    complete = (
        set(retained_definitions) == set(required_aliases)
        and bool(expected_pairs)
        and successful_pair_set == expected_pairs
        and not duplicate_pairs
        and not invalid_status_pairs
        and not retained_unresolved
    )
    return {
        **collection,
        "query_definitions": retained_definitions,
        "successful_queries": retained_successful,
        "failed_or_incomplete_queries": retained_unresolved,
        "query_completion": {
            "expected_tile_category_queries": len(expected_pairs),
            "completed_tile_category_queries": len(successful_pair_set & expected_pairs),
            "all_categories_complete": complete,
            "all_tiles_covered": complete,
            "missing_tile_category_queries": missing_pairs,
            "duplicate_tile_category_queries": duplicate_pairs,
            "invalid_status_tile_category_queries": invalid_status_pairs,
            "unresolved_tile_category_queries": unresolved_pairs,
        },
    }


def build_index(
    *,
    data_directory: Path,
    collection_manifest_path: Path,
    output_path: Path,
    quality_report_path: Path | None = None,
    allow_incomplete_coverage: bool = False,
) -> dict[str, Any]:
    started = time.perf_counter()
    data_directory = data_directory.expanduser().resolve()
    collection_manifest_path = collection_manifest_path.expanduser().resolve()
    output_path = output_path.expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if collection_manifest_path == output_path:
        raise ValueError("Collection manifest and SQLite output must be different files.")

    collection = _read_collection_manifest(collection_manifest_path)
    context_manifest = _context_coverage_manifest(collection)
    required_missing = [
        source for source in REQUIRED_OBJECTIVE1_SOURCE_CATEGORIES
        if source not in collection.get("query_definitions", {})
    ]
    if required_missing and not allow_incomplete_coverage:
        raise ValueError(
            "Collection manifest does not define required Objective 1 source categories: "
            + ", ".join(required_missing)
        )
    data_collection_complete, completed_source_queries, expected_source_queries = _collection_scope_complete(
        collection,
        REQUIRED_OBJECTIVE1_SOURCE_CATEGORIES,
    )
    if not data_collection_complete and not allow_incomplete_coverage:
        raise ValueError(
            "Unresolved required OSM tile/category queries are present, or required tile/category "
            "queries are missing or unresolved for the full Objective 1 collection (roads, crossings, "
            "lighting, street lamps, buildings and establishments). Resolve them or explicitly use "
            "--allow-incomplete-coverage."
        )

    accepted_statuses = {
        "downloaded", "resumed", "empty", "resumed_empty",
        "success", "ok", "complete", "completed", "valid_empty",
    }
    successful_sources: dict[str, set[tuple[str, str]]] = {}
    for outcome in collection.get("successful_queries", []):
        if not isinstance(outcome, dict) or outcome.get("status") not in accepted_statuses:
            continue
        category_name = str(outcome.get("category") or "")
        tile_id = outcome.get("tile_id")
        query_hash = outcome.get("query_hash")
        if tile_id is None or not query_hash:
            continue
        successful_sources.setdefault(category_name, set()).add(
            (str(tile_id), str(query_hash))
        )

    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{output_path.name}.",
        suffix=".building.sqlite",
        dir=output_path.parent,
    )
    os.close(fd)
    temporary_path = Path(temporary_name)
    temporary_path.unlink(missing_ok=True)

    source_manifest_rows: list[dict[str, Any]] = []
    inserted_total = 0
    invalid_total = 0
    invalid_required_total = 0
    invalid_objective1_total = 0
    missing_required_datasets: list[str] = []
    missing_context_datasets: list[str] = []
    try:
        connection = sqlite3.connect(temporary_path)
        try:
            connection.execute("PRAGMA journal_mode=OFF")
            connection.execute("PRAGMA synchronous=OFF")
            connection.execute("PRAGMA temp_store=MEMORY")
            connection.executescript("""
                CREATE TABLE feature_records (
                    feature_id INTEGER PRIMARY KEY,
                    category TEXT NOT NULL,
                    element_type TEXT NOT NULL,
                    osm_id TEXT NOT NULL,
                    osm_numeric_id TEXT,
                    geometry_type TEXT NOT NULL,
                    geometry_wkb BLOB NOT NULL,
                    tags_json TEXT NOT NULL,
                    source_attributes_json TEXT NOT NULL,
                    minx REAL NOT NULL,
                    miny REAL NOT NULL,
                    maxx REAL NOT NULL,
                    maxy REAL NOT NULL,
                    UNIQUE(category, element_type, osm_id)
                );
                CREATE VIRTUAL TABLE feature_rtree USING rtree(
                    feature_id, minx, maxx, miny, maxy
                );
                CREATE TABLE metadata (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL
                );
                CREATE TABLE source_manifest (
                    category TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    input_rows INTEGER NOT NULL,
                    inserted_rows INTEGER NOT NULL,
                    invalid_geometry_rows INTEGER NOT NULL,
                    bbox_wsen_json TEXT,
                    geometry_type_counts_json TEXT NOT NULL,
                    missing_tag_counts_json TEXT NOT NULL
                );
                CREATE INDEX idx_feature_records_category
                    ON feature_records(category);
                CREATE INDEX idx_feature_records_osm_id
                    ON feature_records(element_type, osm_id);
            """)

            insert_sql = """
                INSERT INTO feature_records (
                    category, element_type, osm_id, osm_numeric_id, geometry_type,
                    geometry_wkb, tags_json, source_attributes_json,
                    minx, miny, maxx, maxy
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """
            rtree_sql = "INSERT INTO feature_rtree VALUES (?, ?, ?, ?, ?)"

            for category, (filename, source_category) in CATEGORY_INPUTS.items():
                path = data_directory / filename
                if not path.is_file():
                    if category in REQUIRED_OBJECTIVE1_DATASET_CATEGORIES:
                        missing_required_datasets.append(filename)
                    if category in REQUIRED_CONTEXT_CATEGORIES:
                        missing_context_datasets.append(filename)
                    if category in REQUIRED_OBJECTIVE1_DATASET_CATEGORIES and not allow_incomplete_coverage:
                        raise FileNotFoundError(
                            f"Required Objective 1 cleaned OSM dataset is missing: {path}"
                        )
                    continue

                frame = pd.read_csv(path)
                inserted = 0
                invalid = 0
                seen: set[tuple[str, str]] = set()
                source_keys = successful_sources.get(source_category, set())
                for row in frame.to_dict(orient="records"):
                    source_tile_id = str(row.get("source_tile_id") or "").strip()
                    source_query_hash = str(row.get("source_query_hash") or "").strip()
                    if (
                        not source_tile_id
                        or not source_query_hash
                        or (source_tile_id, source_query_hash) not in source_keys
                    ):
                        osm_id_for_error = str(row.get("osm_id") or "<unknown>")
                        raise ValueError(
                            f"Cleaned dataset {filename} row {osm_id_for_error} does not map "
                            "to a successful tile/category query in the supplied collection manifest."
                        )
                    try:
                        element_type = str(row.get("element_type") or "").strip().lower()
                        osm_id = str(row.get("osm_id") or "").strip()
                        if element_type not in {"node", "way", "relation"} or not osm_id:
                            raise ValueError("Missing OSM element identity.")
                        if "/" not in osm_id:
                            osm_id = f"{element_type}/{osm_id}"
                        key = (element_type, osm_id)
                        if key in seen:
                            continue
                        seen.add(key)
                        geometry = _parse_geometry(row.get("geometry"))
                        tags_raw = row.get("original_tags_json")
                        tags = json.loads(tags_raw) if isinstance(tags_raw, str) and tags_raw else {}
                        if not isinstance(tags, dict):
                            raise ValueError("Original OSM tags must decode to an object.")
                        bounds = geometry.bounds
                        if len(bounds) != 4:
                            raise ValueError("Geometry has no usable bounds.")
                        source_attributes = {
                            key: value
                            for key, value in row.items()
                            if key not in {"geometry", "original_tags_json", "source_osm_metadata_json"}
                            and value is not None
                            and not (isinstance(value, float) and pd.isna(value))
                        }
                        osm_metadata_raw = row.get("source_osm_metadata_json")
                        if isinstance(osm_metadata_raw, str) and osm_metadata_raw:
                            osm_metadata = json.loads(osm_metadata_raw)
                            if isinstance(osm_metadata, dict):
                                source_attributes["osm_metadata"] = osm_metadata
                        cursor = connection.execute(
                            insert_sql,
                            (
                                "roads" if category == "roads" else category,
                                element_type,
                                osm_id,
                                _safe_numeric_osm_id(osm_id),
                                geometry.geom_type,
                                sqlite3.Binary(wkb.dumps(geometry)),
                                _metadata_json(tags),
                                _metadata_json(source_attributes),
                                float(bounds[0]),
                                float(bounds[1]),
                                float(bounds[2]),
                                float(bounds[3]),
                            ),
                        )
                        feature_id = int(cursor.lastrowid)
                        connection.execute(
                            rtree_sql,
                            (
                                feature_id,
                                float(bounds[0]),
                                float(bounds[2]),
                                float(bounds[1]),
                                float(bounds[3]),
                            ),
                        )
                        inserted += 1
                    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
                        invalid += 1
                invalid_total += invalid
                if source_category in REQUIRED_OBJECTIVE1_SOURCE_CATEGORIES:
                    invalid_objective1_total += invalid
                if category in REQUIRED_CONTEXT_CATEGORIES:
                    invalid_required_total += invalid
                inserted_total += inserted
                source_meta = _category_source_manifest(category, path, frame, invalid, inserted)
                source_manifest_rows.append(source_meta)
                bbox = source_meta["bbox_wsen"]
                connection.execute(
                    """
                    INSERT INTO source_manifest (
                        category, filename, sha256, size_bytes, input_rows,
                        inserted_rows, invalid_geometry_rows, bbox_wsen_json,
                        geometry_type_counts_json, missing_tag_counts_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        source_meta["category"],
                        source_meta["filename"],
                        source_meta["sha256"],
                        source_meta["size_bytes"],
                        source_meta["input_rows"],
                        source_meta["inserted_rows"],
                        source_meta["invalid_geometry_rows"],
                        _metadata_json(bbox) if bbox else None,
                        _metadata_json(source_meta["geometry_type_counts"]),
                        _metadata_json(source_meta["missing_tag_counts"]),
                    ),
                )

            # The source index must not silently claim full corridor coverage
            # after dropping malformed geometry/identity rows from a core category.
            if invalid_objective1_total and not allow_incomplete_coverage:
                raise ValueError(
                    f"{invalid_objective1_total} invalid rows were found across required Objective 1 "
                    "datasets. Repair/rebuild the cleaned data or explicitly use "
                    "--allow-incomplete-coverage."
                )

            route_context_data_quality_complete = (
                invalid_required_total == 0 and not missing_context_datasets
            )
            context_manifest["route_context_data_quality"] = {
                "complete": route_context_data_quality_complete,
                "invalid_required_category_rows": invalid_required_total,
                "missing_context_datasets": missing_context_datasets,
            }
            if not route_context_data_quality_complete:
                context_manifest["query_completion"]["all_categories_complete"] = False
                context_manifest["query_completion"]["all_tiles_covered"] = False

            # Source manifest is an input artifact itself.
            collection_hash = sha256_file(collection_manifest_path)
            data_hashes = {
                item["category"]: item["sha256"]
                for item in source_manifest_rows
            }
            metadata_documents = {
                "schema_version": SCHEMA_VERSION,
                "crs": "EPSG:4326",
                "collection_metadata": context_manifest,
                "collection_metadata_full": collection,
                "objective1_data_collection_complete": (
                    data_collection_complete
                    and not missing_required_datasets
                    and invalid_objective1_total == 0
                ),
                "objective1_completed_tile_category_queries": completed_source_queries,
                "objective1_expected_tile_category_queries": expected_source_queries,
                "collection_metadata_sha256": collection_hash,
                "collection_provenance": {
                    "run_id": collection.get("run_id"),
                    "source": collection.get("source"),
                    "collection_timestamp_utc": collection.get("collection_timestamp_utc"),
                    "osm_snapshot_timestamp": collection.get("osm_snapshot_timestamp"),
                    "snapshot_timestamp_status": (
                        "available" if collection.get("osm_snapshot_timestamp")
                        else "unknown_from_available_metadata"
                    ),
                    "study_area_bounds_wsen": collection.get("study_area_bounds_wsen"),
                    "query_completion": context_manifest.get("query_completion"),
                },
                "dataset_sha256": data_hashes,
                "build_environment": {
                    "python_version": platform.python_version(),
                    "sqlite_version": sqlite3.sqlite_version,
                    "shapely_version": shapely.__version__,
                    "pandas_version": pd.__version__,
                    "platform": platform.platform(),
                    "built_at_utc": datetime.now(timezone.utc).isoformat(),
                },
            }
            for key, value in metadata_documents.items():
                connection.execute(
                    "INSERT INTO metadata (key, value_json) VALUES (?, ?)",
                    (key, _metadata_json(value)),
                )

            connection.commit()
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise RuntimeError(f"SQLite integrity_check failed: {integrity}")
            missing_rtree = connection.execute("""
                SELECT COUNT(*) FROM feature_records AS f
                LEFT JOIN feature_rtree AS r ON r.feature_id=f.feature_id
                WHERE r.feature_id IS NULL
            """).fetchone()[0]
            dangling_rtree = connection.execute("""
                SELECT COUNT(*) FROM feature_rtree AS r
                LEFT JOIN feature_records AS f ON f.feature_id=r.feature_id
                WHERE f.feature_id IS NULL
            """).fetchone()[0]
            record_count = connection.execute("SELECT COUNT(*) FROM feature_records").fetchone()[0]
            rtree_count = connection.execute("SELECT COUNT(*) FROM feature_rtree").fetchone()[0]
            if missing_rtree or dangling_rtree or record_count != rtree_count:
                raise RuntimeError(
                    "R-tree consistency check failed: "
                    f"records={record_count}, rtree={rtree_count}, "
                    f"missing={missing_rtree}, dangling={dangling_rtree}"
                )
            connection.execute("ANALYZE")
            connection.commit()
            page_count = connection.execute("PRAGMA page_count").fetchone()[0]
            page_size = connection.execute("PRAGMA page_size").fetchone()[0]
        finally:
            connection.close()

        os.replace(temporary_path, output_path)
    finally:
        temporary_path.unlink(missing_ok=True)

    duration = time.perf_counter() - started
    result = {
        "output_path": str(output_path),
        "database_size_bytes": output_path.stat().st_size,
        "feature_count": inserted_total,
        "invalid_rows": invalid_total,
        "rtree_count": rtree_count,
        "integrity_check": "ok",
        "source_manifest": source_manifest_rows,
        "collection_run_id": collection.get("run_id"),
        "collection_manifest_sha256": sha256_file(collection_manifest_path),
        "context_coverage_complete": (
            context_manifest.get("query_completion", {}).get("all_categories_complete", False)
            and invalid_required_total == 0
            and not missing_context_datasets
        ),
        "invalid_required_category_rows": invalid_required_total,
        "missing_required_datasets": missing_required_datasets,
        "missing_context_datasets": missing_context_datasets,
        "data_collection_complete": (
            data_collection_complete
            and not missing_required_datasets
            and invalid_objective1_total == 0
        ),
        "invalid_objective1_rows": invalid_objective1_total,
        "completed_tile_category_queries": completed_source_queries,
        "expected_tile_category_queries": expected_source_queries,
        "build_duration_seconds": round(duration, 3),
        "sqlite_page_count": int(page_count),
        "sqlite_page_size_bytes": int(page_size),
    }
    if quality_report_path is not None and quality_report_path.is_file():
        result["data_quality_report_sha256"] = sha256_file(quality_report_path)
    build_report = output_path.with_suffix(output_path.suffix + ".build.json")
    atomic_write_json(build_report, result)
    result["build_report"] = str(build_report)
    return result


def _safe_numeric_osm_id(osm_id: str) -> str | None:
    try:
        return str(int(osm_id.rsplit("/", 1)[-1]))
    except (TypeError, ValueError):
        return None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-directory", type=Path, default=Path("data"))
    parser.add_argument("--collection-manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--quality-report", type=Path, default=Path("data/processed/objective1_data_quality_report.json"))
    parser.add_argument("--allow-incomplete-coverage", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    result = build_index(
        data_directory=args.data_directory,
        collection_manifest_path=args.collection_manifest,
        output_path=args.output,
        quality_report_path=args.quality_report,
        allow_incomplete_coverage=args.allow_incomplete_coverage,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["integrity_check"] == "ok" else 2


if __name__ == "__main__":
    raise SystemExit(main())
