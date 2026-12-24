"""Tests for reproducible tiled OSM collection and preprocessing."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import geopandas as gpd
import pandas as pd
from shapely.geometry import LineString, Point

from backend.osm_data_pipeline import (
    CATEGORY_TAGS,
    CollectionError,
    _is_empty_query_error,
    build_tiles,
    collect_osm_data,
    normalize_category,
    query_hash,
    validate_processed_datasets,
)


def road_frame() -> gpd.GeoDataFrame:
    frame = gpd.GeoDataFrame(
        {
            "element": ["way"],
            "osmid": [123],
            "highway": ["footway"],
            "foot": ["designated"],
            "name": ["Example Walk"],
        },
        geometry=[LineString([(77.59, 12.97), (77.591, 12.971)])],
        crs="EPSG:4326",
    )
    return frame.set_index(["element", "osmid"])


class OSMDataPipelineTests(unittest.TestCase):
    def test_default_bengaluru_grid_is_twelve_contiguous_tiles(self):
        tiles = build_tiles(rows=4, cols=3)
        self.assertEqual(len(tiles), 12)
        self.assertEqual(tiles[0]["bounds_wsen"][:2], [77.38, 12.78])
        self.assertAlmostEqual(tiles[0]["bounds_wsen"][2], 77.55333333333333)
        self.assertAlmostEqual(tiles[0]["bounds_wsen"][3], 12.93)
        self.assertAlmostEqual(tiles[-1]["bounds_wsen"][0], 77.72666666666667)
        self.assertEqual(tiles[-1]["bounds_wsen"][1:], [13.23, 77.9, 13.38])

    def test_rejects_invalid_bounds_and_tile_dimensions(self):
        with self.assertRaises(ValueError):
            build_tiles((77.9, 12.78, 77.38, 13.38))
        with self.assertRaises(ValueError):
            build_tiles(rows=0, cols=2)

    def test_query_hash_is_deterministic_and_category_specific(self):
        first = query_hash("pedestrian_roads", [77.38, 12.78, 77.55, 12.93])
        second = query_hash("pedestrian_roads", [77.38, 12.78, 77.55, 12.93])
        crossings = query_hash("crossings", [77.38, 12.78, 77.55, 12.93])
        self.assertEqual(first, second)
        self.assertNotEqual(first, crossings)

    def test_places_query_includes_establishments_and_relevant_buildings(self):
        tags = CATEGORY_TAGS["places_buildings"]
        self.assertTrue(tags["amenity"])
        self.assertTrue(tags["shop"])
        self.assertTrue(tags["healthcare"])
        self.assertIn("school", tags["building"])
        self.assertIn("hospital", tags["building"])

    def test_empty_overpass_response_is_not_treated_as_provider_failure(self):
        error = RuntimeError(
            "InsufficientResponseError: No matching features. Check query location, tags, and log."
        )
        self.assertTrue(_is_empty_query_error(error))
        self.assertFalse(_is_empty_query_error(TimeoutError("Overpass timed out")))

    def test_normalization_deduplicates_osm_ids_and_preserves_missing_tags(self):
        first = road_frame()
        second = road_frame()
        second["surface"] = ["asphalt"]
        records, report = normalize_category("pedestrian_roads", [first, second])

        self.assertEqual(len(records), 1)
        self.assertEqual(report["duplicates_removed"], 1)
        self.assertEqual(records[0]["osm_id"], "way/123")
        self.assertEqual(records[0]["road_type"], "footway")
        self.assertEqual(records[0]["foot_access"], "designated")
        self.assertEqual(records[0]["surface"], "asphalt")
        self.assertEqual(records[0]["pedestrian_access_eligible"], True)
        self.assertEqual(json.loads(records[0]["tags_json"])["foot"], "designated")
        self.assertIsNone(records[0]["lit"])
        self.assertEqual(records[0]["geometry_type"], "LineString")

    def test_geometry_validation_rejects_invalid_or_missing_geometry(self):
        good = road_frame()
        invalid = gpd.GeoDataFrame(
            {
                "element": ["way"],
                "osmid": [124],
                "highway": ["footway"],
            },
            geometry=[None],
            crs="EPSG:4326",
        ).set_index(["element", "osmid"])
        records, report = normalize_category("pedestrian_roads", [good, invalid])
        self.assertEqual(len(records), 1)
        self.assertEqual(report["invalid_geometry_rows"], 1)
        self.assertEqual(report["invalid_geometry_reasons"]["missing_geometry"], 1)

    def test_empty_tile_is_recorded_as_complete_and_resumes_without_network(self):
        class FakeFeatures:
            def __init__(self):
                self.calls = 0

            def features_from_polygon(self, _polygon, tags):
                self.calls += 1
                if tags == CATEGORY_TAGS["crossings"]:
                    raise RuntimeError("No matching features")
                return road_frame()

        with tempfile.TemporaryDirectory() as temp_dir:
            features = FakeFeatures()
            fake_ox = SimpleNamespace(
                __version__="test",
                settings=SimpleNamespace(),
                features=features,
            )
            manifest = collect_osm_data(
                data_dir=Path(temp_dir),
                run_id="pipeline-test",
                rows=1,
                cols=1,
                categories=("pedestrian_roads", "crossings"),
                attempts=1,
                retry_delay_seconds=0,
                osmnx_module=fake_ox,
            )
            self.assertEqual(manifest["completed_tile_category_queries"], 2)
            self.assertTrue(manifest["query_completion"]["all_categories_complete"])
            self.assertEqual(manifest["feature_counts"]["pedestrian_roads"], 1)
            self.assertEqual(manifest["feature_counts"]["crossings"], 0)
            self.assertEqual(manifest["query_checkpoints"]["r000_c000:crossings"]["status"], "empty")
            self.assertTrue((Path(temp_dir) / "cleaned_bengaluru_pedestrian_roads.csv").is_file())
            self.assertTrue((Path(temp_dir) / "cleaned_bengaluru_crossings.csv").is_file())

            def must_not_query(*_args, **_kwargs):
                raise AssertionError("A valid tile checkpoint should be reused.")

            fake_ox.features.features_from_polygon = must_not_query
            resumed = collect_osm_data(
                data_dir=Path(temp_dir),
                run_id="pipeline-test",
                rows=1,
                cols=1,
                categories=("pedestrian_roads", "crossings"),
                attempts=1,
                retry_delay_seconds=0,
                osmnx_module=fake_ox,
            )
            self.assertEqual(resumed["completed_tile_category_queries"], 2)
            self.assertEqual(resumed["resumed_queries"], 2)
            self.assertEqual(resumed["query_checkpoints"]["r000_c000:crossings"]["status"], "empty")

    def test_failed_provider_query_does_not_publish_partial_cleaned_files(self):
        class FakeFeatures:
            def features_from_polygon(self, *_args, **_kwargs):
                raise TimeoutError("Overpass unavailable")

        with tempfile.TemporaryDirectory() as temp_dir:
            fake_ox = SimpleNamespace(
                __version__="test",
                settings=SimpleNamespace(),
                features=FakeFeatures(),
            )
            with self.assertRaises(CollectionError):
                collect_osm_data(
                    data_dir=Path(temp_dir),
                    run_id="failed-run",
                    rows=1,
                    cols=1,
                    categories=("pedestrian_roads",),
                    attempts=1,
                    retry_delay_seconds=0,
                    osmnx_module=fake_ox,
                )
            self.assertFalse((Path(temp_dir) / "cleaned_bengaluru_pedestrian_roads.csv").exists())
            saved_manifest = Path(temp_dir) / "raw/osm/failed-run/collection_manifest.json"
            self.assertTrue(saved_manifest.is_file())
            payload = json.loads(saved_manifest.read_text(encoding="utf-8"))
            self.assertEqual(payload["query_checkpoints"]["r000_c000:pedestrian_roads"]["status"], "failed")

    def test_existing_dataset_validator_reports_missing_places_data(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            # Empty but well-formed legacy CSVs are valid as files; the audit
            # should still flag the absent new places/buildings collection.
            schemas = {
                "cleaned_bengaluru_pedestrian_roads.csv": "osm_id,road_type,geometry,geometry_type\n",
                "cleaned_bengaluru_crossings.csv": "osm_id,longitude,latitude\n",
                "cleaned_bengaluru_lit_features.csv": "osm_id,lit,geometry,geometry_type\n",
                "cleaned_bengaluru_street_lamps.csv": "osm_id,longitude,latitude\n",
            }
            for filename, header in schemas.items():
                (root / filename).write_text(header, encoding="utf-8")
            report = validate_processed_datasets(root)
            self.assertFalse(report["all_required_files_present"])
            self.assertEqual(report["datasets"]["places_buildings"]["status"], "missing")


if __name__ == "__main__":
    unittest.main()
