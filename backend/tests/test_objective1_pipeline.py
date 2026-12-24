from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import geopandas as gpd
import pandas as pd
from shapely.geometry import LineString, Point, box
from shapely.geometry import mapping

from data_pipeline.collect_osm import (
    QUERY_DEFINITIONS,
    _configure_osmnx,
    collect,
    sha256_file,
)
from data_pipeline.prepare_data import prepare


class InsufficientResponseError(Exception):
    pass


class Objective1CollectionTests(unittest.TestCase):
    def _roads_gdf(self):
        frame = gpd.GeoDataFrame(
            {"highway": ["footway"], "foot": ["yes"], "surface": ["asphalt"]},
            geometry=[LineString([(77.600, 12.970), (77.601, 12.970)])],
            crs="EPSG:4326",
        )
        frame.index = pd.MultiIndex.from_tuples(
            [("way", 101)], names=["element", "id"]
        )
        return frame

    def test_collect_writes_checkpoints_and_resumes_matching_query(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch(
                "data_pipeline.collect_osm.ox.features.features_from_polygon",
                return_value=self._roads_gdf(),
            ) as query:
                manifest = collect(
                    output_directory=Path(directory),
                    run_id="test-run",
                    study_polygon=box(77.600, 12.970, 77.610, 12.980),
                    selected_categories=["pedestrian_roads"],
                    tile_size_m=50_000,
                    retry_delay_seconds=0,
                )
                self.assertEqual(query.call_count, 1)

            self.assertTrue(manifest["query_completion"]["all_categories_complete"])
            self.assertEqual(len(manifest["successful_queries"]), 1)
            pair = manifest["successful_queries"][0]
            feature_file = Path(directory) / "test-run" / pair["feature_file"]
            checkpoint = feature_file.with_suffix(".checkpoint.json")
            self.assertTrue(feature_file.is_file())
            self.assertTrue(checkpoint.is_file())
            payload = json.loads(feature_file.read_text(encoding="utf-8"))
            self.assertEqual(payload["features"][0]["properties"]["element"], "way")
            self.assertEqual(payload["features"][0]["properties"]["id"], 101)

            with patch(
                "data_pipeline.collect_osm.ox.features.features_from_polygon"
            ) as query_again:
                resumed = collect(
                    output_directory=Path(directory),
                    run_id="test-run",
                    study_polygon=box(77.600, 12.970, 77.610, 12.980),
                    selected_categories=["pedestrian_roads"],
                    tile_size_m=50_000,
                    retry_delay_seconds=0,
                )
                query_again.assert_not_called()
            self.assertEqual(resumed["successful_queries"][0]["status"], "resumed")


    def test_targeted_retry_preserves_previous_category_coverage(self):
        with tempfile.TemporaryDirectory() as directory:
            calls = []
            def query(polygon, tags):
                calls.append(tags)
                if tags == {"highway": True}:
                    return self._roads_gdf()
                return self._roads_gdf()

            with patch(
                "data_pipeline.collect_osm.ox.features.features_from_polygon",
                side_effect=query,
            ):
                collect(
                    output_directory=Path(directory),
                    run_id="retry-run",
                    study_polygon=box(77.600, 12.970, 77.610, 12.980),
                    selected_categories=["pedestrian_roads"],
                    tile_size_m=50_000,
                    retry_delay_seconds=0,
                )

            calls.clear()
            with patch(
                "data_pipeline.collect_osm.ox.features.features_from_polygon",
                side_effect=query,
            ):
                resumed = collect(
                    output_directory=Path(directory),
                    run_id="retry-run",
                    study_polygon=box(77.600, 12.970, 77.610, 12.980),
                    selected_categories=["crossings"],
                    tile_size_m=50_000,
                    retry_delay_seconds=0,
                )

            self.assertEqual(
                set(resumed["query_definitions"]),
                {"pedestrian_roads", "crossings"},
            )
            self.assertEqual(
                [item["category"] for item in resumed["successful_queries"]],
                ["pedestrian_roads", "crossings"],
            )
            self.assertTrue(resumed["query_completion"]["all_categories_complete"])

    def test_successful_empty_query_is_coverage_not_a_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch(
                "data_pipeline.collect_osm.ox.features.features_from_polygon",
                side_effect=InsufficientResponseError("No matching features."),
            ):
                manifest = collect(
                    output_directory=Path(directory),
                    run_id="empty-run",
                    study_polygon=box(77.600, 12.970, 77.610, 12.980),
                    selected_categories=["street_lamps"],
                    tile_size_m=50_000,
                    attempts=1,
                    retry_delay_seconds=0,
                )
            self.assertTrue(manifest["query_completion"]["all_categories_complete"])
            self.assertEqual(manifest["successful_queries"][0]["status"], "empty")
            self.assertEqual(manifest["successful_queries"][0]["raw_feature_count"], 0)
            self.assertEqual(manifest["failed_or_incomplete_queries"], [])

    def test_failed_query_is_never_marked_as_covered(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch(
                "data_pipeline.collect_osm.ox.features.features_from_polygon",
                side_effect=TimeoutError("Overpass timeout"),
            ):
                manifest = collect(
                    output_directory=Path(directory),
                    run_id="failed-run",
                    study_polygon=box(77.600, 12.970, 77.610, 12.980),
                    selected_categories=["crossings"],
                    tile_size_m=50_000,
                    attempts=2,
                    retry_delay_seconds=0,
                )
            self.assertFalse(manifest["query_completion"]["all_categories_complete"])
            self.assertEqual(manifest["query_completion"]["completed_tile_category_queries"], 0)
            self.assertEqual(manifest["query_completion"]["expected_tile_category_queries"], 1)
            self.assertEqual(len(manifest["failed_or_incomplete_queries"]), 1)
            self.assertEqual(manifest["successful_queries"], [])


class Objective1PreprocessingTests(unittest.TestCase):
    def _write_feature_file(self, path: Path, features: list[dict]):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"type": "FeatureCollection", "features": features}),
            encoding="utf-8",
        )

    def test_preprocessing_deduplicates_and_applies_pedestrian_access_filter(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run_id = "prepare-run"
            run_root = root / "raw" / run_id
            roads = [
                {
                    "type": "Feature",
                    "properties": {
                        "element": "way",
                        "id": 101,
                        "highway": "footway",
                        "foot": "yes",
                        "surface": "asphalt",
                        "sidewalk": "both",
                        "width": "2.5",
                    },
                    "geometry": mapping(LineString([(77.600, 12.970), (77.601, 12.970)])),
                },
                {
                    "type": "Feature",
                    "properties": {
                        "element": "way",
                        "id": 101,
                        "highway": "footway",
                        "foot": "yes",
                        "surface": "asphalt",
                    },
                    "geometry": mapping(LineString([(77.600, 12.970), (77.601, 12.970)])),
                },
                {
                    "type": "Feature",
                    "properties": {
                        "element": "way",
                        "id": 102,
                        "highway": "motorway",
                    },
                    "geometry": mapping(LineString([(77.602, 12.970), (77.603, 12.970)])),
                },
                {
                    "type": "Feature",
                    "properties": {
                        "element": "node",
                        "id": 103,
                        "highway": "street_lamp",
                    },
                    "geometry": mapping(Point(77.604, 12.970)),
                },
            ]
            crossing = [
                {
                    "type": "Feature",
                    "properties": {
                        "element": "way",
                        "id": 201,
                        "highway": "footway",
                        "footway": "crossing",
                        "crossing": "marked",
                    },
                    "geometry": mapping(LineString([(77.600, 12.971), (77.601, 12.971)])),
                }
            ]
            self._write_feature_file(
                run_root / "raw" / "pedestrian_roads" / "tile-1.geojson", roads
            )
            self._write_feature_file(
                run_root / "raw" / "crossings" / "tile-1.geojson", crossing
            )
            manifest = {
                "run_id": run_id,
                "collection_timestamp_utc": "2026-12-24T00:00:00+00:00",
                "study_area_bounds_wsen": [77.6, 12.97, 77.61, 12.98],
                "query_definitions": {
                    "pedestrian_roads": {"tags_union": {"highway": True}},
                    "crossings": {"tags_union": {"highway": "crossing", "crossing": True}},
                },
                "successful_queries": [
                    {"tile_id": "tile-1", "category": "pedestrian_roads",
                     "status": "downloaded", "feature_file": "raw/pedestrian_roads/tile-1.geojson",
                     "query_hash": "roads-query-hash",
                     "feature_file_sha256": sha256_file(run_root / "raw" / "pedestrian_roads" / "tile-1.geojson")},
                    {"tile_id": "tile-1", "category": "crossings",
                     "status": "downloaded", "feature_file": "raw/crossings/tile-1.geojson",
                     "query_hash": "crossings-query-hash",
                     "feature_file_sha256": sha256_file(run_root / "raw" / "crossings" / "tile-1.geojson")},
                ],
                "failed_or_incomplete_queries": [],
                "query_completion": {"all_categories_complete": True},
            }
            (run_root / "collection_metadata.json").write_text(
                json.dumps(manifest), encoding="utf-8"
            )

            report = prepare(
                raw_root=root / "raw",
                run_id=run_id,
                output_directory=root / "cleaned",
                report_path=root / "report.json",
            )
            roads_frame = pd.read_csv(root / "cleaned" / "cleaned_bengaluru_pedestrian_roads.csv")
            crossing_frame = pd.read_csv(root / "cleaned" / "cleaned_bengaluru_crossings.csv")

            self.assertEqual(len(roads_frame), 1)
            self.assertEqual(roads_frame.loc[0, "osm_id"], "way/101")
            self.assertEqual(roads_frame.loc[0, "road_type"], "footway")
            self.assertEqual(roads_frame.loc[0, "foot_access"], "yes")
            self.assertEqual(roads_frame.loc[0, "source_tile_id"], "tile-1")
            self.assertEqual(roads_frame.loc[0, "source_query_hash"], "roads-query-hash")
            self.assertEqual(json.loads(roads_frame.loc[0, "geometry"])["type"], "LineString")
            self.assertEqual(len(crossing_frame), 1)
            self.assertEqual(crossing_frame.loc[0, "osm_id"], "way/201")
            self.assertEqual(crossing_frame.loc[0, "footway"], "crossing")
            self.assertEqual(report["deduplication"]["pedestrian_roads"]["duplicate_osm_elements_removed"], 1)
            self.assertEqual(
                report["filtering"]["pedestrian_roads"]["pedestrian_access_rejections"],
                {
                    "motorway_or_non_walkable_road_class": 1,
                    "non_way_highway_element": 1,
                },
            )
            self.assertTrue((root / "report.json").is_file())


class Objective1ConfigurationTests(unittest.TestCase):
    def test_osmnx_2_uses_overpass_url_setting(self):
        import osmnx as ox

        original_url = getattr(ox.settings, "overpass_url", None)
        try:
            _configure_osmnx(
                overpass_endpoint="https://overpass.example.org/api",
                timeout_seconds=240,
            )
            self.assertEqual(ox.settings.overpass_url, "https://overpass.example.org/api")
            self.assertEqual(ox.settings.requests_timeout, 240)
            self.assertTrue(ox.settings.overpass_rate_limit)
        finally:
            if original_url is not None:
                ox.settings.overpass_url = original_url

    def test_establishment_queries_include_offices_and_public_transport(self):
        tags = QUERY_DEFINITIONS["establishments"]
        self.assertTrue(tags["office"])
        self.assertTrue(tags["public_transport"])
        self.assertTrue(QUERY_DEFINITIONS["crossings"]["footway"] == "crossing")

    def test_collector_rejects_interpreter_url_not_base_api_url(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "base API URL"):
                collect(
                    output_directory=Path(directory),
                    run_id="bad-endpoint",
                    selected_categories=["pedestrian_roads"],
                    overpass_endpoint="https://overpass.example.org/api/interpreter",
                    retry_delay_seconds=0,
                )


class Objective1CheckpointIntegrityTests(unittest.TestCase):

    def test_default_preprocessing_output_does_not_overwrite_objective2_cleaned_csvs(self):
        import os

        previous_directory = Path.cwd()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            os.chdir(root)
            try:
                run_id = "isolated-output-run"
                run_root = root / "data" / "raw" / "osm" / run_id
                raw_feature_path = run_root / "raw" / "pedestrian_roads" / "tile-1.geojson"
                feature = {
                    "type": "Feature",
                    "properties": {
                        "element": "way",
                        "id": 901,
                        "highway": "footway",
                        "foot": "yes",
                    },
                    "geometry": mapping(LineString([(77.600, 12.970), (77.601, 12.970)])),
                }
                raw_feature_path.parent.mkdir(parents=True, exist_ok=True)
                raw_feature_path.write_text(
                    json.dumps({"type": "FeatureCollection", "features": [feature]}),
                    encoding="utf-8",
                )
                manifest = {
                    "run_id": run_id,
                    "collection_timestamp_utc": "2026-12-24T00:00:00+00:00",
                    "study_area_bounds_wsen": [77.6, 12.97, 77.61, 12.98],
                    "query_definitions": {"pedestrian_roads": {"tags_union": {"highway": True}}},
                    "successful_queries": [{
                        "tile_id": "tile-1",
                        "category": "pedestrian_roads",
                        "status": "downloaded",
                        "feature_file": "raw/pedestrian_roads/tile-1.geojson",
                        "query_hash": "roads-query-hash",
                        "feature_file_sha256": sha256_file(raw_feature_path),
                    }],
                    "failed_or_incomplete_queries": [],
                    "query_completion": {"all_categories_complete": True},
                }
                (run_root / "collection_metadata.json").write_text(
                    json.dumps(manifest), encoding="utf-8"
                )

                legacy_file = root / "data" / "cleaned_bengaluru_pedestrian_roads.csv"
                legacy_file.parent.mkdir(parents=True, exist_ok=True)
                legacy_file.write_text("legacy_objective2_input\\nkeep-me\\n", encoding="utf-8")

                report = prepare(raw_root=Path("data/raw/osm"), run_id=run_id)

                expected_output = (
                    root / "data" / "processed" / run_id / "cleaned"
                    / "cleaned_bengaluru_pedestrian_roads.csv"
                )
                expected_report = (
                    root / "data" / "processed" / run_id
                    / "objective1_data_quality_report.json"
                )
                self.assertTrue(expected_output.is_file())
                self.assertTrue(expected_report.is_file())
                self.assertEqual(legacy_file.read_text(encoding="utf-8"), "legacy_objective2_input\\nkeep-me\\n")
                self.assertEqual(report["output_directory"], str(expected_output.parent.resolve()))
                self.assertEqual(report["quality_report_path"], str(expected_report.resolve()))
            finally:
                os.chdir(previous_directory)

    def test_preprocessing_rejects_changed_raw_checkpoint(self):
        from data_pipeline.prepare_data import _iter_raw_records

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run_id = "checksum-run"
            feature_path = root / run_id / "raw" / "pedestrian_roads" / "tile-1.geojson"
            feature_path.parent.mkdir(parents=True)
            feature_path.write_text(
                json.dumps({"type": "FeatureCollection", "features": []}),
                encoding="utf-8",
            )
            manifest = {
                "successful_queries": [{
                    "tile_id": "tile-1",
                    "category": "pedestrian_roads",
                    "feature_file": "raw/pedestrian_roads/tile-1.geojson",
                    "feature_file_sha256": "0" * 64,
                }]
            }
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                list(_iter_raw_records(root, run_id, "pedestrian_roads", manifest))


if __name__ == "__main__":
    unittest.main()
