"""Regression tests for the local PBF Objective 1 collector."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import geopandas as gpd
from shapely.geometry import LineString, Point, Polygon, mapping

from data_pipeline.build_spatial_index import build_index
from data_pipeline.prepare_data import prepare
from data_pipeline.collect_local_osm import (
    OSMIUM_FILTERS,
    REQUIRED_CATEGORIES,
    _extract_category,
    _extract_fileinfo,
    _load_checkpoint,
    collect_local,
)


FILEINFO = """File:
  Name: sample.osm.pbf
Header:
  Bounding boxes:
    (77.38,12.78,77.9,13.38)
Data:
  Bounding box: (76.08,10.76,80.19,15.81)
Timestamps:
  First: 2007-03-14T13:56:35Z
  Last: 2026-12-01T14:56:23Z
Number of nodes: 10
"""


class LocalPbfCollectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "bengaluru.osm.pbf"
        self.source.write_bytes(b"small test PBF content")

    def tearDown(self):
        self.temp.cleanup()

    def test_category_filter_contract_covers_six_objective1_categories(self):
        self.assertEqual(set(OSMIUM_FILTERS), set(REQUIRED_CATEGORIES))
        self.assertIn("w/highway", OSMIUM_FILTERS["pedestrian_roads"])
        self.assertIn("nwr/building", OSMIUM_FILTERS["buildings"])
        self.assertIn("nwr/office", OSMIUM_FILTERS["establishments"])
        self.assertIn("nwr/footway=crossing", OSMIUM_FILTERS["crossings"])

    def test_fileinfo_accepts_declared_study_bounds_and_keeps_object_timestamps_separate(self):
        def fake_run(command):
            if command[-1] == "--version":
                return SimpleNamespace(stdout="osmium 1.19.1\n", stderr="")
            return SimpleNamespace(stdout=FILEINFO, stderr="")

        with patch("data_pipeline.collect_local_osm._run", side_effect=fake_run):
            version, metadata = _extract_fileinfo("osmium", self.source)

        self.assertEqual(version, "osmium 1.19.1")
        self.assertEqual(metadata["header_bbox_wsen"], [77.38, 12.78, 77.9, 13.38])
        self.assertEqual(metadata["data_bbox_wsen"], [76.08, 10.76, 80.19, 15.81])
        self.assertTrue(metadata["header_bbox_contains_study_area"])
        self.assertEqual(metadata["last_object_timestamp_utc"], "2026-12-01T14:56:23Z")

    def test_fileinfo_rejects_extract_whose_header_does_not_cover_study_area(self):
        outside = FILEINFO.replace(
            "(77.38,12.78,77.9,13.38)",
            "(77.40,12.80,77.88,13.36)",
        )

        def fake_run(command):
            if command[-1] == "--version":
                return SimpleNamespace(stdout="osmium 1.19.1\n", stderr="")
            return SimpleNamespace(stdout=outside, stderr="")

        with patch("data_pipeline.collect_local_osm._run", side_effect=fake_run):
            with self.assertRaisesRegex(ValueError, "do not cover the complete SafeWalk study area"):
                _extract_fileinfo("osmium", self.source)

    def test_local_collection_writes_six_successful_checkpoints_and_manifest(self):
        fake_ox = SimpleNamespace(__version__="2.0.6")
        empty_payload = {"type": "FeatureCollection", "features": []}
        with (
            patch("data_pipeline.collect_local_osm.shutil.which", return_value="/usr/bin/osmium"),
            patch(
                "data_pipeline.collect_local_osm._extract_fileinfo",
                return_value=("osmium 1.19.1", {
                    "header_bbox_wsen": [77.38, 12.78, 77.9, 13.38],
                    "data_bbox_wsen": [76.08, 10.76, 80.19, 15.81],
                    "header_bbox_contains_study_area": True,
                    "first_object_timestamp_utc": "2007-03-14T13:56:35Z",
                    "last_object_timestamp_utc": "2026-12-01T14:56:23Z",
                    "fileinfo_output": FILEINFO,
                }),
            ),
            patch(
                "data_pipeline.collect_local_osm._extract_category",
                return_value=empty_payload,
            ) as extract,
        ):
            manifest = collect_local(
                input_pbf=self.source,
                output_directory=self.root / "raw",
                run_id="local-pbf-test",
                osmnx_module=fake_ox,
            )

        self.assertEqual(extract.call_count, 6)
        self.assertEqual(manifest["source_provenance"]["source_mode"], "local_pbf")
        self.assertEqual(manifest["source_provenance"]["header_bbox_wsen"], [77.38, 12.78, 77.9, 13.38])
        self.assertIsNone(manifest["osm_snapshot_timestamp"])
        self.assertEqual(manifest["query_settings"]["network_requests"], 0)
        self.assertEqual(manifest["query_completion"]["completed_tile_category_queries"], 6)
        self.assertEqual(manifest["query_completion"]["expected_tile_category_queries"], 6)
        self.assertTrue(manifest["query_completion"]["all_categories_complete"])
        self.assertEqual(set(manifest["feature_counts"]), set(REQUIRED_CATEGORIES))
        for item in manifest["successful_queries"]:
            self.assertEqual(item["status"], "empty")
            feature_file = self.root / "raw" / "local-pbf-test" / item["feature_file"]
            checkpoint = feature_file.with_name(feature_file.stem + ".checkpoint.json")
            self.assertTrue(feature_file.is_file())
            self.assertTrue(checkpoint.is_file())
            self.assertEqual(item["feature_file_sha256"], json.loads(checkpoint.read_text())["feature_file_sha256"])

    def test_checkpoint_validation_hashes_large_geojson_without_loading_it_into_memory(self):
        feature_path = self.root / "large.geojson"
        checkpoint_path = self.root / "large.checkpoint.json"

        # A valid small FeatureCollection padded to represent a large raw file.
        # The checkpoint contains the hash of the full, uncompressed payload.
        payload = b'{"features":[],' + (b" " * (2 * 1024 * 1024)) + b'"type":"FeatureCollection"}'
        feature_path.write_bytes(payload)
        checkpoint_path.write_text(json.dumps({
            "query_hash": "expected-query-hash",
            "feature_count": 0,
            "feature_file_sha256": __import__("hashlib").sha256(payload).hexdigest(),
        }), encoding="utf-8")

        original_loads = json.loads

        def reject_feature_collection_decode(value, *args, **kwargs):
            if isinstance(value, str) and "FeatureCollection" in value:
                raise AssertionError("The raw FeatureCollection must not be decoded into RAM.")
            return original_loads(value, *args, **kwargs)

        with patch(
            "data_pipeline.collect_local_osm.json.loads",
            side_effect=reject_feature_collection_decode,
        ):
            checkpoint = _load_checkpoint(
                feature_path,
                checkpoint_path,
                "expected-query-hash",
            )

        self.assertIsNotNone(checkpoint)
        self.assertEqual(checkpoint["feature_count"], 0)

    def test_local_collection_resumes_matching_source_checkpoints_without_reextracting(self):
        fake_ox = SimpleNamespace(__version__="2.0.6")
        empty_payload = {"type": "FeatureCollection", "features": []}
        patches = (
            patch("data_pipeline.collect_local_osm.shutil.which", return_value="/usr/bin/osmium"),
            patch(
                "data_pipeline.collect_local_osm._extract_fileinfo",
                return_value=("osmium 1.19.1", {
                    "header_bbox_wsen": [77.38, 12.78, 77.9, 13.38],
                    "data_bbox_wsen": [76.08, 10.76, 80.19, 15.81],
                    "header_bbox_contains_study_area": True,
                    "first_object_timestamp_utc": None,
                    "last_object_timestamp_utc": None,
                    "fileinfo_output": FILEINFO,
                }),
            ),
        )
        with patches[0], patches[1], patch(
            "data_pipeline.collect_local_osm._extract_category", return_value=empty_payload
        ):
            collect_local(
                input_pbf=self.source,
                output_directory=self.root / "raw",
                run_id="resume-test",
                osmnx_module=fake_ox,
            )

        with patches[0], patches[1], patch(
            "data_pipeline.collect_local_osm._extract_category",
            side_effect=AssertionError("Matching local PBF checkpoints should be reused."),
        ):
            resumed = collect_local(
                input_pbf=self.source,
                output_directory=self.root / "raw",
                run_id="resume-test",
                osmnx_module=fake_ox,
            )

        self.assertTrue(resumed["query_completion"]["all_categories_complete"])
        self.assertTrue(all(item["status"] == "resumed_empty" for item in resumed["successful_queries"]))

    def test_run_id_cannot_be_reused_with_different_source_pbf(self):
        fake_ox = SimpleNamespace(__version__="2.0.6")
        empty_payload = {"type": "FeatureCollection", "features": []}
        with (
            patch("data_pipeline.collect_local_osm.shutil.which", return_value="/usr/bin/osmium"),
            patch(
                "data_pipeline.collect_local_osm._extract_fileinfo",
                return_value=("osmium 1.19.1", {
                    "header_bbox_wsen": [77.38, 12.78, 77.9, 13.38],
                    "data_bbox_wsen": None,
                    "header_bbox_contains_study_area": True,
                    "first_object_timestamp_utc": None,
                    "last_object_timestamp_utc": None,
                    "fileinfo_output": FILEINFO,
                }),
            ),
            patch("data_pipeline.collect_local_osm._extract_category", return_value=empty_payload),
        ):
            collect_local(
                input_pbf=self.source,
                output_directory=self.root / "raw",
                run_id="source-lock-test",
                osmnx_module=fake_ox,
            )

        self.source.write_bytes(b"different source PBF")
        with (
            patch("data_pipeline.collect_local_osm.shutil.which", return_value="/usr/bin/osmium"),
            patch(
                "data_pipeline.collect_local_osm._extract_fileinfo",
                return_value=("osmium 1.19.1", {
                    "header_bbox_wsen": [77.38, 12.78, 77.9, 13.38],
                    "data_bbox_wsen": None,
                    "header_bbox_contains_study_area": True,
                    "first_object_timestamp_utc": None,
                    "last_object_timestamp_utc": None,
                    "fileinfo_output": FILEINFO,
                }),
            ),
        ):
            with self.assertRaisesRegex(ValueError, "different PBF checksum"):
                collect_local(
                    input_pbf=self.source,
                    output_directory=self.root / "raw",
                    run_id="source-lock-test",
                    osmnx_module=fake_ox,
                )

    def test_local_pbf_manifest_flows_through_preprocessing_and_sqlite_index(self):
        fake_ox = SimpleNamespace(__version__="2.0.6")

        features = {
            "pedestrian_roads": {
                "element": "way", "id": 101, "highway": "footway",
                "foot": "designated", "surface": "asphalt",
                "geometry": mapping(LineString([(77.600, 12.970), (77.601, 12.970)])),
            },
            "crossings": {
                "element": "node", "id": 102, "highway": "crossing",
                "crossing": "marked",
                "geometry": mapping(Point(77.6005, 12.970)),
            },
            "lit_features": {
                "element": "way", "id": 103, "lit": "yes",
                "geometry": mapping(LineString([(77.600, 12.971), (77.601, 12.971)])),
            },
            "street_lamps": {
                "element": "node", "id": 104, "man_made": "street_lamp",
                "geometry": mapping(Point(77.6005, 12.971)),
            },
            "buildings": {
                "element": "way", "id": 105, "building": "commercial",
                "geometry": mapping(Polygon([
                    (77.602, 12.970), (77.603, 12.970),
                    (77.603, 12.971), (77.602, 12.971),
                    (77.602, 12.970),
                ])),
            },
            "establishments": {
                "element": "node", "id": 106, "amenity": "cafe",
                "name": "Test Cafe",
                "geometry": mapping(Point(77.6025, 12.9715)),
            },
        }

        def extract(**kwargs):
            properties = features[kwargs["category"]].copy()
            geometry = properties.pop("geometry")
            return {
                "type": "FeatureCollection",
                "features": [{
                    "type": "Feature",
                    "properties": properties,
                    "geometry": geometry,
                }],
            }

        output_root = self.root / "data"
        raw_root = output_root / "raw" / "osm"
        with (
            patch("data_pipeline.collect_local_osm.shutil.which", return_value="/usr/bin/osmium"),
            patch(
                "data_pipeline.collect_local_osm._extract_fileinfo",
                return_value=("osmium 1.19.1", {
                    "header_bbox_wsen": [77.38, 12.78, 77.9, 13.38],
                    "data_bbox_wsen": [76.08, 10.76, 80.19, 15.81],
                    "header_bbox_contains_study_area": True,
                    "first_object_timestamp_utc": "2007-03-14T13:56:35Z",
                    "last_object_timestamp_utc": "2026-12-01T14:56:23Z",
                    "fileinfo_output": FILEINFO,
                }),
            ),
            patch("data_pipeline.collect_local_osm._extract_category", side_effect=extract),
        ):
            manifest = collect_local(
                input_pbf=self.source,
                output_directory=raw_root,
                run_id="local-e2e",
                osmnx_module=fake_ox,
            )

        self.assertTrue(manifest["query_completion"]["all_categories_complete"])
        quality = prepare(raw_root=raw_root, run_id="local-e2e")
        self.assertEqual(set(quality["datasets"]), set(REQUIRED_CATEGORIES))
        for dataset in quality["datasets"].values():
            self.assertEqual(dataset["rows"], 1)
            self.assertEqual(dataset["invalid_geometry_rows"], 0)

        database_path = output_root / "offline" / "local-e2e.sqlite"
        index_result = build_index(
            data_directory=Path(quality["output_directory"]),
            collection_manifest_path=raw_root / "local-e2e" / "collection_metadata.json",
            quality_report_path=Path(quality["quality_report_path"]),
            output_path=database_path,
        )
        self.assertEqual(index_result["integrity_check"], "ok")
        self.assertTrue(index_result["data_collection_complete"])
        self.assertTrue(index_result["context_coverage_complete"])
        self.assertEqual(index_result["feature_count"], 6)
        self.assertEqual(index_result["completed_tile_category_queries"], 6)
        self.assertTrue(database_path.is_file())

    def test_category_extractor_uses_referenced_objects_and_local_xml_parser(self):
        temp_dir = self.root / "temp"
        temp_dir.mkdir()
        filtered = temp_dir / "buildings.osm.pbf"
        xml = temp_dir / "buildings.osm"
        empty_gdf = gpd.GeoDataFrame(
            geometry=gpd.GeoSeries([], crs="EPSG:4326"),
            crs="EPSG:4326",
        )
        fake_ox = SimpleNamespace(
            features=SimpleNamespace(
                features_from_xml=lambda filepath, **kwargs: empty_gdf
            )
        )
        commands = []

        def fake_run(command):
            commands.append(command)
            if command[1] == "tags-filter":
                Path(command[command.index("-o") + 1]).write_bytes(b"filtered")
            elif command[1] == "cat":
                Path(command[command.index("-o") + 1]).write_text(
                    "<osm version='0.6'></osm>", encoding="utf-8"
                )
            return SimpleNamespace(stdout="", stderr="")

        with patch("data_pipeline.collect_local_osm._run", side_effect=fake_run):
            payload = _extract_category(
                osmium="osmium",
                source_pbf=self.source,
                category="buildings",
                temp_dir=temp_dir,
                osmnx_module=fake_ox,
            )

        self.assertEqual(payload, {"type": "FeatureCollection", "features": []})
        self.assertIn("nwr/building", commands[0])
        self.assertNotIn("-R", commands[0])
        self.assertIn("-f", commands[1])
        self.assertIn("osm", commands[1])


if __name__ == "__main__":
    unittest.main()
