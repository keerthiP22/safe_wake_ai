"""Reproducible, resumable OpenStreetMap collection and preprocessing for SafeWalk.

The collector uses small polygon tiles to avoid issuing one oversized Overpass
query for the full Bengaluru study area. Every tile/category query receives a
stable hash and an atomic GeoJSON checkpoint. A genuine empty result is a
completed query; network/provider errors remain failures and block publication
of partial processed CSVs.

Example:
    python -m backend.osm_data_pipeline \
      --run-id bengaluru-expanded-v2 \
      --rows 4 --cols 3

The same --run-id resumes matching checkpoints. Raw OSM snapshots and
collection manifests are written under data/raw/osm; processed CSVs retain the
legacy filenames consumed by Objective 2 and add a places/buildings dataset.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from typing import Any, Iterable, Mapping

import geopandas as gpd
import pandas as pd
from shapely.geometry import Polygon, mapping, shape
from shapely.validation import explain_validity

from backend.pedestrian_access import pedestrian_edge_decision

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = ROOT / "data"
DEFAULT_BOUNDS = (77.38, 12.78, 77.90, 13.38)  # west, south, east, north
PIPELINE_SCHEMA_VERSION = 1
DEFAULT_ATTEMPTS = 3
DEFAULT_RETRY_DELAY_SECONDS = 2.0

# OSMnx treats dictionary entries as a union: a feature is returned when any
# listed key/value condition matches. Keep the query definitions in the
# manifest so changes to selection criteria invalidate old checkpoints.
CATEGORY_TAGS: dict[str, dict[str, Any]] = {
    "pedestrian_roads": {
        "highway": True,
    },
    "crossings": {
        "highway": "crossing",
        "crossing": True,
        "footway": "crossing",
    },
    "lit_features": {
        "lit": True,
    },
    "street_lamps": {
        "man_made": "street_lamp",
        "highway": "street_lamp",
    },
    "places_buildings": {
        "amenity": True,
        "shop": True,
        "tourism": True,
        "leisure": True,
        "healthcare": True,
        "office": True,
        "public_transport": True,
        "building": [
            "commercial", "retail", "office", "school", "university",
            "college", "hospital", "clinic", "public", "hotel", "civic",
            "government", "train_station", "transportation",
        ],
    },
}

DEFAULT_CATEGORIES = tuple(CATEGORY_TAGS)
LEGACY_OUTPUTS = {
    "pedestrian_roads": "cleaned_bengaluru_pedestrian_roads.csv",
    "crossings": "cleaned_bengaluru_crossings.csv",
    "lit_features": "cleaned_bengaluru_lit_features.csv",
    "street_lamps": "cleaned_bengaluru_street_lamps.csv",
    "places_buildings": "cleaned_bengaluru_places_buildings.csv",
}


class CollectionError(RuntimeError):
    """The collection is incomplete and processed output must not be published."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _jsonable(value: Any) -> Any:
    """Convert common numpy/pandas/Shapely scalar values into JSON-safe values."""
    if value is None:
        return None
    if hasattr(value, "item") and callable(value.item):
        try:
            value = value.item()
        except (ValueError, TypeError):
            pass
    if isinstance(value, (str, int, float, bool)):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return value
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    return str(value)


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        result = pd.isna(value)
        return bool(result) if not hasattr(result, "__len__") else False
    except (TypeError, ValueError):
        return False


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8") as target:
            json.dump(_jsonable(payload), target, ensure_ascii=False, indent=2, sort_keys=True)
            target.write("\n")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _atomic_csv(path: Path, records: list[dict[str, Any]], columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        pd.DataFrame.from_records(records, columns=columns).to_csv(
            temporary, index=False, encoding="utf-8"
        )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def build_tiles(
    bounds: tuple[float, float, float, float] | list[float] = DEFAULT_BOUNDS,
    *,
    rows: int = 4,
    cols: int = 3,
) -> list[dict[str, Any]]:
    """Create a deterministic rectangular tile grid from west/south/east/north."""
    if len(bounds) != 4:
        raise ValueError("Bounds must be west,south,east,north.")
    west, south, east, north = (float(value) for value in bounds)
    if not all(math.isfinite(value) for value in (west, south, east, north)):
        raise ValueError("Bounds must contain finite coordinates.")
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError("Bounds must be ordered valid WGS84 coordinates.")
    if rows < 1 or cols < 1:
        raise ValueError("Tile rows and columns must be positive integers.")

    tiles: list[dict[str, Any]] = []
    lat_step = (north - south) / rows
    lon_step = (east - west) / cols
    for row in range(rows):
        tile_south = south + row * lat_step
        tile_north = north if row == rows - 1 else south + (row + 1) * lat_step
        for col in range(cols):
            tile_west = west + col * lon_step
            tile_east = east if col == cols - 1 else west + (col + 1) * lon_step
            tile_id = f"r{row:03d}_c{col:03d}"
            polygon = Polygon([
                (tile_west, tile_south),
                (tile_east, tile_south),
                (tile_east, tile_north),
                (tile_west, tile_north),
                (tile_west, tile_south),
            ])
            tiles.append({
                "tile_id": tile_id,
                "bounds_wsen": [tile_west, tile_south, tile_east, tile_north],
                "polygon": polygon,
            })
    return tiles


def query_hash(category: str, bounds: list[float]) -> str:
    """Hash schema, tags, category, and tile extent for safe checkpoint reuse."""
    if category not in CATEGORY_TAGS:
        raise ValueError(f"Unknown OSM category: {category}")
    payload = {
        "schema_version": PIPELINE_SCHEMA_VERSION,
        "category": category,
        "tags_union": CATEGORY_TAGS[category],
        "bounds_wsen": [round(float(value), 12) for value in bounds],
        "crs": "EPSG:4326",
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _row_identity(index: Any, row: pd.Series) -> tuple[str, str]:
    """Return OSM element type and ID from OSMnx's MultiIndex or explicit columns."""
    if isinstance(index, tuple) and len(index) >= 2:
        element, osm_id = index[0], index[1]
    else:
        element = row.get("element", row.get("element_type"))
        osm_id = row.get("osmid", row.get("osm_id"))
        if isinstance(osm_id, str) and "/" in osm_id:
            prefix, suffix = osm_id.split("/", 1)
            element = element or prefix
            osm_id = suffix
    if element is None or osm_id is None or _is_missing(element) or _is_missing(osm_id):
        raise ValueError("OSM feature is missing its element type or identifier.")
    if isinstance(osm_id, (list, tuple, set)):
        if len(osm_id) != 1:
            raise ValueError(f"OSM feature has a non-scalar identifier: {osm_id!r}")
        osm_id = next(iter(osm_id))
    return str(element), str(int(osm_id)) if str(osm_id).isdigit() else str(osm_id)


def _feature_collection_from_gdf(frame: gpd.GeoDataFrame) -> dict[str, Any]:
    features: list[dict[str, Any]] = []
    for index, row in frame.iterrows():
        element, osm_id = _row_identity(index, row)
        geometry = row.get("geometry")
        properties = {
            str(key): _jsonable(value)
            for key, value in row.items()
            if key != "geometry" and not _is_missing(value)
        }
        properties["element"] = element
        properties["osmid"] = osm_id
        features.append({
            "type": "Feature",
            "id": f"{element}/{osm_id}",
            "geometry": None if geometry is None or geometry.is_empty else mapping(geometry),
            "properties": properties,
        })
    return {"type": "FeatureCollection", "features": features}


def _frame_from_feature_collection(collection: Mapping[str, Any]) -> gpd.GeoDataFrame:
    features = collection.get("features", [])
    if not isinstance(features, list):
        raise ValueError("GeoJSON checkpoint must contain a features array.")
    if not features:
        return gpd.GeoDataFrame(
            {"element": pd.Series(dtype="object"), "osmid": pd.Series(dtype="object")},
            geometry=gpd.GeoSeries([], crs="EPSG:4326"),
            crs="EPSG:4326",
        )
    frame = gpd.GeoDataFrame.from_features(features, crs="EPSG:4326")
    if frame.crs is None:
        frame = frame.set_crs("EPSG:4326")
    return frame


def _save_tile_checkpoint(path: Path, frame: gpd.GeoDataFrame) -> None:
    _atomic_json(path, _feature_collection_from_gdf(frame))


def _load_tile_checkpoint(path: Path) -> gpd.GeoDataFrame:
    with path.open("r", encoding="utf-8") as source:
        return _frame_from_feature_collection(json.load(source))


def _is_empty_query_error(error: Exception) -> bool:
    """OSMnx reports a legitimate empty result with this explicit message."""
    return "no matching features" in str(error).lower()


def _configure_osmnx(ox: Any, checkpoint_dir: Path) -> None:
    ox.settings.use_cache = True
    ox.settings.cache_folder = str(checkpoint_dir / "http-cache")
    ox.settings.requests_timeout = 180
    ox.settings.overpass_rate_limit = True
    overpass_url = os.environ.get("SAFEWALK_OVERPASS_URL")
    if overpass_url:
        ox.settings.overpass_url = overpass_url.rstrip("/")


def _get_category_frame(
    ox: Any,
    polygon: Polygon,
    category: str,
) -> gpd.GeoDataFrame:
    frame = ox.features.features_from_polygon(polygon, CATEGORY_TAGS[category])
    if not isinstance(frame, gpd.GeoDataFrame):
        raise TypeError(
            f"OSMnx returned {type(frame).__name__} for {category}; expected GeoDataFrame."
        )
    if frame.crs is None:
        frame = frame.set_crs("EPSG:4326")
    elif frame.crs.to_epsg() != 4326:
        frame = frame.to_crs("EPSG:4326")
    return frame


def _category_tags(row: pd.Series) -> dict[str, Any]:
    excluded = {"geometry", "element", "element_type", "osmid", "osm_id"}
    return {
        str(key): _jsonable(value)
        for key, value in row.items()
        if key not in excluded and not _is_missing(value)
    }


def normalize_category(
    category: str,
    frames: Iterable[gpd.GeoDataFrame],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Normalize tile data while preserving complete geometries and original OSM tags."""
    if category not in CATEGORY_TAGS:
        raise ValueError(f"Unknown OSM category: {category}")

    records_by_id: dict[str, dict[str, Any]] = {}
    invalid_reasons: dict[str, int] = {}
    input_feature_count = 0
    duplicates_removed = 0
    geometry_type_counts: dict[str, int] = {}
    tag_presence: dict[str, int] = {}

    for frame in frames:
        if frame.crs is None or frame.crs.to_epsg() != 4326:
            raise ValueError(f"{category} frame must use EPSG:4326.")
        for index, row in frame.iterrows():
            input_feature_count += 1
            try:
                element, osm_id = _row_identity(index, row)
            except ValueError:
                invalid_reasons["missing_osm_identity"] = invalid_reasons.get("missing_osm_identity", 0) + 1
                continue
            full_id = f"{element}/{osm_id}"
            geometry = row.get("geometry")
            if geometry is None:
                invalid_reasons["missing_geometry"] = invalid_reasons.get("missing_geometry", 0) + 1
                continue
            if geometry.is_empty:
                invalid_reasons["empty_geometry"] = invalid_reasons.get("empty_geometry", 0) + 1
                continue
            if not geometry.is_valid:
                reason = explain_validity(geometry).split("[", 1)[0].strip()
                invalid_reasons[reason] = invalid_reasons.get(reason, 0) + 1
                continue
            tags = _category_tags(row)
            representative = geometry if geometry.geom_type == "Point" else geometry.representative_point()
            longitude, latitude = float(representative.x), float(representative.y)
            if not (-180 <= longitude <= 180 and -90 <= latitude <= 90):
                invalid_reasons["invalid_wgs84_coordinate"] = invalid_reasons.get("invalid_wgs84_coordinate", 0) + 1
                continue

            geometry_type = geometry.geom_type
            geometry_type_counts[geometry_type] = geometry_type_counts.get(geometry_type, 0) + 1
            for key in tags:
                tag_presence[key] = tag_presence.get(key, 0) + 1

            record: dict[str, Any] = {
                "osm_id": full_id,
                "element_type": element,
                "category": category,
                "name": tags.get("name"),
                "geometry_type": geometry_type,
                "geometry": json.dumps(mapping(geometry), ensure_ascii=False, separators=(",", ":")),
                "longitude": longitude,
                "latitude": latitude,
                "tags_json": json.dumps(tags, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            }

            if category == "pedestrian_roads":
                access_result = pedestrian_edge_decision(tags)
                record.update({
                    "road_type": tags.get("highway"),
                    "foot_access": tags.get("foot") or tags.get("access:foot") or tags.get("foot:access"),
                    "sidewalk": tags.get("sidewalk") or tags.get("sidewalk:both"),
                    "lit": tags.get("lit"),
                    "surface": tags.get("surface"),
                    "width": tags.get("width") or tags.get("est_width"),
                    "pedestrian_access_eligible": bool(access_result[0]),
                    "pedestrian_access_reason": access_result[1],
                })
            elif category == "crossings":
                record.update({
                    "crossing_type": tags.get("crossing"),
                    "signals": tags.get("crossing:signals") or tags.get("crossing:signal"),
                    "markings": tags.get("crossing:markings"),
                    "crossing_island": tags.get("crossing:island") or tags.get("island"),
                    "tactile_paving": tags.get("tactile_paving"),
                })
            elif category == "lit_features":
                record.update({
                    "lit": tags.get("lit"),
                    "highway": tags.get("highway"),
                })
            elif category == "places_buildings":
                place_keys = (
                    "amenity", "shop", "tourism", "leisure", "healthcare",
                    "office", "public_transport",
                )
                matching_key = next((key for key in place_keys if tags.get(key) not in (None, "")), None)
                if matching_key is None and tags.get("building") not in (None, ""):
                    matching_key = "building"
                record.update({
                    "place_key": matching_key,
                    "place_type": tags.get(matching_key) if matching_key else None,
                    "building": tags.get("building"),
                })

            if full_id in records_by_id:
                duplicates_removed += 1
                # Deterministic tag merge: the first nonmissing value from the
                # category's tile order wins; missing values are filled from later
                # copies of the same OSM element.
                previous = records_by_id[full_id]
                previous_tags = json.loads(previous["tags_json"])
                for key, value in tags.items():
                    if key not in previous_tags and value is not None:
                        previous_tags[key] = value
                previous["tags_json"] = json.dumps(
                    previous_tags, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                )
                for key, value in record.items():
                    if previous.get(key) in (None, "") and value not in (None, ""):
                        previous[key] = value
            else:
                records_by_id[full_id] = record

    records = list(records_by_id.values())
    report = {
        "category": category,
        "input_feature_count_including_tile_overlap": input_feature_count,
        "unique_feature_count": len(records),
        "duplicates_removed": duplicates_removed,
        "invalid_geometry_reasons": dict(sorted(invalid_reasons.items())),
        "invalid_geometry_rows": sum(invalid_reasons.values()),
        "geometry_type_counts": dict(sorted(geometry_type_counts.items())),
        "tag_presence_counts": dict(sorted(tag_presence.items())),
    }
    return records, report


def legacy_columns(category: str) -> list[str]:
    common = [
        "osm_id", "element_type", "name", "geometry_type", "geometry",
        "longitude", "latitude", "tags_json",
    ]
    if category == "pedestrian_roads":
        return [
            "osm_id", "road_type", "foot_access", "sidewalk", "lit", "surface", "width",
            "geometry_type", "geometry", "element_type", "name", "longitude", "latitude",
            "tags_json", "pedestrian_access_eligible", "pedestrian_access_reason",
        ]
    if category == "crossings":
        return [
            "osm_id", "crossing_type", "signals", "markings", "crossing_island",
            "tactile_paving", "longitude", "latitude", "element_type", "name",
            "geometry_type", "geometry", "tags_json",
        ]
    if category == "lit_features":
        return [
            "osm_id", "lit", "highway", "geometry_type", "geometry", "element_type",
            "name", "longitude", "latitude", "tags_json",
        ]
    if category == "street_lamps":
        return ["osm_id", "longitude", "latitude", "element_type", "name", "geometry_type", "geometry", "tags_json"]
    return [
        "osm_id", "element_type", "place_key", "place_type", "building", "name",
        "geometry_type", "geometry", "longitude", "latitude", "tags_json",
    ]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def collect_osm_data(
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    run_id: str,
    bounds: tuple[float, float, float, float] = DEFAULT_BOUNDS,
    rows: int = 4,
    cols: int = 3,
    categories: tuple[str, ...] = DEFAULT_CATEGORIES,
    attempts: int = DEFAULT_ATTEMPTS,
    retry_delay_seconds: float = DEFAULT_RETRY_DELAY_SECONDS,
    resume: bool = True,
    osmnx_module: Any | None = None,
) -> dict[str, Any]:
    """Collect all tile/category pairs, then publish complete normalized datasets."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", run_id):
        raise ValueError("run_id must be 1-80 safe filename characters.")
    if attempts < 1 or retry_delay_seconds < 0:
        raise ValueError("attempts must be positive and retry delay nonnegative.")
    if not categories or any(category not in CATEGORY_TAGS for category in categories):
        raise ValueError("categories must be a nonempty subset of CATEGORY_TAGS.")

    if osmnx_module is None:
        import osmnx as osmnx_module  # imported only when collection is executed
    ox = osmnx_module

    tiles = build_tiles(bounds, rows=rows, cols=cols)
    raw_root = data_dir / "raw" / "osm" / run_id
    tile_root = raw_root / "tiles"
    tile_root.mkdir(parents=True, exist_ok=True)
    manifest_path = raw_root / "collection_manifest.json"

    if resume and manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            manifest = {}
    else:
        manifest = {}

    started_at = manifest.get("collection_started_at_utc", utc_now())
    checkpoints: dict[str, dict[str, Any]] = manifest.get("query_checkpoints", {})
    _configure_osmnx(ox, raw_root)

    frames_by_category: dict[str, list[gpd.GeoDataFrame]] = {name: [] for name in categories}
    query_failures: list[dict[str, Any]] = []
    expected_queries = len(tiles) * len(categories)
    completed_queries = 0
    empty_queries = 0
    reused_queries = 0

    for tile in tiles:
        tile_id = tile["tile_id"]
        for category in categories:
            digest = query_hash(category, tile["bounds_wsen"])
            key = f"{tile_id}:{category}"
            checkpoint_path = tile_root / category / f"{tile_id}.geojson"
            checkpoint = checkpoints.get(key, {})
            if (
                resume
                and checkpoint.get("query_hash") == digest
                and checkpoint.get("status") in {"downloaded", "empty"}
                and checkpoint_path.is_file()
            ):
                frame = _load_tile_checkpoint(checkpoint_path)
                frames_by_category[category].append(frame)
                reused_queries += 1
                completed_queries += 1
                if checkpoint.get("status") == "empty":
                    empty_queries += 1
                checkpoints[key]["status"] = "resumed"
                continue

            query_started = utc_now()
            frame: gpd.GeoDataFrame | None = None
            error_text: str | None = None
            empty_result = False
            for attempt in range(1, attempts + 1):
                try:
                    frame = _get_category_frame(ox, tile["polygon"], category)
                    break
                except Exception as exc:
                    if _is_empty_query_error(exc):
                        frame = gpd.GeoDataFrame(
                            {"element": pd.Series(dtype="object"), "osmid": pd.Series(dtype="object")},
                            geometry=gpd.GeoSeries([], crs="EPSG:4326"),
                            crs="EPSG:4326",
                        )
                        empty_result = True
                        error_text = str(exc)
                        break
                    error_text = f"{type(exc).__name__}: {exc}"
                    if attempt < attempts:
                        time.sleep(retry_delay_seconds * (2 ** (attempt - 1)))

            if frame is None:
                failure = {
                    "tile_id": tile_id,
                    "category": category,
                    "query_hash": digest,
                    "started_at_utc": query_started,
                    "failed_at_utc": utc_now(),
                    "attempts": attempts,
                    "error": error_text or "Unknown OSM collection error",
                }
                query_failures.append(failure)
                checkpoints[key] = {**failure, "status": "failed"}
                manifest.update({
                    "collection_started_at_utc": started_at,
                    "last_updated_at_utc": utc_now(),
                    "query_checkpoints": checkpoints,
                    "failed_queries": query_failures,
                    "expected_tile_category_queries": expected_queries,
                })
                _atomic_json(manifest_path, manifest)
                continue

            _save_tile_checkpoint(checkpoint_path, frame)
            status = "empty" if empty_result or frame.empty else "downloaded"
            checkpoints[key] = {
                "tile_id": tile_id,
                "category": category,
                "query_hash": digest,
                "status": status,
                "record_count": int(len(frame)),
                "started_at_utc": query_started,
                "completed_at_utc": utc_now(),
                "checkpoint_path": checkpoint_path.relative_to(data_dir).as_posix(),
                "empty_result_reason": error_text if empty_result else None,
            }
            frames_by_category[category].append(frame)
            completed_queries += 1
            if status == "empty":
                empty_queries += 1

            manifest.update({
                "collection_started_at_utc": started_at,
                "last_updated_at_utc": utc_now(),
                "source": "OpenStreetMap via OSMnx features_from_polygon / Overpass",
                "osm_snapshot_timestamp": None,
                "osm_snapshot_note": (
                    "OSMnx feature queries do not expose an exact Overpass snapshot timestamp; "
                    "none is claimed by this collector."
                ),
                "study_area_bounds_wsen": list(bounds),
                "coordinate_reference_system": "EPSG:4326",
                "tile_rows": rows,
                "tile_cols": cols,
                "expected_tile_category_queries": expected_queries,
                "completed_tile_category_queries": completed_queries,
                "completed_empty_queries": empty_queries,
                "resumed_queries": reused_queries,
                "query_checkpoints": checkpoints,
                "failed_queries": query_failures,
            })
            _atomic_json(manifest_path, manifest)

    # A resumed checkpoint may have had an empty status changed to "resumed".
    # Count completed work from the authoritative checkpoint map, not loop counters.
    completed_statuses = {"downloaded", "empty", "resumed"}
    completed_keys = [
        key for key, value in checkpoints.items()
        if value.get("status") in completed_statuses
        and value.get("query_hash") == query_hash(
            value.get("category"), next(
                tile["bounds_wsen"] for tile in tiles if tile["tile_id"] == value.get("tile_id")
            )
        )
    ]
    all_queries_complete = len(completed_keys) == expected_queries
    if query_failures or not all_queries_complete:
        manifest.update({
            "collection_finished_at_utc": utc_now(),
            "query_completion": {
                "expected_tile_category_queries": expected_queries,
                "completed_tile_category_queries": len(completed_keys),
                "all_tiles_covered": all_queries_complete,
                "all_categories_complete": all_queries_complete,
            },
            "failed_queries": query_failures,
        })
        _atomic_json(manifest_path, manifest)
        raise CollectionError(
            f"OSM collection incomplete: {len(completed_keys)}/{expected_queries} "
            f"tile/category queries complete. Successful checkpoints are saved; rerun "
            f"with --run-id {run_id} to resume."
        )

    processed_reports: dict[str, Any] = {}
    output_paths: dict[str, str] = {}
    output_hashes: dict[str, str] = {}
    unique_counts: dict[str, int] = {}
    for category in categories:
        # Include all completed checkpoints for this category, including empty ones
        # loaded during this run and checkpoints that were not fetched this time.
        if len(frames_by_category[category]) != len(tiles):
            for tile in tiles:
                key = f"{tile['tile_id']}:{category}"
                if any(
                    frame is not None and not frame.empty
                    and frame.attrs.get("_safewalk_tile_key") == key
                    for frame in frames_by_category[category]
                ):
                    continue
                checkpoint_path = tile_root / category / f"{tile['tile_id']}.geojson"
                if checkpoint_path.is_file():
                    frame = _load_tile_checkpoint(checkpoint_path)
                    frame.attrs["_safewalk_tile_key"] = key
                    if not any(
                        existing.attrs.get("_safewalk_tile_key") == key
                        for existing in frames_by_category[category]
                    ):
                        frames_by_category[category].append(frame)
        records, report = normalize_category(category, frames_by_category[category])
        processed_reports[category] = report
        unique_counts[category] = len(records)
        output_path = data_dir / LEGACY_OUTPUTS[category]
        _atomic_csv(output_path, records, legacy_columns(category))
        output_paths[category] = str(output_path)
        output_hashes[category] = _sha256_file(output_path)

    finished_at = utc_now()
    manifest.update({
        "pipeline_schema_version": PIPELINE_SCHEMA_VERSION,
        "run_id": run_id,
        "collection_started_at_utc": started_at,
        "collection_finished_at_utc": finished_at,
        "source": "OpenStreetMap via OSMnx features_from_polygon / Overpass",
        "osm_snapshot_timestamp": None,
        "osm_snapshot_note": (
            "No exact Overpass snapshot timestamp is claimed; collection start/end times are recorded."
        ),
        "osmnx_version": getattr(ox, "__version__", "unknown"),
        "python_version": sys.version.split()[0],
        "pandas_version": pd.__version__,
        "geopandas_version": gpd.__version__,
        "shapely_version": __import__("shapely").__version__,
        "coordinate_reference_system": "EPSG:4326",
        "study_area_bounds_wsen": list(bounds),
        "tile_rows": rows,
        "tile_cols": cols,
        "query_definitions": {category: CATEGORY_TAGS[category] for category in categories},
        "expected_tile_category_queries": expected_queries,
        "completed_tile_category_queries": len(completed_keys),
        "completed_empty_queries": empty_queries,
        "resumed_queries": reused_queries,
        "query_completion": {
            "expected_tile_category_queries": expected_queries,
            "completed_tile_category_queries": len(completed_keys),
            "all_tiles_covered": all_queries_complete,
            "all_categories_complete": all_queries_complete,
        },
        "failed_queries": [],
        "feature_counts": unique_counts,
        "preprocessing_reports": processed_reports,
        "processed_outputs": output_paths,
        "processed_output_sha256": output_hashes,
    })
    _atomic_json(manifest_path, manifest)
    _atomic_json(data_dir / "processed" / "bengaluru_osm_collection_manifest.json", manifest)
    validation_report = validate_processed_datasets(data_dir)
    _atomic_json(data_dir / "processed" / "bengaluru_osm_validation_report.json", validation_report)
    return manifest


def validate_processed_datasets(data_dir: Path = DEFAULT_DATA_DIR) -> dict[str, Any]:
    """Validate existing normalized CSV outputs without making network requests."""
    report: dict[str, Any] = {
        "validated_at_utc": utc_now(),
        "data_dir": str(data_dir),
        "coordinate_reference_system": "EPSG:4326",
        "datasets": {},
        "all_required_files_present": True,
        "all_datasets_valid": True,
    }
    for category, filename in LEGACY_OUTPUTS.items():
        path = data_dir / filename
        if not path.is_file():
            report["datasets"][category] = {"status": "missing", "path": str(path)}
            report["all_required_files_present"] = False
            report["all_datasets_valid"] = False
            continue
        rows_read = 0
        invalid_rows = 0
        duplicate_ids = 0
        ids: set[str] = set()
        geometry_types: dict[str, int] = {}
        bounds = [math.inf, math.inf, -math.inf, -math.inf]
        required_columns = {
            "pedestrian_roads": {"osm_id", "road_type", "geometry", "geometry_type"},
            "crossings": {"osm_id", "longitude", "latitude"},
            "lit_features": {"osm_id", "lit", "geometry", "geometry_type"},
            "street_lamps": {"osm_id", "longitude", "latitude"},
            "places_buildings": {"osm_id", "place_key", "tags_json", "geometry"},
        }[category]
        try:
            with path.open("r", encoding="utf-8", newline="") as source:
                reader = csv.DictReader(source)
                missing_columns = sorted(required_columns - set(reader.fieldnames or []))
                for row in reader:
                    rows_read += 1
                    osm_id = row.get("osm_id", "")
                    if not osm_id:
                        invalid_rows += 1
                    elif osm_id in ids:
                        duplicate_ids += 1
                    else:
                        ids.add(osm_id)

                    if category in {"pedestrian_roads", "lit_features", "places_buildings"}:
                        try:
                            geometry = shape(json.loads(row["geometry"]))
                            if geometry.is_empty or not geometry.is_valid:
                                invalid_rows += 1
                                continue
                            point = geometry if geometry.geom_type == "Point" else geometry.representative_point()
                            longitude, latitude = float(point.x), float(point.y)
                            geometry_types[geometry.geom_type] = geometry_types.get(geometry.geom_type, 0) + 1
                        except Exception:
                            invalid_rows += 1
                            continue
                    else:
                        try:
                            longitude = float(row["longitude"])
                            latitude = float(row["latitude"])
                        except (KeyError, TypeError, ValueError):
                            invalid_rows += 1
                            continue
                    if not math.isfinite(longitude) or not math.isfinite(latitude):
                        invalid_rows += 1
                        continue
                    if not (-180 <= longitude <= 180 and -90 <= latitude <= 90):
                        invalid_rows += 1
                        continue
                    bounds[0] = min(bounds[0], longitude)
                    bounds[1] = min(bounds[1], latitude)
                    bounds[2] = max(bounds[2], longitude)
                    bounds[3] = max(bounds[3], latitude)
        except (OSError, csv.Error, UnicodeDecodeError) as exc:
            report["datasets"][category] = {
                "status": "read_error",
                "error": f"{type(exc).__name__}: {exc}",
            }
            report["all_datasets_valid"] = False
            continue

        valid = not missing_columns and invalid_rows == 0 and duplicate_ids == 0
        report["datasets"][category] = {
            "status": "valid" if valid else "invalid",
            "path": str(path),
            "row_count": rows_read,
            "unique_osm_ids": len(ids),
            "duplicate_osm_ids": duplicate_ids,
            "invalid_rows": invalid_rows,
            "missing_required_columns": missing_columns,
            "geometry_type_counts": geometry_types,
            "bounds_wsen": bounds if rows_read and bounds[0] != math.inf else None,
            "sha256": _sha256_file(path),
            "size_bytes": path.stat().st_size,
        }
        report["all_datasets_valid"] = report["all_datasets_valid"] and valid
    training_path = data_dir / "safewalk_training_dataset.csv"
    if training_path.is_file():
        header = pd.read_csv(training_path, nrows=0).columns.tolist()
        expected_features = [
            "road_type_score", "foot_access_score", "surface_score", "width_score",
            "sidewalk_known", "sidewalk_positive", "explicit_lit_score",
            "crossing_density", "lamp_density", "lit_feature_density",
            "pedestrian_infrastructure_score", "crossing_score", "lighting_score",
        ]
        missing = [name for name in expected_features if name not in header]
        report["training_dataset"] = {
            "path": str(training_path),
            "feature_contract_columns_present": not missing,
            "missing_feature_columns": missing,
            "sha256": _sha256_file(training_path),
        }
        report["all_datasets_valid"] = report["all_datasets_valid"] and not missing
    return report


def _parse_bounds(values: list[str]) -> tuple[float, float, float, float]:
    try:
        parsed = tuple(float(value) for value in values)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Bounds must be numeric W,S,E,N.") from exc
    if len(parsed) != 4:
        raise argparse.ArgumentTypeError("Bounds must contain W,S,E,N.")
    # Reuse the canonical validation and return an immutable tuple.
    build_tiles(parsed, rows=1, cols=1)
    return parsed  # type: ignore[return-value]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--run-id", default=None, help="Stable ID used to resume the same collection.")
    parser.add_argument("--bounds", nargs=4, default=list(DEFAULT_BOUNDS), metavar=("WEST", "SOUTH", "EAST", "NORTH"))
    parser.add_argument("--rows", type=int, default=4, help="Tile rows (default: 4).")
    parser.add_argument("--cols", type=int, default=3, help="Tile columns (default: 3).")
    parser.add_argument("--categories", nargs="+", choices=tuple(CATEGORY_TAGS), default=list(DEFAULT_CATEGORIES))
    parser.add_argument("--attempts", type=int, default=DEFAULT_ATTEMPTS)
    parser.add_argument("--retry-delay", type=float, default=DEFAULT_RETRY_DELAY_SECONDS)
    parser.add_argument("--no-resume", action="store_true", help="Ignore existing tile checkpoints.")
    parser.add_argument("--validate-existing", action="store_true", help="Audit processed CSVs only; do not contact Overpass.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.validate_existing:
        report = validate_processed_datasets(args.data_dir)
        output = args.data_dir / "processed" / "bengaluru_osm_validation_report.json"
        _atomic_json(output, report)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["all_required_files_present"] and report["all_datasets_valid"] else 2

    run_id = args.run_id or datetime.now(timezone.utc).strftime("bengaluru_%Y%m%d_%H%M%S")
    bounds = _parse_bounds(args.bounds)
    try:
        manifest = collect_osm_data(
            data_dir=args.data_dir,
            run_id=run_id,
            bounds=bounds,
            rows=args.rows,
            cols=args.cols,
            categories=tuple(args.categories),
            attempts=args.attempts,
            retry_delay_seconds=args.retry_delay,
            resume=not args.no_resume,
        )
    except CollectionError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps({
        "run_id": manifest["run_id"],
        "feature_counts": manifest["feature_counts"],
        "query_completion": manifest["query_completion"],
        "manifest": str(args.data_dir / "raw" / "osm" / run_id / "collection_manifest.json"),
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
