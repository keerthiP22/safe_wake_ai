"""Tests for the provenance-aware PBF-to-GraphML command."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from backend.build_offline_graph_from_pbf import (
    _resolve_collection_date,
    build_graph_from_pbf,
    read_pbf_replication_timestamp,
)


class PbfTimestampTests(unittest.TestCase):
    @patch("backend.build_offline_graph_from_pbf.subprocess.run")
    def test_reads_replication_timestamp_from_pbf_header(self, run):
        run.return_value = subprocess.CompletedProcess(
            args=["osmium"], returncode=0, stdout="2026-12-01T20:58:13Z\n", stderr=""
        )
        timestamp = read_pbf_replication_timestamp("/usr/bin/osmium", Path("region.osm.pbf"))
        self.assertEqual(timestamp, "2026-12-01T20:58:13+00:00")
        self.assertEqual(
            run.call_args.args[0][1:],
            ["fileinfo", "--get=header.option.osmosis_replication_timestamp", "region.osm.pbf"],
        )

    def test_does_not_infer_collection_date_from_filename_or_object_timestamp(self):
        with self.assertRaisesRegex(ValueError, "PBF header has no replication timestamp"):
            _resolve_collection_date(None, None)

    def test_uses_verified_replication_header_date(self):
        self.assertEqual(
            _resolve_collection_date(None, "2026-12-01T20:58:13+00:00"),
            ("2026-12-01", "pbf_replication_header"),
        )

    def test_rejects_conflicting_explicit_collection_date(self):
        with self.assertRaisesRegex(ValueError, "conflicts with the PBF replication timestamp"):
            _resolve_collection_date("2026-12-02", "2026-12-01T20:58:13+00:00")


class PbfBuildPipelineTests(unittest.TestCase):
    def test_filters_highway_ways_keeps_referenced_nodes_and_records_original_pbf(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_pbf = root / "bengaluru_bbox_test.osm.pbf"
            output_graph = root / "bengaluru_walk_candidate.graphml"
            source_pbf.write_bytes(b"local pbf fixture")
            source_digest = hashlib.sha256(source_pbf.read_bytes()).hexdigest()
            commands: list[list[str]] = []

            def fake_run(command, **kwargs):
                commands.append(list(command))
                if command[1] == "fileinfo":
                    return subprocess.CompletedProcess(command, 1, "", "header field absent")
                if command[1] == "--version":
                    return subprocess.CompletedProcess(command, 0, "osmium 1.19.1\n", "")
                if command[1] == "tags-filter":
                    filtered = Path(command[command.index("-o") + 1])
                    filtered.write_bytes(b"filtered pbf")
                elif command[1] == "cat":
                    xml = Path(command[command.index("-o") + 1])
                    xml.write_text("<osm version='0.6'></osm>\n", encoding="utf-8")
                return subprocess.CompletedProcess(command, 0, "", "")

            def fake_build_graph(input_xml, graph_path, **kwargs):
                self.assertTrue(input_xml.is_file())
                graph_path.write_bytes(b"graphml fixture")
                digest = hashlib.sha256(graph_path.read_bytes()).hexdigest()
                sidecar = graph_path.with_suffix(graph_path.suffix + ".provenance.json")
                sidecar.write_text(json.dumps({
                    "source_file_name": input_xml.name,
                    "source_file_sha256": hashlib.sha256(input_xml.read_bytes()).hexdigest(),
                    "source_file_size_bytes": input_xml.stat().st_size,
                    "source_url": kwargs["source_url"],
                    "source_url_status": "not_recorded",
                    "source_description": "temporary XML",
                    "collection_date": kwargs["collection_date"],
                    "collection_date_source": "explicit_user_supplied",
                    "graph_file_sha256": digest,
                    "graph_file_size_bytes": graph_path.stat().st_size,
                }), encoding="utf-8")
                return {"graph_path": str(graph_path)}

            with (
                patch("backend.build_offline_graph_from_pbf.shutil.which", return_value="/usr/bin/osmium"),
                patch("backend.build_offline_graph_from_pbf.subprocess.run", side_effect=fake_run),
                patch("backend.build_offline_graph_from_pbf.build_graph", side_effect=fake_build_graph) as build,
            ):
                result = build_graph_from_pbf(
                    source_pbf,
                    output_graph,
                    source_url=None,
                    collection_date="2026-12-01",
                    required_points=[(13.287571, 77.596896), (12.971600, 77.594600)],
                )

            self.assertEqual(build.call_count, 1)
            self.assertEqual(result["source_pbf_sha256"], source_digest)
            self.assertEqual(result["collection_date_source"], "explicit_user_supplied")
            tags_command = next(command for command in commands if command[1] == "tags-filter")
            self.assertIn("w/highway", tags_command)
            self.assertNotIn("-R", tags_command)
            cat_command = next(command for command in commands if command[1] == "cat")
            self.assertIn("osm", cat_command)
            self.assertIn(str(source_pbf), tags_command)

            provenance_path = output_graph.with_suffix(output_graph.suffix + ".provenance.json")
            provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
            self.assertEqual(provenance["source_file_sha256"], source_digest)
            self.assertEqual(provenance["source_file_name"], source_pbf.name)
            self.assertEqual(provenance["input_format"], "OSM PBF")
            self.assertEqual(provenance["source_url_status"], "not_recorded")
            self.assertIn("osmium", provenance["conversion"]["tool"].lower())
            self.assertEqual(
                provenance["conversion"]["pipeline"],
                [
                    "osmium tags-filter w/highway (referenced nodes retained)",
                    "osmium cat -f osm",
                    "OSMnx graph_from_xml",
                ],
            )


if __name__ == "__main__":
    unittest.main()
