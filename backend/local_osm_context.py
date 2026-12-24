"""Coverage-aware, read-only access to the local OSM SQLite spatial index."""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
from typing import Any
from threading import Lock
from urllib.parse import quote

from pyproj import CRS, Transformer
from shapely import wkb
from shapely.geometry import LineString, Point, box, mapping, shape
from shapely.ops import transform, unary_union

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATABASE_PATH = PROJECT_ROOT / "data" / "offline" / "bengaluru_context_20261212.sqlite"
CONTEXT_BUFFER_METERS = 400.0
REQUIRED_COVERAGE_CATEGORIES = ("roads", "crossings", "street_lamps", "lit_features")
_R_TREE_VALIDATION_CACHE: set[tuple[str, int, int]] = set()
_R_TREE_VALIDATION_LOCK = Lock()


class LocalOSMContextError(RuntimeError):
    """The local SQLite context index cannot be used safely."""


def configured_database_path() -> Path:
    configured = os.environ.get("SAFEWALK_CONTEXT_DB_PATH")
    return Path(configured).expanduser().resolve() if configured else DEFAULT_DATABASE_PATH


def _quoted(identifier: str) -> str:
    if not identifier.replace("_", "").isalnum():
        raise LocalOSMContextError(f"Unsafe SQLite schema identifier: {identifier!r}")
    return '"' + identifier.replace('"', '""') + '"'


def _table_columns(connection: sqlite3.Connection, table: str) -> set[str]:
    try:
        rows = connection.execute(f"PRAGMA table_info({_quoted(table)})").fetchall()
    except sqlite3.Error as exc:
        raise LocalOSMContextError(f"Unable to inspect SQLite table {table!r}.") from exc
    return {str(row["name"]) for row in rows}


def _pick(columns: set[str], aliases: tuple[str, ...], label: str) -> str:
    for candidate in aliases:
        if candidate in columns:
            return candidate
    raise LocalOSMContextError(
        f"SQLite schema is missing the {label} column; expected one of {aliases!r}."
    )


