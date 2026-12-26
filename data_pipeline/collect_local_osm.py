"""Collect all Objective 1 OSM categories from a local PBF, without Overpass.

This is the preferred path when a provenance-tracked regional PBF extract is
already available. Osmium filters each category while preserving referenced
nodes/ways; OSMnx converts the filtered XML to GeoJSON within the project
study polygon. The output manifest is compatible with prepare_data.py and
build_spatial_index.py.

Example:
    python -m data_pipeline.collect_local_osm \
      --input ../safe_walk_ai_validation/data/offline_builder/bengaluru_walk_extract.osm.pbf \
      --run-id bengaluru-local-pbf-v1
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any

import geopandas as gpd
import osmnx as ox
from shapely.geometry import mapping

from data_pipeline import PIPELINE_VERSION
from data_pipeline.collect_osm import (
    QUERY_DEFINITIONS,
    STUDY_AREA_WEST_SOUTH_EAST_NORTH,
    STUDY_AREA_POLYGON,
    STUDY_AREA_CRS,
    _polygon_geojson,
    atomic_write_json,
    sha256_file,
)

LOGGER_NAME = "safewalk.data_pipeline.local_pbf"

# Osmium selectors are ORed. Unmatched referenced nodes/ways are retained by
# default, allowing OSMnx to reconstruct complete way/relation geometries.
OSMIUM_FILTERS: dict[str, tuple[str, ...]] = {
    "pedestrian_roads": ("w/highway",),
    "crossings": (
        "nwr/highway=crossing",
        "nwr/crossing",
        "nwr/footway=crossing",
    ),
    "lit_features": ("nwr/lit",),
    "street_lamps": (
        "nwr/man_made=street_lamp",
        "nwr/highway=street_lamp",
    ),
    "buildings": ("nwr/building",),
    "establishments": (
        "nwr/amenity",
        "nwr/healthcare",
        "nwr/shop",
        "nwr/tourism",
        "nwr/leisure",
        "nwr/office",
        "nwr/public_transport",
    ),
}
REQUIRED_CATEGORIES = tuple(QUERY_DEFINITIONS)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "No diagnostic output").strip()
        raise RuntimeError(
            f"Command failed ({result.returncode}): {' '.join(command)}\n{detail[-4000:]}"
        )
    return result


def _extract_fileinfo(osmium: str, source: Path) -> tuple[str, dict[str, Any]]:
    """Capture source header bounds and object timestamp range without guessing snapshot time."""
    result = _run([osmium, "fileinfo", "--extended", str(source)])
    output = result.stdout + "\n" + result.stderr
    version = _run([osmium, "--version"])
    version_text = (version.stdout or version.stderr).strip().splitlines()[0]

    header_match = re.search(
        r"Header:\s*Bounding boxes:\s*\(([-+\d.eE]+),\s*([-+\d.eE]+),\s*([-+\d.eE]+),\s*([-+\d.eE]+)\)",
        output,
        flags=re.IGNORECASE | re.DOTALL,
    )
    data_match = re.search(
        r"Data:\s*Bounding box:\s*\(([-+\d.eE]+),\s*([-+\d.eE]+),\s*([-+\d.eE]+),\s*([-+\d.eE]+)\)",
        output,
        flags=re.IGNORECASE | re.DOTALL,
    )
    timestamp_match = re.search(
        r"Timestamps:\s*First:\s*([^\s]+)\s*Last:\s*([^\s]+)",
        output,
        flags=re.IGNORECASE | re.DOTALL,
    )

    def bounds(match: re.Match[str] | None) -> list[float] | None:
        if match is None:
            return None
        values = [float(match.group(index)) for index in range(1, 5)]
        if not all(math.isfinite(value) for value in values):
            raise ValueError("PBF fileinfo returned non-finite geographic bounds.")
        return values

    header_bounds = bounds(header_match)
    if header_bounds is None:
        raise ValueError(
            "Could not read the declared geographic bounds from the PBF header. "
            "Use an extract with explicit study-area bounds."
        )
    west, south, east, north = STUDY_AREA_WEST_SOUTH_EAST_NORTH
    hw, hs, he, hn = header_bounds
    contains_study_area = (
        hw <= west + 1e-8
        and hs <= south + 1e-8
        and he >= east - 1e-8
        and hn >= north - 1e-8
    )
    if not contains_study_area:
        raise ValueError(
            "The PBF header bounds do not cover the complete SafeWalk study area. "
            f"Header bounds: {header_bounds}; required: "
            f"{list(STUDY_AREA_WEST_SOUTH_EAST_NORTH)}"
        )

    return version_text, {
        "header_bbox_wsen": header_bounds,
        "data_bbox_wsen": bounds(data_match),
        "header_bbox_contains_study_area": contains_study_area,
        "first_object_timestamp_utc": timestamp_match.group(1) if timestamp_match else None,
        "last_object_timestamp_utc": timestamp_match.group(2) if timestamp_match else None,
        "fileinfo_output": output.strip(),
    }


def _query_hash(category: str, source_sha256: str, osm_version: str) -> str:
    payload = {
        "pipeline_version": PIPELINE_VERSION,
        "source_mode": "local_pbf",
        "source_pbf_sha256": source_sha256,
        "category": category,
        "tags_union": QUERY_DEFINITIONS[category],
        "osmium_filters": OSMIUM_FILTERS[category],
        "study_area_bounds_wsen": list(STUDY_AREA_WEST_SOUTH_EAST_NORTH),
        "crs": STUDY_AREA_CRS,
        "osmnx_version": str(getattr(ox, "__version__", "unknown")),
        "osmium_version": osm_version,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256_bytes(encoded)


def _load_checkpoint(
    feature_path: Path,
    checkpoint_path: Path,
    expected_query_hash: str,
) -> dict[str, Any] | None:
    if not feature_path.is_file() or not checkpoint_path.is_file():
        return None
    try:
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        if checkpoint.get("query_hash") != expected_query_hash:
            return None
        feature_count = checkpoint.get("feature_count")
        if not isinstance(feature_count, int) or feature_count < 0:
            return None
        expected_hash = checkpoint.get("feature_file_sha256")
        if not isinstance(expected_hash, str) or len(expected_hash) != 64:
            return None

        # Hash the raw file in bounded-size chunks. Do not json.loads/read_text
        # a multi-gigabyte FeatureCollection just to resume it: that would
        # duplicate the full GeoJSON in RAM on the user's machine.
        if sha256_file(feature_path) != expected_hash:
            return None

        with feature_path.open("rb") as handle:
            prefix = handle.read(4096)
            handle.seek(max(0, feature_path.stat().st_size - 4096))
            suffix = handle.read(4096)
        if (
            b'"features"' not in prefix
            or not prefix.lstrip().startswith(b"{")
            or b'"type": "FeatureCollection"' not in suffix
            or not suffix.rstrip().endswith(b"}")
        ):
            return None
        return checkpoint
    except (OSError, json.JSONDecodeError, TypeError):
        return None


def _atomic_write_geojson(path: Path, payload: dict[str, Any]) -> None:
    atomic_write_json(path, payload)


def _extract_category(
    *,
    osmium: str,
    source_pbf: Path,
    category: str,
    temp_dir: Path,
    osmnx_module: Any,
) -> dict[str, Any]:
    filtered_pbf = temp_dir / f"{category}.osm.pbf"
    filtered_xml = temp_dir / f"{category}.osm"
    _run([
        osmium,
        "tags-filter",
        "-o",
        str(filtered_pbf),
        str(source_pbf),
        *OSMIUM_FILTERS[category],
    ])
    _run([
        osmium,
        "cat",
        "-f",
        "osm",
        "-o",
        str(filtered_xml),
        str(filtered_pbf),
    ])

    frame = osmnx_module.features.features_from_xml(
        filtered_xml,
        polygon=STUDY_AREA_POLYGON,
        tags=QUERY_DEFINITIONS[category],
    )
    if not isinstance(frame, gpd.GeoDataFrame):
        raise TypeError(
            f"OSMnx returned {type(frame).__name__} for {category}; expected GeoDataFrame."
        )
    if frame.crs is None:
        frame = frame.set_crs(STUDY_AREA_CRS)
    elif frame.crs.to_epsg() != 4326:
        frame = frame.to_crs(STUDY_AREA_CRS)
    return _polygon_geojson(frame)


def collect_local(
    *,
    input_pbf: Path,
    output_directory: Path = Path("data/raw/osm"),
    run_id: str,
    resume: bool = True,
    osmium_executable: str = "osmium",
    osmnx_module: Any | None = None,
) -> dict[str, Any]:
    """Create a complete six-category collection manifest from an existing PBF."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", run_id):
        raise ValueError("run_id must be 1-80 safe filename characters.")
    source = input_pbf.expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Local OSM PBF not found: {source}")
    if source.suffix.lower() != ".pbf":
        raise ValueError("Input must be an OSM PBF file.")
    osmium = shutil.which(osmium_executable)
    if osmium is None:
        raise RuntimeError(
            f"Could not find '{osmium_executable}' on PATH. Install osmium-tool first."
        )
    osmnx_runtime = osmnx_module if osmnx_module is not None else ox
    source_sha256 = sha256_file(source)
    osmium_version, source_metadata = _extract_fileinfo(osmium, source)

    output_root = output_directory.expanduser().resolve()
    run_root = output_root / run_id
    raw_root = run_root / "raw"
    run_root.mkdir(parents=True, exist_ok=True)
    manifest_path = run_root / "collection_metadata.json"

    previous: dict[str, Any] = {}
    if resume and manifest_path.is_file():
        try:
            previous = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            previous = {}
        previous_source_hash = previous.get("source_provenance", {}).get("source_pbf_sha256")
        if previous_source_hash and previous_source_hash != source_sha256:
            raise ValueError(
                "This run_id already belongs to a different PBF checksum. "
                "Choose a new --run-id rather than mixing source extracts."
            )

    bounds = list(STUDY_AREA_WEST_SOUTH_EAST_NORTH)
    tile = {
        "tile_id": "bengaluru_study_area",
        "bounds_wsen": bounds,
        "boundary": mapping(STUDY_AREA_POLYGON),
    }
    tile_id = tile["tile_id"]
    started_at = previous.get("collection_started_at_utc") or utc_now()
    successful_by_category = {
        item.get("category"): item
        for item in previous.get("successful_queries", [])
        if isinstance(item, dict)
    }
    successful_queries: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    feature_counts: dict[str, int] = {}
    osmnx_version = str(getattr(osmnx_runtime, "__version__", "unknown"))

    manifest: dict[str, Any] = {
        "run_id": run_id,
        "pipeline_version": PIPELINE_VERSION,
        "source": "Local OpenStreetMap PBF via Osmium and OSMnx features_from_xml",
        "attribution": "© OpenStreetMap contributors",
        "license": "Open Database License (ODbL-1.0)",
        "collection_started_at_utc": started_at,
        "collection_timestamp_utc": started_at,
        "coordinate_reference_system": STUDY_AREA_CRS,
        "study_area_polygon": mapping(STUDY_AREA_POLYGON),
        "study_area_bounds_wsen": bounds,
        "tile_size_m": None,
        "tile_count": 1,
        "tiles": [tile],
        "query_definitions": {
            category: {"tags_union": QUERY_DEFINITIONS[category]}
            for category in REQUIRED_CATEGORIES
        },
        "successful_queries": [],
        "failed_queries": [],
        "failed_or_incomplete_queries": [],
        "feature_counts": {},
        "source_provenance": {
            "source_mode": "local_pbf",
            "source_file_name": source.name,
            "source_file_path": str(source),
            "source_file_size_bytes": source.stat().st_size,
            "source_pbf_sha256": source_sha256,
            "source_pbf_sha256_status": "verified",
            "source_url": None,
            "source_url_status": "not_recorded",
            "osmium_version": osmium_version,
            "osmnx_version": osmnx_version,
            **source_metadata,
        },
        "osm_snapshot_timestamp": None,
        "osm_snapshot_note": (
            "No extract replication timestamp was exposed by the source PBF header. "
            "The first/last object timestamps are retained as object metadata bounds, "
            "not claimed to be the exact extract snapshot timestamp."
        ),
        "query_settings": {
            "source_mode": "local_pbf",
            "network_requests": 0,
            "osmium_executable": osmium,
            "osmium_version": osmium_version,
            "osmnx_version": osmnx_version,
        },
        "filtering_rules": {
            "roads": "OSM highway ways only; shared pedestrian access policy is applied during preprocessing.",
            "crossings": "highway=crossing OR crossing=* OR footway=crossing.",
            "lit_features": "Any feature carrying a lit tag.",
            "street_lamps": "man_made=street_lamp OR highway=street_lamp.",
            "buildings": "Any feature carrying a building tag.",
            "establishments": "Any feature carrying amenity, healthcare, shop, tourism, leisure, office or public_transport tags.",
            "missing_tags": "Preserved as null; no tag values are inferred.",
        },
        "resume_policy": "A local PBF source checksum, category query hash and GeoJSON checkpoint checksum must match before reuse.",
    }

    total_categories = len(REQUIRED_CATEGORIES)
    for category_index, category in enumerate(REQUIRED_CATEGORIES, start=1):
        category_started = time.perf_counter()
        query_hash = _query_hash(category, source_sha256, osmium_version)
        category_root = raw_root / category
        category_root.mkdir(parents=True, exist_ok=True)
        feature_path = category_root / f"{tile_id}.geojson"
        checkpoint_path = category_root / f"{tile_id}.checkpoint.json"

        previous_success = successful_by_category.get(category, {})
        checkpoint = _load_checkpoint(feature_path, checkpoint_path, query_hash) if resume else None
        if (
            checkpoint is not None
            and previous_success.get("query_hash") == query_hash
            and previous_success.get("feature_file_sha256") == checkpoint.get("feature_file_sha256")
        ):
            result = dict(previous_success)
            result["status"] = "resumed_empty" if checkpoint.get("feature_count", 0) == 0 else "resumed"
            print(
                f"[{category_index}/{total_categories}] {category}: "
                f"reused checkpoint ({result.get('raw_feature_count', 0):,} features)",
                flush=True,
            )
        else:
            print(
                f"[{category_index}/{total_categories}] {category}: filtering local PBF and reading XML...",
                flush=True,
            )
            try:
                with tempfile.TemporaryDirectory(prefix=f"safewalk-{category}-") as directory:
                    payload = _extract_category(
                        osmium=osmium,
                        source_pbf=source,
                        category=category,
                        temp_dir=Path(directory),
                        osmnx_module=osmnx_runtime,
                    )
                _atomic_write_geojson(feature_path, payload)
                feature_hash = sha256_file(feature_path)
                feature_count = len(payload.get("features", []))
                status = "empty" if feature_count == 0 else "downloaded"
                checkpoint_payload = {
                    "tile_id": tile_id,
                    "category": category,
                    "query_hash": query_hash,
                    "feature_count": feature_count,
                    "feature_file_sha256": feature_hash,
                    "status": status,
                    "completed_at_utc": utc_now(),
                    "source_pbf_sha256": source_sha256,
                }
                atomic_write_json(checkpoint_path, checkpoint_payload)
                result = {
                    "tile_id": tile_id,
                    "category": category,
                    "status": status,
                    "query_hash": query_hash,
                    "raw_feature_count": feature_count,
                    "record_count": feature_count,
                    "feature_file": feature_path.relative_to(run_root).as_posix(),
                    "feature_file_sha256": feature_hash,
                    "completed_at_utc": checkpoint_payload["completed_at_utc"],
                    "source_mode": "local_pbf",
                }
            except Exception as exc:
                failure = {
                    "tile_id": tile_id,
                    "category": category,
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:2000],
                    "failed_at_utc": utc_now(),
                    "source_pbf_sha256": source_sha256,
                }
                failures.append(failure)
                manifest["successful_queries"] = successful_queries
                manifest["failed_queries"] = failures
                manifest["failed_or_incomplete_queries"] = failures
                manifest["feature_counts"] = feature_counts
                manifest["query_completion"] = {
                    "completed_tile_category_queries": len(successful_queries),
                    "expected_tile_category_queries": len(REQUIRED_CATEGORIES),
                    "all_categories_complete": False,
                    "all_tiles_covered": False,
                }
                manifest["collection_timestamp_utc"] = utc_now()
                atomic_write_json(manifest_path, manifest)
                elapsed = time.perf_counter() - category_started
                print(
                    f"[{category_index}/{total_categories}] {category}: FAILED "
                    f"after {elapsed:.1f}s — {failure['error_type']}: {failure['error']}",
                    flush=True,
                )
                continue

        elapsed = time.perf_counter() - category_started
        print(
            f"[{category_index}/{total_categories}] {category}: "
            f"{result.get('raw_feature_count', 0):,} features "
            f"({result.get('status')}, {elapsed:.1f}s)",
            flush=True,
        )
        successful_queries.append(result)
        feature_counts[category] = int(result.get("raw_feature_count", 0))
        manifest["successful_queries"] = successful_queries
        manifest["failed_queries"] = failures
        manifest["feature_counts"] = feature_counts
        manifest["failed_or_incomplete_queries"] = failures
        manifest["query_completion"] = {
            "completed_tile_category_queries": len(successful_queries),
            "expected_tile_category_queries": len(REQUIRED_CATEGORIES),
            "all_categories_complete": (
                len(successful_queries) == len(REQUIRED_CATEGORIES) and not failures
            ),
            "all_tiles_covered": (
                len(successful_queries) == len(REQUIRED_CATEGORIES) and not failures
            ),
        }
        manifest["collection_timestamp_utc"] = utc_now()
        atomic_write_json(manifest_path, manifest)

    manifest["collection_finished_at_utc"] = utc_now()
    manifest["collection_timestamp_utc"] = manifest["collection_finished_at_utc"]
    manifest["failed_queries"] = failures
    manifest["failed_or_incomplete_queries"] = failures
    manifest["query_completion"] = {
        "completed_tile_category_queries": len(successful_queries),
        "expected_tile_category_queries": len(REQUIRED_CATEGORIES),
        "all_categories_complete": (
            len(successful_queries) == len(REQUIRED_CATEGORIES) and not failures
        ),
        "all_tiles_covered": (
            len(successful_queries) == len(REQUIRED_CATEGORIES) and not failures
        ),
    }
    atomic_write_json(manifest_path, manifest)
    print(
        "Local PBF collection finished: "
        f"{len(successful_queries)}/{len(REQUIRED_CATEGORIES)} categories complete; "
        f"{len(failures)} failed.",
        flush=True,
    )
    return manifest


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="Local OSM PBF extract.")
    parser.add_argument("--output", type=Path, default=Path("data/raw/osm"))
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--osmium-executable", default="osmium")
    parser.add_argument("--no-resume", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    manifest = collect_local(
        input_pbf=args.input,
        output_directory=args.output,
        run_id=args.run_id,
        resume=not args.no_resume,
        osmium_executable=args.osmium_executable,
    )
    completion = manifest.get("query_completion", {})
    print(json.dumps({
        "run_id": manifest["run_id"],
        "manifest": str((args.output / args.run_id / "collection_metadata.json").resolve()),
        "source_pbf": manifest["source_provenance"]["source_file_path"],
        "source_pbf_sha256": manifest["source_provenance"]["source_pbf_sha256"],
        "feature_counts": manifest.get("feature_counts", {}),
        "query_completion": completion,
        "osm_snapshot_timestamp": manifest.get("osm_snapshot_timestamp"),
        "last_object_timestamp_utc": manifest["source_provenance"].get("last_object_timestamp_utc"),
        "network_requests": 0,
    }, indent=2))
    return 0 if completion.get("all_categories_complete") else 2


if __name__ == "__main__":
    raise SystemExit(main())
