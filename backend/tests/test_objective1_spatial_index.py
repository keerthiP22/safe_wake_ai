from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import pandas as pd
from shapely.geometry import LineString, Point, Polygon, mapping

from backend.local_osm_context import query_local_osm_context
from data_pipeline.build_spatial_index import build_index


def _geometry(value):
    return json.dumps(value, separators=(",", ":"))


class Objective1SpatialIndexTests(unittest.TestCase):
    def _write_cleaned_data(self, root: Path):
        frames = {
            "cleaned_bengaluru_pedestrian_roads.csv": pd.DataFrame([{
                "osm_id": "way/100",
                "element_type": "way",
                "geometry_type": "LineString",
                "geometry": _geometry(mapping(LineString([(77.600, 12.970), (77.610, 12.970)]))),
                "original_tags_json": json.dumps({"highway": "footway", "foot": "yes", "surface": "asphalt"}),
            }]),
            "cleaned_bengaluru_crossings.csv": pd.DataFrame([{
                "osm_id": "node/200",
                "element_type": "node",
                "geometry_type": "Point",
                "geometry": _geometry(mapping(Point(77.605, 12.970))),
                "original_tags_json": json.dumps({"highway": "crossing", "crossing": "marked"}),
            }]),
            "cleaned_bengaluru_street_lamps.csv": pd.DataFrame([{
                "osm_id": "node/300",
                "element_type": "node",
                "geometry_type": "Point",
                "geometry": _geometry(mapping(Point(77.606, 12.970))),
                "original_tags_json": json.dumps({"man_made": "street_lamp"}),
            }]),
            "cleaned_bengaluru_lit_features.csv": pd.DataFrame([{
                "osm_id": "way/400",
                "element_type": "way",
                "geometry_type": "LineString",
                "geometry": _geometry(mapping(LineString([(77.604, 12.971), (77.607, 12.971)]))),
                "original_tags_json": json.dumps({"lit": "yes"}),
            }]),
            "cleaned_bengaluru_buildings.csv": pd.DataFrame([{
                "osm_id": "way/500",
                "element_type": "way",
                "geometry_type": "Polygon",
                "geometry": _geometry(mapping(__import__("shapely.geometry", fromlist=["Polygon"]).Polygon([
                    (77.604, 12.972), (77.605, 12.972), (77.605, 12.973),
                    (77.604, 12.973), (77.604, 12.972),
                ]))),
                "original_tags_json": json.dumps({"building": "yes", "name": "Test Building"}),
            }]),
            "cleaned_bengaluru_establishments.csv": pd.DataFrame([{
                "osm_id": "node/600",
                "element_type": "node",
                "geometry_type": "Point",
                "geometry": _geometry(mapping(Point(77.607, 12.972))),
                "original_tags_json": json.dumps({"amenity": "cafe", "name": "Test Cafe"}),
            }]),
        }
        category_by_filename = {
            "cleaned_bengaluru_pedestrian_roads.csv": "pedestrian_roads",
            "cleaned_bengaluru_crossings.csv": "crossings",
            "cleaned_bengaluru_street_lamps.csv": "street_lamps",
            "cleaned_bengaluru_lit_features.csv": "lit_features",
            "cleaned_bengaluru_buildings.csv": "buildings",
            "cleaned_bengaluru_establishments.csv": "establishments",
        }
        for filename, frame in frames.items():
            category = category_by_filename[filename]
            frame["source_tile_id"] = "tile-1"
            frame["source_query_hash"] = f"hash-{category}"
            frame.to_csv(root / filename, index=False)

    def _manifest(self, path: Path):
        tile_bounds = [77.59, 12.96, 77.62, 12.98]
        west, south, east, north = tile_bounds
        ring = [[west, south], [east, south], [east, north], [west, north], [west, south]]
        categories = ["pedestrian_roads", "crossings", "street_lamps", "lit_features", "buildings", "establishments"]
        manifest = {
            "run_id": "index-fixture",
            "source": "OpenStreetMap fixture",
            "collection_timestamp_utc": "2026-12-24T00:00:00+00:00",
            "osm_snapshot_timestamp": None,
            "study_area_bounds_wsen": tile_bounds,
            "tiles": [{
                "tile_id": "tile-1",
                "bounds_wsen": tile_bounds,
                "boundary": {"type": "Polygon", "coordinates": [ring]},
            }],
            "query_definitions": {
                "pedestrian_roads": {"tags_union": {"highway": True}},
                "crossings": {"tags_union": {"highway": "crossing", "crossing": True}},
                "street_lamps": {"tags_union": {"man_made": "street_lamp", "highway": "street_lamp"}},
                "lit_features": {"tags_union": {"lit": True}},
                "buildings": {"tags_union": {"building": True}},
                "establishments": {"tags_union": {"amenity": True, "healthcare": True, "shop": True, "tourism": True, "leisure": True}},
            },
            "successful_queries": [
                {
                    "tile_id": "tile-1",
                    "category": category,
                    "status": "downloaded",
                    "query_hash": f"hash-{category}",
                }
                for category in categories
            ],
            "failed_or_incomplete_queries": [],
            "query_completion": {
                "all_categories_complete": True,
                "all_tiles_covered": True,
                "completed_tile_category_queries": 6,
                "expected_tile_category_queries": 6,
            },
        }
        path.write_text(json.dumps(manifest), encoding="utf-8")

    def test_builder_rejects_cleaned_rows_from_a_different_collection_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_dir = root / "data"
            data_dir.mkdir()
            self._write_cleaned_data(data_dir)
            roads_path = data_dir / "cleaned_bengaluru_pedestrian_roads.csv"
            roads = pd.read_csv(roads_path)
            roads.loc[0, "source_query_hash"] = "hash-from-another-run"
            roads.to_csv(roads_path, index=False)

            manifest_path = root / "collection_manifest.json"
            self._manifest(manifest_path)
            with self.assertRaisesRegex(ValueError, "does not map to a successful tile/category query"):
                build_index(
                    data_directory=data_dir,
                    collection_manifest_path=manifest_path,
                    output_path=root / "context.sqlite",
                )

    def test_builder_creates_consistent_rtree_and_complete_route_coverage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_dir = root / "data"
            data_dir.mkdir()
            self._write_cleaned_data(data_dir)
            manifest_path = root / "collection_metadata.json"
            self._manifest(manifest_path)
            output = root / "bengaluru_context.sqlite"

            result = build_index(
                data_directory=data_dir,
                collection_manifest_path=manifest_path,
                output_path=output,
            )

            self.assertEqual(result["integrity_check"], "ok")
            self.assertEqual(result["feature_count"], 6)
            self.assertTrue(result["context_coverage_complete"])
            self.assertTrue(output.is_file())

            connection = sqlite3.connect(output)
            try:
                record_count = connection.execute("SELECT COUNT(*) FROM feature_records").fetchone()[0]
                rtree_count = connection.execute("SELECT COUNT(*) FROM feature_rtree").fetchone()[0]
                self.assertEqual(record_count, 6)
                self.assertEqual(rtree_count, 6)
                self.assertEqual(
                    connection.execute("PRAGMA integrity_check").fetchone()[0],
                    "ok",
                )
            finally:
                connection.close()

            route = {
                "type": "LineString",
                "coordinates": [[77.600, 12.970], [77.610, 12.970]],
            }
            context = query_local_osm_context(route, database_path=output)
            self.assertTrue(context["complete_coverage"])
            self.assertTrue(all(context["coverage_by_category"].values()))
            self.assertEqual(context["returned_element_count"], 4)
            self.assertTrue(context["geometry_handling"]["full_geometry_retained"])
            self.assertTrue(context["provenance"]["source_manifest_present"])



    def test_missing_building_dataset_keeps_route_context_scope_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_dir = root / "data"
            data_dir.mkdir()
            self._write_cleaned_data(data_dir)
            (data_dir / "cleaned_bengaluru_buildings.csv").unlink()
            manifest_path = root / "collection_manifest.json"
            self._manifest(manifest_path)

            result = build_index(
                data_directory=data_dir,
                collection_manifest_path=manifest_path,
                output_path=root / "context.sqlite",
                allow_incomplete_coverage=True,
            )

            self.assertFalse(result["data_collection_complete"])
            self.assertTrue(result["context_coverage_complete"])
            self.assertIn("cleaned_bengaluru_buildings.csv", result["missing_required_datasets"])
            self.assertEqual(result["missing_context_datasets"], [])

    def test_failed_establishment_query_does_not_break_core_route_context_coverage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_dir = root / "data"
            data_dir.mkdir()
            self._write_cleaned_data(data_dir)
            manifest_path = root / "collection_manifest.json"
            self._manifest(manifest_path)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["successful_queries"] = [
                item for item in manifest["successful_queries"]
                if item["category"] != "establishments"
            ]
            manifest["failed_or_incomplete_queries"] = [{
                "tile_id": "tile-1",
                "category": "establishments",
                "error": "Overpass timeout",
            }]
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            # The preprocessing stage emits an empty CSV for a category with
            # no successful tile queries. Do not retain stale rows from another run.
            establishments_path = data_dir / "cleaned_bengaluru_establishments.csv"
            pd.read_csv(establishments_path).iloc[0:0].to_csv(establishments_path, index=False)

            result = build_index(
                data_directory=data_dir,
                collection_manifest_path=manifest_path,
                output_path=root / "context.sqlite",
                allow_incomplete_coverage=True,
            )

            self.assertFalse(result["data_collection_complete"])
            self.assertTrue(result["context_coverage_complete"])
            context = query_local_osm_context(
                {
                    "type": "LineString",
                    "coordinates": [[77.600, 12.970], [77.610, 12.970]],
                },
                database_path=root / "context.sqlite",
            )
            self.assertTrue(context["complete_coverage"])

    def test_duplicate_tile_category_success_does_not_claim_full_collection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_dir = root / "data"
            data_dir.mkdir()
            self._write_cleaned_data(data_dir)
            manifest_path = root / "collection_manifest.json"
            self._manifest(manifest_path)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["successful_queries"].append(next(
                dict(item) for item in manifest["successful_queries"]
                if item["category"] == "buildings"
            ))
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            result = build_index(
                data_directory=data_dir,
                collection_manifest_path=manifest_path,
                output_path=root / "context.sqlite",
                allow_incomplete_coverage=True,
            )

            self.assertFalse(result["data_collection_complete"])
            self.assertTrue(result["context_coverage_complete"])

    def test_builder_refuses_missing_road_dataset_by_default(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_dir = root / "data"
            data_dir.mkdir()
            self._write_cleaned_data(data_dir)
            (data_dir / "cleaned_bengaluru_pedestrian_roads.csv").unlink()
            manifest_path = root / "collection_manifest.json"
            self._manifest(manifest_path)

            with self.assertRaisesRegex(FileNotFoundError, "Required Objective 1 cleaned OSM dataset"):
                build_index(
                    data_directory=data_dir,
                    collection_manifest_path=manifest_path,
                    output_path=root / "context.sqlite",
                )

    def test_builder_refuses_missing_required_tile_category_pair_even_without_failure_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_dir = root / "data"
            data_dir.mkdir()
            self._write_cleaned_data(data_dir)
            manifest_path = root / "collection_manifest.json"
            self._manifest(manifest_path)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["successful_queries"] = [
                item for item in manifest["successful_queries"]
                if not (
                    item["tile_id"] == "tile-1"
                    and item["category"] == "crossings"
                )
            ]
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "tile/category queries are missing or unresolved"):
                build_index(
                    data_directory=data_dir,
                    collection_manifest_path=manifest_path,
                    output_path=root / "context.sqlite",
                )

    def test_builder_rejects_invalid_core_geometry_rows_by_default(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_dir = root / "data"
            data_dir.mkdir()
            self._write_cleaned_data(data_dir)
            roads_path = data_dir / "cleaned_bengaluru_pedestrian_roads.csv"
            roads = pd.read_csv(roads_path)
            roads.loc[0, "geometry"] = "{not valid geojson"
            roads.to_csv(roads_path, index=False)

            manifest_path = root / "collection_manifest.json"
            self._manifest(manifest_path)
            with self.assertRaisesRegex(ValueError, "invalid rows were found"):
                build_index(
                    data_directory=data_dir,
                    collection_manifest_path=manifest_path,
                    output_path=root / "context.sqlite",
                )

    def test_allow_incomplete_coverage_marks_invalid_core_geometry_incomplete(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_dir = root / "data"
            data_dir.mkdir()
            self._write_cleaned_data(data_dir)
            roads_path = data_dir / "cleaned_bengaluru_pedestrian_roads.csv"
            roads = pd.read_csv(roads_path)
            roads.loc[0, "geometry"] = "{not valid geojson"
            roads.to_csv(roads_path, index=False)

            manifest_path = root / "collection_manifest.json"
            self._manifest(manifest_path)
            result = build_index(
                data_directory=data_dir,
                collection_manifest_path=manifest_path,
                output_path=root / "context.sqlite",
                allow_incomplete_coverage=True,
            )
            self.assertEqual(result["invalid_required_category_rows"], 1)
            self.assertFalse(result["context_coverage_complete"])
            context = query_local_osm_context(
                {
                    "type": "LineString",
                    "coordinates": [[77.600, 12.970], [77.610, 12.970]],
                },
                database_path=root / "context.sqlite",
            )
            self.assertFalse(context["complete_coverage"])
            self.assertIn(context["coverage_status"], {"incomplete", "unknown"})

    def test_builder_refuses_unresolved_required_queries_by_default(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_dir = root / "data"
            data_dir.mkdir()
            self._write_cleaned_data(data_dir)
            manifest_path = root / "collection_metadata.json"
            self._manifest(manifest_path)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["failed_or_incomplete_queries"] = [{
                "tile_id": "tile-1",
                "category": "crossings",
                "error": "Overpass timeout",
            }]
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "Unresolved required OSM"):
                build_index(
                    data_directory=data_dir,
                    collection_manifest_path=manifest_path,
                    output_path=root / "context.sqlite",
                )


    def test_builder_rejects_missing_query_outcome_even_without_error_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_dir = root / "data"
            data_dir.mkdir()
            self._write_cleaned_data(data_dir)
            manifest_path = root / "collection_metadata.json"
            self._manifest(manifest_path)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["successful_queries"] = [
                item for item in manifest["successful_queries"]
                if item["category"] != "crossings"
            ]
            # No failed query is recorded: missing outcomes must still fail closed.
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "missing or unresolved"):
                build_index(
                    data_directory=data_dir,
                    collection_manifest_path=manifest_path,
                    output_path=root / "context.sqlite",
                )

    def test_builder_can_explicitly_emit_incomplete_asset_without_claiming_complete_coverage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_dir = root / "data"
            data_dir.mkdir()
            self._write_cleaned_data(data_dir)
            manifest_path = root / "collection_metadata.json"
            self._manifest(manifest_path)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["failed_or_incomplete_queries"] = [{
                "tile_id": "tile-1",
                "category": "crossings",
                "error": "Overpass timeout",
            }]
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            result = build_index(
                data_directory=data_dir,
                collection_manifest_path=manifest_path,
                output_path=root / "context.sqlite",
                allow_incomplete_coverage=True,
            )
            self.assertFalse(result["context_coverage_complete"])
            context = query_local_osm_context(
                {
                    "type": "LineString",
                    "coordinates": [[77.600, 12.970], [77.610, 12.970]],
                },
                database_path=root / "context.sqlite",
            )
            self.assertFalse(context["complete_coverage"])
            self.assertFalse(context["coverage_by_category"]["crossings"])


if __name__ == "__main__":
    unittest.main()