@lru_cache(maxsize=8)
def _sha256_file(path_text: str, modified_ns: int, size_bytes: int) -> str:
    del modified_ns, size_bytes
    digest = hashlib.sha256()
    with Path(path_text).open("rb") as file_handle:
        for chunk in iter(lambda: file_handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _find_timestamp(value: Any) -> str | None:
    timestamp_keys = {
        "snapshot_timestamp", "collected_at", "collection_date",
        "osm_snapshot_date", "timestamp", "generated_at", "created_at",
    }
    if isinstance(value, list):
        for item in value:
            result = _find_timestamp(item)
            if result:
                return result
    elif isinstance(value, dict):
        for key, item in value.items():
            if str(key).strip().lower() in timestamp_keys and isinstance(item, str) and item.strip():
                return item.strip()
        for item in value.values():
            result = _find_timestamp(item)
            if result:
                return result
    return None


def _table_count(connection: sqlite3.Connection, table: str) -> int:
    try:
        return int(connection.execute(f"SELECT COUNT(*) FROM {_quoted(table)}").fetchone()[0])
    except sqlite3.Error as exc:
        raise LocalOSMContextError(f"Unable to count local OSM table {table!r}.") from exc


def _open_readonly(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise LocalOSMContextError(
            f"Local OSM context database not found at {path}. "
            "Configure SAFEWALK_CONTEXT_DB_PATH or provide "
            "data/offline/bengaluru_context_20261212.sqlite."
        )
    uri = f"file:{quote(path.as_posix(), safe='/')}?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=2.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        return connection
    except sqlite3.Error as exc:
        raise LocalOSMContextError(f"Unable to open local OSM context database read-only: {exc}") from exc


def _validate_schema(connection: sqlite3.Connection, database_path: Path) -> dict[str, Any]:
    tables = {
        str(row["name"])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
        ).fetchall()
    }
    required_tables = {"feature_records", "feature_rtree", "metadata", "source_manifest"}
    missing = sorted(required_tables - tables)
    if missing:
        raise LocalOSMContextError(
            "Local OSM context database is missing required tables: " + ", ".join(missing)
        )

    records = _table_columns(connection, "feature_records")
    rtree = _table_columns(connection, "feature_rtree")
    metadata = _table_columns(connection, "metadata")
    manifest = _table_columns(connection, "source_manifest")

    schema = {
        "record_id": _pick(records, ("id", "feature_id", "record_id"), "feature record ID"),
        "category": _pick(records, ("category", "feature_category"), "feature category"),
        "element_type": _pick(records, ("element_type", "osm_element_type"), "OSM element type"),
        "osm_id": _pick(records, ("osm_id", "original_osm_id", "osm_id_original"), "original OSM ID"),
        "geometry_type": _pick(records, ("geometry_type", "geom_type"), "geometry type"),
        "geometry_wkb": _pick(records, ("geometry_wkb", "wkb", "geom_wkb"), "WKB geometry"),
        "tags_json": _pick(records, ("tags_json", "canonical_tags_json", "tags"), "canonical tag JSON"),
        "source_attributes": next(
            (name for name in ("source_attributes_json", "attributes_json", "source_json") if name in records),
            None,
        ),
        "rtree_id": _pick(rtree, ("id", "record_id", "feature_id"), "R-tree ID"),
        "rtree_min_x": _pick(rtree, ("min_x", "min_lon", "minx", "left"), "R-tree minimum X"),
        "rtree_max_x": _pick(rtree, ("max_x", "max_lon", "maxx", "right"), "R-tree maximum X"),
        "rtree_min_y": _pick(rtree, ("min_y", "min_lat", "miny", "bottom"), "R-tree minimum Y"),
        "rtree_max_y": _pick(rtree, ("max_y", "max_lat", "maxy", "top"), "R-tree maximum Y"),
        "metadata_columns": sorted(metadata),
        "manifest_columns": sorted(manifest),
    }

    # Check both directions with indexed joins. The R-tree is only a candidate
    # accelerator; missing or dangling index rows indicate a corrupt snapshot
    # and must not silently become partial local context.
    try:
        stat = database_path.stat()
    except OSError as exc:
        raise LocalOSMContextError(f"Unable to stat local OSM context database: {exc}") from exc
    cache_key = (str(database_path), stat.st_mtime_ns, stat.st_size)
    with _R_TREE_VALIDATION_LOCK:
        if cache_key not in _R_TREE_VALIDATION_CACHE:
            record_id = _quoted(schema["record_id"])
            rtree_id = _quoted(schema["rtree_id"])
            try:
                missing_index = connection.execute(
                    f"SELECT f.{record_id} FROM feature_records AS f "
                    f"LEFT JOIN feature_rtree AS r ON r.{rtree_id}=f.{record_id} "
                    f"WHERE r.{rtree_id} IS NULL LIMIT 1"
                ).fetchone()
                dangling_index = connection.execute(
                    f"SELECT r.{rtree_id} FROM feature_rtree AS r "
                    f"LEFT JOIN feature_records AS f ON f.{record_id}=r.{rtree_id} "
                    f"WHERE f.{record_id} IS NULL LIMIT 1"
                ).fetchone()
            except sqlite3.Error as exc:
                raise LocalOSMContextError(f"Unable to validate SQLite R-tree consistency: {exc}") from exc
            if missing_index is not None or dangling_index is not None:
                raise LocalOSMContextError(
                    "The local OSM feature table and spatial R-tree are inconsistent."
                )
            _R_TREE_VALIDATION_CACHE.add(cache_key)
    return schema


def _row_json_values(connection: sqlite3.Connection, table: str) -> list[Any]:
    values: list[Any] = []
    try:
        rows = connection.execute(f"SELECT * FROM {_quoted(table)}").fetchall()
    except sqlite3.Error as exc:
        raise LocalOSMContextError(f"Unable to read local OSM {table} records.") from exc
    for row in rows:
        for value in dict(row).values():
            if not isinstance(value, str):
                continue
            try:
                values.append(json.loads(value))
            except (json.JSONDecodeError, TypeError):
                continue
    return values



def _metadata_documents(connection: sqlite3.Connection) -> dict[str, Any]:
    """Read keyed metadata JSON documents across supported index schema versions."""
    columns = _table_columns(connection, "metadata")
    key_column = _pick(columns, ("key", "name"), "metadata key")
    value_column = _pick(columns, ("value_json", "value", "json_value"), "metadata value")
    documents: dict[str, Any] = {}
    try:
        rows = connection.execute(
            f"SELECT {_quoted(key_column)}, {_quoted(value_column)} FROM metadata"
        ).fetchall()
    except sqlite3.Error as exc:
        raise LocalOSMContextError("Unable to read keyed local OSM metadata.") from exc
    for row in rows:
        key = str(row[0])
        raw = row[1]
        try:
            documents[key] = json.loads(raw) if isinstance(raw, str) else raw
        except (json.JSONDecodeError, TypeError):
            continue
    return documents


def _manifest_tile_geometry(tile: dict[str, Any]):
    """Resolve a tile's actual polygon, with its recorded W/S/E/N bounds as fallback."""
    boundary = tile.get("boundary")
    if isinstance(boundary, dict):
        try:
            candidate = shape(boundary)
            if (
                not candidate.is_empty
                and candidate.is_valid
                and candidate.geom_type in {"Polygon", "MultiPolygon"}
            ):
                west, south, east, north = candidate.bounds
                if -180 <= west <= east <= 180 and -90 <= south <= north <= 90:
                    return candidate
        except Exception:
            pass
    bounds = _bbox_from_record(tile)
    if bounds is None:
        return None
    west, south, east, north = bounds
    if not (-180 <= west <= east <= 180 and -90 <= south <= north <= 90):
        return None
    candidate = box(west, south, east, north)
    return candidate if not candidate.is_empty and candidate.is_valid else None


def _collection_manifest_coverage(connection: sqlite3.Connection) -> dict[str, Any]:
    """Build trustworthy coverage from final per-tile query outcomes and tile polygons.

    A study-area bounding box or the presence of feature records is not enough.
    A category covers a tile only when its tile/category query has a recognised
    completed outcome. Empty query results are valid completed observations.
    Historical retry failures are ignored when the same pair later completed;
    entries still present in failed_or_incomplete_queries override that success.
    """
    documents = _metadata_documents(connection)
    manifest = documents.get("collection_metadata")
    if not isinstance(manifest, dict):
        return {}

    # Collection query completion alone is not enough: if preprocessing or
    # SQLite construction dropped malformed records from a core category,
    # the route context must not claim that the corridor is fully covered.
    data_quality = manifest.get("route_context_data_quality")
    if isinstance(data_quality, dict) and data_quality.get("complete") is False:
        return {}

    raw_tiles = manifest.get("tiles")
    definitions = manifest.get("query_definitions")
    successful_queries = manifest.get("successful_queries")
    unresolved_queries = manifest.get("failed_or_incomplete_queries", [])
    if (
        not isinstance(raw_tiles, list)
        or not isinstance(definitions, dict)
        or not isinstance(successful_queries, list)
        or not isinstance(unresolved_queries, list)
    ):
        return {}

    expected_categories = {
        _normal_category(category)
        for category in definitions
        if _normal_category(category) in REQUIRED_COVERAGE_CATEGORIES
    }
    if not set(REQUIRED_COVERAGE_CATEGORIES).issubset(expected_categories):
        return {}

    tile_geometries: dict[str, Any] = {}
    for tile in raw_tiles:
        if not isinstance(tile, dict) or tile.get("tile_id") is None:
            continue
        geometry = _manifest_tile_geometry(tile)
        if geometry is not None:
            tile_geometries[str(tile["tile_id"])] = geometry
    if not tile_geometries:
        return {}

    successful_statuses = {
        "downloaded", "resumed", "empty", "resumed_empty",
        "success", "ok", "complete", "completed", "valid_empty",
    }
    successful_pairs: set[tuple[str, str]] = set()
    for query in successful_queries:
        if not isinstance(query, dict):
            continue
        tile_id = query.get("tile_id")
        category = _normal_category(query.get("category"))
        status = str(query.get("status") or "").strip().lower()
        if (
            tile_id is not None
            and str(tile_id) in tile_geometries
            and category in REQUIRED_COVERAGE_CATEGORIES
            and status in successful_statuses
        ):
            successful_pairs.add((str(tile_id), category))

    unresolved_pairs: set[tuple[str, str]] = set()
    has_unscoped_unresolved_query = False
    for query in unresolved_queries:
        if not isinstance(query, dict):
            has_unscoped_unresolved_query = True
            continue
        tile_id = query.get("tile_id")
        category = _normal_category(query.get("category"))
        if tile_id is None or category not in REQUIRED_COVERAGE_CATEGORIES:
            has_unscoped_unresolved_query = True
        else:
            unresolved_pairs.add((str(tile_id), category))
    if has_unscoped_unresolved_query:
        return {}

    grouped: dict[str, list[Any]] = defaultdict(list)
    for tile_id, category in successful_pairs - unresolved_pairs:
        geometry = tile_geometries.get(tile_id)
        if geometry is not None:
            grouped[category].append(geometry)

    return {
        category: unary_union(polygons)
        for category, polygons in grouped.items()
        if polygons
    }


def _normal_category(value: Any) -> str | None:
    text = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    if "cross" in text:
        return "crossings"
    if "lamp" in text or "streetlight" in text or "street_light" in text:
        return "street_lamps"
    if "lit" in text or "lighting" in text:
        return "lit_features"
    if "road" in text or "highway" in text or "pedestrian" in text:
        return "roads"
    return None


def _bbox_from_record(record: dict[str, Any]) -> tuple[float, float, float, float] | None:
    for field in ("bbox", "bounds", "bounds_wsen", "bbox_wsen", "extent", "bounding_box"):
        value = record.get(field)
        if isinstance(value, dict):
            try:
                bounds = (
                    float(value.get("min_lon", value.get("min_x", value.get("west")))),
                    float(value.get("min_lat", value.get("min_y", value.get("south")))),
                    float(value.get("max_lon", value.get("max_x", value.get("east")))),
                    float(value.get("max_lat", value.get("max_y", value.get("north")))),
                )
            except (TypeError, ValueError):
                continue
            if all(math.isfinite(item) for item in bounds):
                return bounds
        if isinstance(value, (list, tuple)) and len(value) == 4:
            try:
                bounds = tuple(float(item) for item in value)
            except (TypeError, ValueError):
                continue
            if all(math.isfinite(item) for item in bounds):
                return bounds  # [west, south, east, north]
    keys = {
        "min_lon": ("min_lon", "min_x", "west"),
        "min_lat": ("min_lat", "min_y", "south"),
        "max_lon": ("max_lon", "max_x", "east"),
        "max_lat": ("max_lat", "max_y", "north"),
    }
    resolved: list[float] = []
    for aliases in keys.values():
        raw = next((record[key] for key in aliases if key in record), None)
        if raw is None:
            return None
        try:
            resolved.append(float(raw))
        except (TypeError, ValueError):
            return None
    bounds = tuple(resolved)
    return bounds if all(math.isfinite(item) for item in bounds) else None


def _collect_coverage_records(
    value: Any,
    inherited_category: str | None = None,
    inherited_status: str | None = None,
) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(value, list):
        for item in value:
            found.extend(_collect_coverage_records(item, inherited_category, inherited_status))
    elif isinstance(value, dict):
        category = _normal_category(
            value.get("category", value.get("feature_category", value.get("query_category")))
        ) or inherited_category
        bounds = _bbox_from_record(value)
        raw_status = value.get(
            "status",
            value.get("query_status", value.get("collection_status", value.get("result_status"))),
        )
        success_flag = value.get("success", value.get("query_succeeded"))
        status = str(raw_status or inherited_status or "").strip().lower()
        succeeded = status in {"ok", "success", "complete", "completed", "empty", "valid_empty", "downloaded", "resumed", "resumed_empty"} or success_flag is True
        if bounds and category and succeeded:
            west, south, east, north = bounds
            if -180 <= west <= east <= 180 and -90 <= south <= north <= 90:
                found.append({"category": category, "bounds": bounds})
        for key, child in value.items():
            inherited = _normal_category(key) or category
            found.extend(_collect_coverage_records(child, inherited, status or inherited_status))
    return found


def _coverage_unions(connection: sqlite3.Connection) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    for table in ("metadata", "source_manifest"):
        for value in _row_json_values(connection, table):
            records.extend(_collect_coverage_records(value))
    grouped: dict[str, list[Any]] = defaultdict(list)
    for record in records:
        grouped[record["category"]].append(box(*record["bounds"]))

    # The December collection stores per-tile success outcomes separately from
    # its tile polygon list. Join those records before declaring category
    # coverage; never infer completeness from source feature extents alone.
    manifest_coverage = _collection_manifest_coverage(connection)
    for category, geometry in manifest_coverage.items():
        grouped[category].append(geometry)

    return {
        category: unary_union(polygons)
        for category, polygons in grouped.items()
        if polygons
    }


def _route_buffer(geometry: dict[str, Any], buffer_m: float):
    if not isinstance(geometry, dict) or geometry.get("type") != "LineString":
        raise ValueError("Route geometry must be a GeoJSON LineString.")
    coordinates = geometry.get("coordinates")
    if not isinstance(coordinates, list) or len(coordinates) < 2:
        raise ValueError("Route geometry must contain at least two coordinates.")
    try:
        route = LineString([(float(point[0]), float(point[1])) for point in coordinates])
    except (TypeError, ValueError, IndexError) as exc:
        raise ValueError("Route geometry contains invalid coordinates.") from exc
    if route.is_empty or not route.is_valid or not math.isfinite(route.length) or route.length <= 0:
        raise ValueError("Route geometry is empty, invalid, or has no length.")

    lon, lat = route.centroid.x, route.centroid.y
    if not (-180 <= lon <= 180 and -90 <= lat <= 90):
        raise ValueError("Route geometry is outside geographic coordinate bounds.")
    zone = max(1, min(60, int((lon + 180) // 6) + 1))
    epsg = (32600 if lat >= 0 else 32700) + zone
    to_metric = Transformer.from_crs(CRS.from_epsg(4326), CRS.from_epsg(epsg), always_xy=True).transform
    to_wgs84 = Transformer.from_crs(CRS.from_epsg(epsg), CRS.from_epsg(4326), always_xy=True).transform
    route_metric = transform(to_metric, route)
    buffered_metric = route_metric.buffer(buffer_m)
    return route, transform(to_wgs84, buffered_metric), float(route_metric.length)


def _decode_geometry(raw: Any):
    if raw is None:
        raise LocalOSMContextError("Feature record has no WKB geometry.")
    try:
        if isinstance(raw, str):
            raw = bytes.fromhex(raw)
        return wkb.loads(bytes(raw))
    except (TypeError, ValueError) as exc:
        raise LocalOSMContextError("Feature record contains invalid WKB geometry.") from exc


def _json_object(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return {}
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except json.JSONDecodeError:
        return {}


def _overpass_element(
    *,
    category: str,
    element_type: str,
    osm_id: Any,
    geometry: Any,
    geometry_type: str,
    tags: dict[str, Any],
    source_attributes: dict[str, Any],
) -> dict[str, Any] | None:
    normalized_type = str(element_type).lower()
    if normalized_type not in {"node", "way", "relation"} or geometry.is_empty or not geometry.is_valid:
        return None
    if category == "roads":
        # Road scoring requires full OSM highway ways; do not turn arbitrary
        # point or relation records into routable road features.
        if normalized_type != "way" or not isinstance(tags.get("highway"), str):
            return None
    elif category in {"crossings", "street_lamps", "lit_features"}:
        # These categories were selected by their collection query. Preserve
        # their valid OSM geometry types (including crossing ways, lit nodes,
        # polygons and relation geometries) for downstream training semantics.
        if geometry.geom_type not in {
            "Point", "LineString", "Polygon", "MultiLineString", "MultiPolygon"
        }:
            return None
    else:
        return None

    result: dict[str, Any] = {
        "type": normalized_type,
        "id": str(osm_id),
        "tags": tags,
        "geometry_type": geometry_type,
        "geometry_geojson": mapping(geometry),
        "source_attributes": source_attributes,
        "source_category": category,
    }
    if normalized_type == "node":
        point = geometry if isinstance(geometry, Point) else geometry.representative_point()
        result["lat"], result["lon"] = float(point.y), float(point.x)
    else:
        if geometry.geom_type == "Polygon":
            coordinates = list(geometry.exterior.coords)
        elif geometry.geom_type == "MultiPolygon":
            largest = max(geometry.geoms, key=lambda polygon: polygon.area)
            coordinates = list(largest.exterior.coords)
        elif geometry.geom_type == "LineString":
            coordinates = list(geometry.coords)
        elif geometry.geom_type == "MultiLineString":
            coordinates = [coord for line in geometry.geoms for coord in line.coords]
        else:
            return None
        result["geometry"] = [{"lat": float(y), "lon": float(x)} for x, y in coordinates]
    return result


def query_local_osm_context(
    route_geometry: dict[str, Any],
    *,
    database_path: str | Path | None = None,
    buffer_m: float = CONTEXT_BUFFER_METERS,
) -> dict[str, Any]:
    """Return exact route-corridor context and a coverage verdict.

    Partial results are returned for diagnostics, but callers must use them
    for scoring only when complete_coverage is True.
    """
    if not isinstance(buffer_m, (int, float)) or not math.isfinite(float(buffer_m)) or buffer_m < 360 or buffer_m > 1000:
        raise ValueError("Local context buffer must be between 360 and 1000 metres.")
    path = Path(database_path).expanduser().resolve() if database_path else configured_database_path()
    route, corridor, route_length_m = _route_buffer(route_geometry, float(buffer_m))
    west, south, east, north = corridor.bounds

    with closing(_open_readonly(path)) as connection:
        schema = _validate_schema(connection, path)
        manifest_coverage = _collection_manifest_coverage(connection)
        coverage = _coverage_unions(connection)

        complete_by_category = {
            category: bool(category in coverage and coverage[category].covers(corridor))
            for category in REQUIRED_COVERAGE_CATEGORIES
        }
        complete = all(complete_by_category.values())
        coverage_status = "complete" if complete else (
            "incomplete" if coverage else "unknown"
        )

        sql = (
            f"SELECT f.* FROM feature_rtree AS r "
            f"JOIN feature_records AS f ON f.{_quoted(schema['record_id'])}=r.{_quoted(schema['rtree_id'])} "
            f"WHERE r.{_quoted(schema['rtree_min_x'])} <= ? "
            f"AND r.{_quoted(schema['rtree_max_x'])} >= ? "
            f"AND r.{_quoted(schema['rtree_min_y'])} <= ? "
            f"AND r.{_quoted(schema['rtree_max_y'])} >= ?"
        )
        try:
            rows = connection.execute(sql, (east, west, north, south)).fetchall()
        except sqlite3.Error as exc:
            raise LocalOSMContextError(f"Spatial index query failed: {exc}") from exc

        elements: list[dict[str, Any]] = []
        seen: set[tuple[str, str, str]] = set()
        exact_matches = 0
        for row in rows:
            record = dict(row)
            category = _normal_category(record.get(schema["category"]))
            if category is None:
                continue
            geometry = _decode_geometry(record.get(schema["geometry_wkb"]))
            if geometry.is_empty or not geometry.intersects(corridor):
                continue
            exact_matches += 1
            element_type = str(record.get(schema["element_type"]) or "").lower()
            osm_id = record.get(schema["osm_id"])
            dedupe_key = (category, element_type, str(osm_id))
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            tags = _json_object(record.get(schema["tags_json"]))
            source_attributes = (
                _json_object(record.get(schema["source_attributes"]))
                if schema["source_attributes"] else {}
            )
            element = _overpass_element(
                category=category,
                element_type=element_type,
                osm_id=osm_id,
                geometry=geometry,
                geometry_type=str(record.get(schema["geometry_type"]) or geometry.geom_type),
                tags=tags,
                source_attributes=source_attributes,
            )
            if element is not None:
                elements.append(element)

        try:
            stat = path.stat()
            database_hash = _sha256_file(str(path), stat.st_mtime_ns, stat.st_size)
            metadata_count = _table_count(connection, "metadata")
            manifest_count = _table_count(connection, "source_manifest")
            timestamp = _find_timestamp(
                _row_json_values(connection, "metadata")
                + _row_json_values(connection, "source_manifest")
            )
        except OSError as exc:
            raise LocalOSMContextError(f"Unable to read local OSM asset provenance: {exc}") from exc

        metadata_documents = _metadata_documents(connection)
        collection_metadata = metadata_documents.get("collection_metadata")
        collection_completion = (
            collection_metadata.get("query_completion", {})
            if isinstance(collection_metadata, dict)
            else {}
        )
        provenance = {
            "provider": "local_sqlite",
            "database_path": str(path),
            "collection_run_id": (
                collection_metadata.get("run_id")
                if isinstance(collection_metadata, dict)
                else None
            ),
            "collection_completed_tile_category_queries": (
                collection_completion.get("completed_tile_category_queries")
                if isinstance(collection_completion, dict)
                else None
            ),
            "collection_expected_tile_category_queries": (
                collection_completion.get("expected_tile_category_queries")
                if isinstance(collection_completion, dict)
                else None
            ),
            "collection_all_categories_complete": (
                collection_completion.get("all_categories_complete")
                if isinstance(collection_completion, dict)
                else None
            ),
            "collection_all_tiles_covered": (
                collection_completion.get("all_tiles_covered")
                if isinstance(collection_completion, dict)
                else None
            ),
            "sha256": database_hash,
            "file_size_bytes": stat.st_size,
            "file_modified_at_utc": datetime.fromtimestamp(
                stat.st_mtime,
                tz=timezone.utc,
            ).isoformat(),
            "snapshot_timestamp": timestamp,
            "snapshot_timestamp_status": "available" if timestamp else "unknown_from_available_metadata",
            "metadata_record_count": metadata_count,
            "source_manifest_record_count": manifest_count,
            "source_manifest_present": manifest_count > 0,
        }
        return {
            "status": "complete" if complete else "incomplete",
            "coverage_status": coverage_status,
            "complete_coverage": complete,
            "coverage_by_category": complete_by_category,
            "coverage_evidence_by_category": {
                category: (
                    "collection_manifest_tile_queries"
                    if category in manifest_coverage
                    else "legacy_metadata_coverage_boxes"
                    if category in coverage
                    else "unknown"
                )
                for category in REQUIRED_COVERAGE_CATEGORIES
            },
            "required_coverage_categories": list(REQUIRED_COVERAGE_CATEGORIES),
            "buffer_m": float(buffer_m),
            "route_length_m": round(route_length_m, 2),
            "candidate_record_count": len(rows),
            "exact_geometry_match_count": exact_matches,
            "returned_element_count": len(elements),
            "elements": elements,
            "overpass_data": {"element_count": len(elements), "elements": elements},
            "provenance": provenance,
            "geometry_handling": {
                "full_geometry_retained": True,
                "geometry_type_preserved": True,
                "polygon_tags_synthesised": False,
                "deduplication_key": ["category", "element_type", "osm_id"],
            },
        }
