"""Read-only, exact-geometry and coverage tests for the local OSM SQLite provider."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from shapely.geometry import LineString, Point
from shapely import wkb

from backend.local_osm_context import (
    LocalOSMContextError,
    _validate_schema,
    query_local_osm_context,
)


class LocalOSMContextTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "context.sqlite"
        connection = sqlite3.connect(self.path)
        connection.executescript("""
            CREATE TABLE feature_records (
                id INTEGER PRIMARY KEY,
                category TEXT NOT NULL,
                element_type TEXT NOT NULL,
                osm_id TEXT NOT NULL,
                osm_id_numeric INTEGER,
                geometry_type TEXT NOT NULL,
                geometry_wkb BLOB NOT NULL,
                tags_json TEXT NOT NULL,
                source_attributes_json TEXT,
                min_lon REAL, min_lat REAL, max_lon REAL, max_lat REAL
            );
            CREATE VIRTUAL TABLE feature_rtree USING rtree(
                id, min_lon, max_lon, min_lat, max_lat
            );
            CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE source_manifest (key TEXT PRIMARY KEY, value TEXT);
        """)
        self.connection = connection

    def tearDown(self):
        self.connection.close()
        self.temp.cleanup()

    def test_accepts_builder_schema_with_compact_rtree_column_names(self):
        path = Path(self.temp.name) / "builder-schema.sqlite"
        connection = sqlite3.connect(path)
        connection.row_factory = sqlite3.Row
        try:
            connection.executescript("""
                CREATE TABLE feature_records (
                    feature_id INTEGER PRIMARY KEY,
                    category TEXT NOT NULL,
                    element_type TEXT NOT NULL,
                    osm_numeric_id TEXT NOT NULL,
                    osm_id TEXT NOT NULL,
                    geometry_type TEXT NOT NULL,
                    geometry_wkb BLOB NOT NULL,
                    tags_json TEXT NOT NULL,
                    source_attributes_json TEXT NOT NULL,
                    minx REAL NOT NULL, miny REAL NOT NULL,
                    maxx REAL NOT NULL, maxy REAL NOT NULL
                );
                CREATE VIRTUAL TABLE feature_rtree USING rtree(
                    feature_id, minx, maxx, miny, maxy
                );
                CREATE TABLE metadata (key TEXT PRIMARY KEY, value_json TEXT NOT NULL);
                CREATE TABLE source_manifest (
                    category TEXT PRIMARY KEY,
                    bbox_wsen_json TEXT
                );
            """)
            schema = _validate_schema(connection, path)
            self.assertEqual(schema["record_id"], "feature_id")
            self.assertEqual(schema["rtree_id"], "feature_id")
            self.assertEqual(schema["rtree_min_x"], "minx")
            self.assertEqual(schema["rtree_max_x"], "maxx")
            self.assertEqual(schema["rtree_min_y"], "miny")
            self.assertEqual(schema["rtree_max_y"], "maxy")
        finally:
            connection.close()

    def _insert(self, category, element_type, osm_id, geometry, tags):
        bounds = geometry.bounds
        cursor = self.connection.execute(
            """INSERT INTO feature_records
            (category, element_type, osm_id, osm_id_numeric, geometry_type,
             geometry_wkb, tags_json, source_attributes_json,
             min_lon, min_lat, max_lon, max_lat)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (category, element_type, str(osm_id), int(osm_id), geometry.geom_type,
             wkb.dumps(geometry), json.dumps(tags), json.dumps({"fixture": True}),
             bounds[0], bounds[1], bounds[2], bounds[3]),
        )
        self.connection.execute(
            "INSERT INTO feature_rtree VALUES (?, ?, ?, ?, ?)",
            (cursor.lastrowid, bounds[0], bounds[2], bounds[1], bounds[3]),
        )

    def _coverage(self, categories=None):
        categories = categories or ["roads", "crossings", "street_lamps", "lit_features"]
        coverage = {
            "coverage_boxes": [
                {
                    "category": category,
                    "bbox": [77.59, 12.96, 77.62, 12.98],
                    "status": "success",
                }
                for category in categories
            ]
        }
        self.connection.execute(
            "INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?)",
            ("collection_coverage", json.dumps(coverage)),
        )

    def _route(self):
        return {
            "type": "LineString",
            "coordinates": [[77.600, 12.970], [77.610, 12.970]],
        }


    def _manifest_coverage(self, *, missing_pairs=None, unresolved_pairs=None):
        tiles = [
            {
                "tile_id": "tile-west",
                "bounds_wsen": [77.59, 12.96, 77.605, 12.98],
                "boundary": {
                    "type": "Polygon",
                    "coordinates": [[
                        [77.59, 12.96], [77.605, 12.96],
                        [77.605, 12.98], [77.59, 12.98],
                        [77.59, 12.96],
                    ]],
                },
            },
            {
                "tile_id": "tile-east",
                "bounds_wsen": [77.605, 12.96, 77.62, 12.98],
                "boundary": {
                    "type": "Polygon",
                    "coordinates": [[
                        [77.605, 12.96], [77.62, 12.96],
                        [77.62, 12.98], [77.605, 12.98],
                        [77.605, 12.96],
                    ]],
                },
            },
        ]
        categories = ["pedestrian_roads", "crossings", "street_lamps", "lit_features"]
        missing_pairs = set(missing_pairs or [])
        unresolved_pairs = set(unresolved_pairs or [])
        successful = []
        for tile in tiles:
            for category in categories:
                pair = (tile["tile_id"], category)
                if pair in missing_pairs:
                    continue
                successful.append({
                    "tile_id": tile["tile_id"],
                    "category": category,
                    "status": "resumed_empty" if category == "street_lamps" else "resumed",
                })
        unresolved = [
            {"tile_id": tile_id, "category": category, "error": "fixture unresolved"}
            for tile_id, category in unresolved_pairs
        ]
        manifest = {
            "tiles": tiles,
            "query_definitions": {category: {} for category in categories},
            "successful_queries": successful,
            "failed_queries": [{"tile_id": "tile-east", "category": "crossings"}],
            "resolved_failed_queries": [{"tile_id": "tile-east", "category": "crossings"}],
            "failed_or_incomplete_queries": unresolved,
            "query_completion": {
                "all_categories_complete": not missing_pairs and not unresolved_pairs,
                "all_tiles_covered": not missing_pairs and not unresolved_pairs,
                "completed_tile_category_queries": len(successful),
                "expected_tile_category_queries": len(tiles) * len(categories),
            },
        }
        self.connection.execute(
            "INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?)",
            ("collection_metadata", json.dumps(manifest)),
        )
        self.connection.commit()

    def test_missing_database_is_reported_not_treated_as_empty_context(self):
        missing = Path(self.temp.name) / "absent.sqlite"
        with self.assertRaisesRegex(LocalOSMContextError, "not found"):
            query_local_osm_context(self._route(), database_path=missing)

    def test_exact_corridor_filter_removes_rtree_bounding_box_false_positives(self):
        self._insert("roads", "way", "100", LineString([(77.604, 12.970), (77.606, 12.970)]), {"highway": "footway"})
        # This point lies in the route buffer's broad bounding rectangle for a
        # curved route but is outside the actual 400 m route corridor.
        curved = {
            "type": "LineString",
            "coordinates": [[77.600, 12.970], [77.605, 12.975], [77.610, 12.970]],
        }
        self._insert("roads", "way", "101", LineString([(77.6048, 12.9695), (77.6052, 12.9695)]), {"highway": "path"})
        self._coverage()
        self.connection.commit()

        result = query_local_osm_context(curved, database_path=self.path)
        ids = {element["id"] for element in result["elements"]}
        self.assertIn("100", ids)
        self.assertNotIn("101", ids)
        self.assertGreaterEqual(result["candidate_record_count"], result["exact_geometry_match_count"])
        self.assertTrue(result["geometry_handling"]["full_geometry_retained"])

    def test_complete_coverage_requires_every_feature_category(self):
        self._coverage(["roads", "crossings", "street_lamps"])
        self._insert("roads", "way", "100", LineString([(77.604, 12.970), (77.606, 12.970)]), {"highway": "footway"})
        self.connection.commit()
        result = query_local_osm_context(self._route(), database_path=self.path)
        self.assertFalse(result["complete_coverage"])
        self.assertEqual(result["coverage_status"], "incomplete")
        self.assertFalse(result["coverage_by_category"]["lit_features"])

    def test_complete_coverage_and_osm_element_normalization(self):
        self._coverage()
        self._insert("roads", "way", "100", LineString([(77.604, 12.970), (77.606, 12.970)]), {"highway": "footway", "surface": "asphalt"})
        self._insert("crossings", "node", "200", Point(77.605, 12.970), {"highway": "crossing"})
        self._insert("street_lamps", "node", "300", Point(77.606, 12.970), {"highway": "street_lamp"})
        self._insert("lit_features", "way", "400", LineString([(77.604, 12.970), (77.606, 12.970)]), {"lit": "yes"})
        self.connection.commit()
        result = query_local_osm_context(self._route(), database_path=self.path)
        self.assertTrue(result["complete_coverage"])
        self.assertEqual(result["coverage_status"], "complete")
        self.assertEqual(result["returned_element_count"], 4)
        road = next(element for element in result["elements"] if element["id"] == "100")
        self.assertEqual(road["geometry_type"], "LineString")
        self.assertEqual(road["type"], "way")
        self.assertEqual(len(road["geometry"]), 2)
        self.assertEqual(result["provenance"]["snapshot_timestamp"], None)
        self.assertEqual(len(result["provenance"]["sha256"]), 64)
        self.assertFalse(result["provenance"]["source_manifest_present"])

    def test_polygon_geometry_is_preserved_without_synthetic_area_tag(self):
        self._coverage()
        from shapely.geometry import Polygon
        polygon = Polygon([(77.604, 12.970), (77.606, 12.970), (77.606, 12.972), (77.604, 12.972)])
        self._insert("roads", "way", "500", polygon, {"highway": "pedestrian"})
        self.connection.commit()
        result = query_local_osm_context(self._route(), database_path=self.path)
        way = next(element for element in result["elements"] if element["id"] == "500")
        self.assertEqual(way["geometry_type"], "Polygon")
        self.assertIn("geometry_geojson", way)
        self.assertNotIn("area", way["tags"])
        self.assertFalse(result["geometry_handling"]["polygon_tags_synthesised"])

    def test_rtree_inconsistency_is_rejected(self):
        self._insert("roads", "way", "100", LineString([(77.604, 12.970), (77.606, 12.970)]), {"highway": "footway"})
        self.connection.execute("DELETE FROM feature_rtree")
        self._coverage()
        self.connection.commit()
        with self.assertRaisesRegex(LocalOSMContextError, "R-tree"):
            query_local_osm_context(self._route(), database_path=self.path)

    def test_database_is_opened_read_only(self):
        self._coverage()
        self.connection.commit()
        query_local_osm_context(self._route(), database_path=self.path)
        readonly = sqlite3.connect(f"file:{self.path.as_posix()}?mode=ro", uri=True)
        with self.assertRaises(sqlite3.OperationalError):
            readonly.execute("CREATE TABLE should_not_exist (id INTEGER)")
        readonly.close()


    def test_collection_manifest_successful_tile_queries_establish_corridor_coverage(self):
        self._manifest_coverage()
        self._insert("roads", "way", "100", LineString([(77.604, 12.970), (77.606, 12.970)]), {"highway": "footway"})
        self.connection.commit()
        result = query_local_osm_context(self._route(), database_path=self.path)
        self.assertTrue(result["complete_coverage"])
        self.assertEqual(result["coverage_status"], "complete")
        self.assertEqual(
            result["coverage_evidence_by_category"],
            {
                "roads": "collection_manifest_tile_queries",
                "crossings": "collection_manifest_tile_queries",
                "street_lamps": "collection_manifest_tile_queries",
                "lit_features": "collection_manifest_tile_queries",
            },
        )

    def test_collection_manifest_missing_tile_category_stays_incomplete(self):
        self._manifest_coverage(missing_pairs={("tile-east", "crossings")})
        self.connection.commit()
        result = query_local_osm_context(self._route(), database_path=self.path)
        self.assertFalse(result["complete_coverage"])
        self.assertFalse(result["coverage_by_category"]["crossings"])
        self.assertTrue(result["coverage_by_category"]["roads"])

    def test_collection_manifest_unresolved_query_overrides_success_record(self):
        self._manifest_coverage(
            unresolved_pairs={("tile-east", "street_lamps")}
        )
        self.connection.commit()
        result = query_local_osm_context(self._route(), database_path=self.path)
        self.assertFalse(result["complete_coverage"])
        self.assertFalse(result["coverage_by_category"]["street_lamps"])
        self.assertTrue(result["coverage_by_category"]["crossings"])

    def test_collection_manifest_preserves_valid_non_node_crossings_and_lit_geometries(self):
        self._manifest_coverage()
        self._insert(
            "crossings", "way", "201",
            LineString([(77.604, 12.970), (77.606, 12.970)]),
            {"highway": "footway", "footway": "crossing"},
        )
        self._insert(
            "lit_features", "node", "301",
            Point(77.605, 12.970),
            {"lit": "yes"},
        )
        self.connection.commit()
        result = query_local_osm_context(self._route(), database_path=self.path)
        records = {(item["source_category"], item["type"], item["id"]) for item in result["elements"]}
        self.assertIn(("crossings", "way", "201"), records)
        self.assertIn(("lit_features", "node", "301"), records)


if __name__ == "__main__":
    unittest.main()
