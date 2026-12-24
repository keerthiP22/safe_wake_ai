"""Collect tiled OSM feature snapshots with resumable per-tile/category checkpoints.

The collector deliberately records query failures separately from successful
empty responses. A missing OSM feature is not invented, and an incomplete
tile/category query never counts as covered data.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import logging
import math
import os
import re
from pathlib import Path
import tempfile
import time
from typing import Any
from urllib.parse import urlparse

import geopandas as gpd
import osmnx as ox
from pyproj import CRS, Transformer
from shapely.geometry import Polygon, box, mapping
from shapely.ops import transform

from data_pipeline import PIPELINE_VERSION

LOGGER = logging.getLogger("safewalk.data_pipeline.collect")

STUDY_AREA_WEST_SOUTH_EAST_NORTH = (77.38, 12.78, 77.90, 13.38)
STUDY_AREA_POLYGON = box(*STUDY_AREA_WEST_SOUTH_EAST_NORTH)
STUDY_AREA_CRS = "EPSG:4326"
METRIC_CRS = "EPSG:32643"
TILE_SIZE_METERS = 20_000.0
OVERPASS_TIMEOUT_SECONDS = 180
DEFAULT_ATTEMPTS = 3
DEFAULT_RETRY_DELAY_SECONDS = 2.0

# Each dict is an Overpass union query: matching any one key/value arm is
# sufficient. This mirrors the December collection's four core categories and
# adds buildings and named establishments required by the Review-1 objective.
QUERY_DEFINITIONS: dict[str, dict[str, Any]] = {
    "pedestrian_roads": {"highway": True},
    "crossings": {"highway": "crossing", "crossing": True, "footway": "crossing"},
    "lit_features": {"lit": True},
    "street_lamps": {"man_made": "street_lamp", "highway": "street_lamp"},
    "buildings": {"building": True},
    "establishments": {
        "amenity": True,
        "healthcare": True,
        "shop": True,
        "tourism": True,
        "leisure": True,
        "office": True,
        "public_transport": True,
    },
}

SUCCESS_STATUSES = {"downloaded", "resumed", "empty", "resumed_empty"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _polygon_geojson(gdf: gpd.GeoDataFrame) -> dict[str, Any]:
    """Serialize a GeoDataFrame to portable GeoJSON, including OSM index fields."""
    if gdf.empty:
        return {"type": "FeatureCollection", "features": []}
    frame = gdf.reset_index()
    # OSMnx 2.x names the MultiIndex levels 'element' and 'id'. Keep these
    # identifiers in properties; never rely on GeoJSON's optional feature id.
    text = frame.to_json(drop_id=True, show_bbox=False)
    payload = json.loads(text)
    for feature in payload.get("features", []):
        properties = feature.setdefault("properties", {})
        if properties.get("element") is None and properties.get("type") is not None:
            properties["element"] = properties.pop("type")
    return payload


def _write_geojson(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, payload)


def _tile_grid(
    study_polygon: Polygon,
    *,
    tile_size_m: float = TILE_SIZE_METERS,
    metric_crs: str = METRIC_CRS,
) -> list[dict[str, Any]]:
    if not math.isfinite(tile_size_m) or tile_size_m <= 0:
        raise ValueError("Tile size must be a finite positive number.")
    transformer_to_metric = Transformer.from_crs(
        CRS.from_user_input(STUDY_AREA_CRS),
        CRS.from_user_input(metric_crs),
        always_xy=True,
    ).transform
    transformer_to_wgs84 = Transformer.from_crs(
        CRS.from_user_input(metric_crs),
        CRS.from_user_input(STUDY_AREA_CRS),
        always_xy=True,
    ).transform
    projected = transform(transformer_to_metric, study_polygon)
    min_x, min_y, max_x, max_y = projected.bounds
    tiles: list[dict[str, Any]] = []
    row_index = 0
    y = min_y
    while y < max_y:
        column_index = 0
        x = min_x
        while x < max_x:
            candidate = box(x, y, min(x + tile_size_m, max_x), min(y + tile_size_m, max_y))
            clipped = candidate.intersection(projected)
            if not clipped.is_empty and clipped.area > 0:
                wgs84 = transform(transformer_to_wgs84, clipped)
                west, south, east, north = wgs84.bounds
                tile_id = f"r{row_index:03d}_c{column_index:03d}"
                tiles.append({
                    "tile_id": tile_id,
                    "bounds_wsen": [west, south, east, north],
                    "boundary": mapping(wgs84),
                    "area_sq_km": round(float(clipped.area) / 1_000_000, 4),
                })
            x += tile_size_m
            column_index += 1
        y += tile_size_m
        row_index += 1
    if not tiles:
        raise ValueError("Study polygon generated no collection tiles.")
    return tiles


def _query_hash(category: str, tags: dict[str, Any], tile: dict[str, Any], *, osmnx_version: str, endpoint: str | None) -> str:
    payload = {
        "pipeline_version": PIPELINE_VERSION,
        "category": category,
        "tags_union": tags,
        "tile_id": tile["tile_id"],
        "boundary": tile["boundary"],
        "crs": STUDY_AREA_CRS,
        "query_method": "osmnx.features.features_from_polygon",
        "osmnx_version": osmnx_version,
        "overpass_endpoint": endpoint,
    }
    return sha256_bytes(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _empty_response_error(exc: Exception) -> bool:
    """OSMnx raises InsufficientResponseError when a successful query has zero rows."""
    name = type(exc).__name__.lower()
    message = str(exc).lower()
    return "insufficientresponse" in name and (
        "no matching features" in message or "no data elements" in message
    )


def _load_checkpoint(
    feature_path: Path,
    checkpoint_path: Path,
    expected_query_hash: str,
) -> tuple[bool, dict[str, Any] | None]:
    if not feature_path.is_file() or not checkpoint_path.is_file():
        return False, None
    try:
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        if checkpoint.get("query_hash") != expected_query_hash:
            return False, None
        payload = json.loads(feature_path.read_text(encoding="utf-8"))
        if payload.get("type") != "FeatureCollection" or not isinstance(payload.get("features"), list):
            return False, None
        actual_hash = sha256_file(feature_path)
        if checkpoint.get("feature_file_sha256") != actual_hash:
            return False, None
        return True, checkpoint
    except (OSError, json.JSONDecodeError, TypeError):
        return False, None


def _configure_osmnx(
    *,
    overpass_endpoint: str | None,
    timeout_seconds: int,
) -> None:
    ox.settings.use_cache = True
    ox.settings.log_console = False
    ox.settings.requests_timeout = timeout_seconds
    ox.settings.overpass_rate_limit = True
    if overpass_endpoint:
        # OSMnx 2.x renamed this setting from overpass_endpoint to
        # overpass_url. backend/requirements.txt supports OSMnx >=2.0.
        if hasattr(ox.settings, "overpass_url"):
            ox.settings.overpass_url = overpass_endpoint
        elif hasattr(ox.settings, "overpass_endpoint"):
            ox.settings.overpass_endpoint = overpass_endpoint
        else:
            raise RuntimeError("Installed OSMnx exposes no supported Overpass URL setting.")


def collect(
    *,
    output_directory: Path,
    run_id: str,
    study_polygon: Polygon = STUDY_AREA_POLYGON,
    selected_categories: list[str] | None = None,
    tile_size_m: float = TILE_SIZE_METERS,
    attempts: int = DEFAULT_ATTEMPTS,
    retry_delay_seconds: float = DEFAULT_RETRY_DELAY_SECONDS,
    overpass_endpoint: str | None = None,
    timeout_seconds: int = OVERPASS_TIMEOUT_SECONDS,
    resume: bool = True,
) -> dict[str, Any]:
    """Collect all requested categories per tile and save an auditable manifest."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", run_id):
        raise ValueError("run_id must be 1-80 safe filename characters.")
    if attempts < 1:
        raise ValueError("Attempts must be at least one.")
    if retry_delay_seconds < 0 or not math.isfinite(retry_delay_seconds):
        raise ValueError("Retry delay must be finite and non-negative.")
    if timeout_seconds < 1:
        raise ValueError("Timeout must be a positive number.")
    if not study_polygon.is_valid or study_polygon.is_empty:
        raise ValueError("Study area must be a valid non-empty polygon.")

    categories = list(dict.fromkeys(selected_categories or QUERY_DEFINITIONS.keys()))
    unknown = sorted(set(categories) - set(QUERY_DEFINITIONS))
    if unknown:
        raise ValueError("Unknown OSM categories: " + ", ".join(unknown))

    if overpass_endpoint:
        parsed_endpoint = urlparse(overpass_endpoint)
        if parsed_endpoint.scheme not in {"http", "https"} or not parsed_endpoint.netloc:
            raise ValueError("Overpass endpoint must be an HTTP(S) base API URL.")
        if parsed_endpoint.path.rstrip("/").endswith("/interpreter"):
            raise ValueError(
                "Pass the Overpass base API URL (for example https://overpass-api.de/api), "
                "not the /interpreter endpoint; OSMnx appends /interpreter."
            )

    root = output_directory.expanduser().resolve() / run_id
    root.mkdir(parents=True, exist_ok=True)
    manifest_path = root / "collection_metadata.json"
    previous: dict[str, Any] = {}
    if resume and manifest_path.is_file():
        try:
            previous = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            previous = {}

    tiles = _tile_grid(study_polygon, tile_size_m=tile_size_m)
    osmnx_version = str(getattr(ox, "__version__", "unknown"))
    requested_endpoint = (
        overpass_endpoint
        or getattr(ox.settings, "overpass_url", None)
        or getattr(ox.settings, "overpass_endpoint", None)
    )
    # A targeted retry on an existing run must preserve the rest of that run's
    # category scope. Existing category checkpoints will be reused, while the
    # selected category is retried if it is still unresolved.
    same_previous_study = (
        previous.get("study_area_bounds_wsen") == list(study_polygon.bounds)
        and previous.get("tile_size_m") == tile_size_m
        and previous.get("pipeline_version") == PIPELINE_VERSION
    )
    if resume and same_previous_study:
        previous_categories = list((previous.get("query_definitions") or {}).keys())
        categories = list(dict.fromkeys([*previous_categories, *categories]))
    started_at = previous.get("collection_started_at_utc") or utc_now()
    successful_queries: list[dict[str, Any]] = []
    failed_queries = list(previous.get("failed_queries", []))
    unresolved: list[dict[str, Any]] = []
    expected_pairs = len(tiles) * len(categories)
    completed_pairs = 0
    all_feature_counts: dict[str, int] = {name: 0 for name in categories}
    raw_feature_root = root / "raw"
    # Keep OSMnx HTTP cache inside this run's ignored raw-data directory so
    # repeated runs are reproducible and do not pollute the repository root.
    ox.settings.cache_folder = str(root / "http-cache")
    _configure_osmnx(
        overpass_endpoint=overpass_endpoint,
        timeout_seconds=timeout_seconds,
    )

    manifest: dict[str, Any] = {
        "run_id": run_id,
        "pipeline_version": PIPELINE_VERSION,
        "source": "OpenStreetMap via OSMnx features_from_polygon / Overpass",
        "attribution": "© OpenStreetMap contributors",
        "license": "Open Database License (ODbL-1.0)",
        "collection_started_at_utc": started_at,
        "collection_timestamp_utc": started_at,
        "coordinate_reference_system": STUDY_AREA_CRS,
        "study_area_polygon": mapping(study_polygon),
        "study_area_bounds_wsen": list(study_polygon.bounds),
        "tile_size_m": tile_size_m,
        "tile_count": len(tiles),
        "tiles": tiles,
        "query_definitions": {
            category: {"tags_union": QUERY_DEFINITIONS[category]}
            for category in categories
        },
        "successful_queries": [],
        "failed_queries": failed_queries,
        "failed_or_incomplete_queries": [],
        "query_settings": {
            "attempts": attempts,
            "retry_delay_s": retry_delay_seconds,
            "timeout_seconds": timeout_seconds,
            "overpass_endpoint": requested_endpoint,
            "osmnx_version": osmnx_version,
            "overpass_rate_limit_respected": True,
        },
        "filtering_rules": {
            "roads": "All highway-tagged OSM features are collected; preprocessing keeps only highway ways and applies the shared conservative pedestrian_edge_decision policy.",
            "crossings": "Union of highway=crossing, footway=crossing and any crossing=* feature.",
            "lit_features": "Any feature with a lit tag, with original geometry and tags preserved.",
            "street_lamps": "Union of man_made=street_lamp and highway=street_lamp.",
            "buildings": "Any feature with a building tag.",
            "establishments": "Union of amenity, healthcare, shop, tourism, leisure, office and public_transport tagged features.",
            "missing_tags": "Preserved as null; no tag values are inferred.",
            "deduplication": "Performed by OSM element type and OSM identifier during preprocessing.",
        },
        "resume_policy": "Completed tile/category checkpoints are reused only when the query hash and feature-file checksum match.",
    }

    for tile in tiles:
        boundary = Polygon(tile["boundary"]["coordinates"][0])
        for category in categories:
            tags = QUERY_DEFINITIONS[category]
            query_hash = _query_hash(category, tags, tile, osmnx_version=osmnx_version, endpoint=requested_endpoint)
            feature_path = raw_feature_root / category / f"{tile['tile_id']}.geojson"
            checkpoint_path = raw_feature_root / category / f"{tile['tile_id']}.checkpoint.json"
            if resume:
                valid, checkpoint = _load_checkpoint(feature_path, checkpoint_path, query_hash)
                if valid and checkpoint is not None:
                    result = {
                        "tile_id": tile["tile_id"],
                        "category": category,
                        "status": "resumed_empty" if checkpoint.get("feature_count", 0) == 0 else "resumed",
                        "query_hash": query_hash,
                        "raw_feature_count": int(checkpoint.get("feature_count", 0)),
                        "record_count": int(checkpoint.get("feature_count", 0)),
                        "feature_file": feature_path.relative_to(root).as_posix(),
                        "feature_file_sha256": checkpoint["feature_file_sha256"],
                        "completed_at_utc": checkpoint.get("completed_at_utc"),
                    }
                    successful_queries.append(result)
                    all_feature_counts[category] += result["raw_feature_count"]
                    completed_pairs += 1
                    manifest["successful_queries"] = successful_queries
                    manifest["failed_or_incomplete_queries"] = unresolved
                    manifest["query_completion"] = {
                        "completed_tile_category_queries": completed_pairs,
                        "expected_tile_category_queries": expected_pairs,
                        "all_categories_complete": completed_pairs == expected_pairs,
                        "all_tiles_covered": completed_pairs == expected_pairs,
                    }
                    atomic_write_json(manifest_path, manifest)
                    continue

            started_query_at = utc_now()
            last_error: Exception | None = None
            query_status = "failed"
            payload: dict[str, Any] | None = None
            attempt_records: list[dict[str, Any]] = []
            for attempt in range(1, attempts + 1):
                try:
                    gdf = ox.features.features_from_polygon(boundary, tags=tags)
                    payload = _polygon_geojson(gdf)
                    query_status = "empty" if not payload["features"] else "downloaded"
                    attempt_records.append({"attempt": attempt, "status": query_status})
                    last_error = None
                    break
                except Exception as exc:  # Overpass/provider failures are recorded per tile/category.
                    if _empty_response_error(exc):
                        payload = {"type": "FeatureCollection", "features": []}
                        query_status = "empty"
                        attempt_records.append({"attempt": attempt, "status": "empty_no_matching_features"})
                        last_error = None
                        break
                    last_error = exc
                    attempt_records.append({
                        "attempt": attempt,
                        "status": "failed",
                        "error_type": type(exc).__name__,
                        "error": str(exc)[:1500],
                    })
                    if attempt < attempts:
                        time.sleep(retry_delay_seconds * (2 ** (attempt - 1)))

            if payload is None:
                failure = {
                    "tile_id": tile["tile_id"],
                    "category": category,
                    "started_at_utc": started_query_at,
                    "failed_at_utc": utc_now(),
                    "error_type": type(last_error).__name__ if last_error else "UnknownError",
                    "error": str(last_error)[:2000] if last_error else "Query returned no payload.",
                    "attempts": attempt_records,
                    "query_hash": query_hash,
                }
                failed_queries.append(failure)
                unresolved.append({
                    "tile_id": tile["tile_id"],
                    "category": category,
                    "error_type": failure["error_type"],
                    "error": failure["error"],
                })
            else:
                _write_geojson(feature_path, payload)
                count = len(payload["features"])
                file_hash = sha256_file(feature_path)
                completed_at = utc_now()
                checkpoint = {
                    "tile_id": tile["tile_id"],
                    "category": category,
                    "query_hash": query_hash,
                    "feature_count": count,
                    "feature_file_sha256": file_hash,
                    "status": query_status,
                    "started_at_utc": started_query_at,
                    "completed_at_utc": completed_at,
                    "attempts": attempt_records,
                }
                atomic_write_json(checkpoint_path, checkpoint)
                result = {
                    "tile_id": tile["tile_id"],
                    "category": category,
                    "status": query_status,
                    "query_hash": query_hash,
                    "raw_feature_count": count,
                    "record_count": count,
                    "feature_file": feature_path.relative_to(root).as_posix(),
                    "feature_file_sha256": file_hash,
                    "started_at_utc": started_query_at,
                    "completed_at_utc": completed_at,
                    "attempts": attempt_records,
                }
                successful_queries.append(result)
                all_feature_counts[category] += count
                completed_pairs += 1

            manifest["collection_timestamp_utc"] = utc_now()
            manifest["successful_queries"] = successful_queries
            manifest["failed_queries"] = failed_queries
            manifest["failed_or_incomplete_queries"] = unresolved
            manifest["feature_counts"] = all_feature_counts
            manifest["query_completion"] = {
                "completed_tile_category_queries": completed_pairs,
                "expected_tile_category_queries": expected_pairs,
                "all_categories_complete": completed_pairs == expected_pairs and not unresolved,
                "all_tiles_covered": completed_pairs == expected_pairs and not unresolved,
            }
            atomic_write_json(manifest_path, manifest)

    manifest["collection_finished_at_utc"] = utc_now()
    manifest["collection_timestamp_utc"] = manifest["collection_finished_at_utc"]
    manifest["failed_or_incomplete_queries"] = unresolved
    manifest["feature_counts"] = all_feature_counts
    manifest["query_completion"] = {
        "completed_tile_category_queries": completed_pairs,
        "expected_tile_category_queries": expected_pairs,
        "all_categories_complete": completed_pairs == expected_pairs and not unresolved,
        "all_tiles_covered": completed_pairs == expected_pairs and not unresolved,
    }
    atomic_write_json(manifest_path, manifest)
    LOGGER.info(
        "OSM collection finished: %d/%d tile/category queries complete; %d unresolved.",
        completed_pairs,
        expected_pairs,
        len(unresolved),
    )
    return manifest


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data/raw/osm"))
    parser.add_argument("--run-id", required=True, help="Stable run identifier, e.g. bengaluru-expanded-v2.")
    parser.add_argument("--category", action="append", dest="categories", choices=sorted(QUERY_DEFINITIONS))
    parser.add_argument("--tile-size-km", type=float, default=TILE_SIZE_METERS / 1000)
    parser.add_argument("--attempts", type=int, default=DEFAULT_ATTEMPTS)
    parser.add_argument("--retry-delay", type=float, default=DEFAULT_RETRY_DELAY_SECONDS)
    parser.add_argument("--timeout", type=int, default=OVERPASS_TIMEOUT_SECONDS)
    parser.add_argument("--overpass-endpoint", default=None)
    parser.add_argument("--no-resume", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    manifest = collect(
        output_directory=args.output,
        run_id=args.run_id,
        selected_categories=args.categories,
        tile_size_m=args.tile_size_km * 1000,
        attempts=args.attempts,
        retry_delay_seconds=args.retry_delay,
        overpass_endpoint=args.overpass_endpoint,
        timeout_seconds=args.timeout,
        resume=not args.no_resume,
    )
    completion = manifest.get("query_completion", {})
    print(json.dumps({
        "run_id": manifest["run_id"],
        "manifest": str((args.output / args.run_id / "collection_metadata.json").resolve()),
        "feature_counts": manifest.get("feature_counts", {}),
        "query_completion": completion,
        "failed_or_incomplete_queries": len(manifest.get("failed_or_incomplete_queries", [])),
    }, indent=2))
    return 0 if completion.get("all_categories_complete") else 2


if __name__ == "__main__":
    raise SystemExit(main())
