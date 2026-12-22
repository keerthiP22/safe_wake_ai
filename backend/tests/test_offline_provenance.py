"""Checksum and provenance-sidecar validation tests for offline GraphML."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from backend.offline_osm_service import (
    OfflineGraphUnavailable,
    _load_graph_provenance,
)


class OfflineGraphProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.graph_path = Path(self.temp.name) / "bengaluru_walk.graphml"
        self.graph_bytes = b"synthetic graphml fixture"
        self.graph_path.write_bytes(self.graph_bytes)
        self.digest = hashlib.sha256(self.graph_bytes).hexdigest()

    def tearDown(self):
        self.temp.cleanup()

    def _payload(self):
        return {
            "graph_file_sha256": self.digest,
            "graph_file_size_bytes": len(self.graph_bytes),
            "source_file_sha256": "a" * 64,
            "source_url": "https://download.example.org/bengaluru.osm",
            "collection_date": "2026-12-12",
        }

    def _write_sidecar(self, payload):
        sidecar = Path(str(self.graph_path) + ".provenance.json")
        sidecar.write_text(json.dumps(payload), encoding="utf-8")
        return sidecar

    def test_valid_sidecar_is_verified_and_merged_with_embedded_data(self):
        sidecar = self._write_sidecar(self._payload())
        result = _load_graph_provenance(
            self.graph_path,
            self.digest,
            json.dumps({"builder": "backend.build_offline_graph"}),
        )
        self.assertEqual(result["integrity_status"], "verified")
        self.assertEqual(result["builder"], "backend.build_offline_graph")
        self.assertEqual(result["source_url"], "https://download.example.org/bengaluru.osm")
        self.assertEqual(result["provenance_sidecar"], str(sidecar))

    def test_checksum_mismatch_rejects_graph_and_sidecar_pair(self):
        payload = self._payload()
        payload["graph_file_sha256"] = "0" * 64
        self._write_sidecar(payload)
        with self.assertRaisesRegex(OfflineGraphUnavailable, "checksum"):
            _load_graph_provenance(self.graph_path, self.digest)

    def test_file_size_mismatch_rejects_sidecar(self):
        payload = self._payload()
        payload["graph_file_size_bytes"] += 1
        self._write_sidecar(payload)
        with self.assertRaisesRegex(OfflineGraphUnavailable, "file size"):
            _load_graph_provenance(self.graph_path, self.digest)

    def test_invalid_source_hash_is_rejected(self):
        payload = self._payload()
        payload["source_file_sha256"] = "not-a-hash"
        self._write_sidecar(payload)
        with self.assertRaisesRegex(OfflineGraphUnavailable, "source-file SHA-256"):
            _load_graph_provenance(self.graph_path, self.digest)

    def test_checksum_verified_graph_allows_explicitly_unrecorded_source_url(self):
        payload = self._payload()
        payload.pop("source_url")
        payload["source_url_status"] = "not_recorded"
        payload["source_description"] = (
            "Locally supplied OSM XML extract; original download URL was not recorded."
        )
        self._write_sidecar(payload)
        result = _load_graph_provenance(self.graph_path, self.digest)
        self.assertEqual(result["integrity_status"], "checksum_verified_source_url_unrecorded")
        self.assertIsNone(result["source_url"])

    def test_unrecorded_source_url_requires_explicit_description(self):
        payload = self._payload()
        payload.pop("source_url")
        payload["source_url_status"] = "not_recorded"
        self._write_sidecar(payload)
        with self.assertRaisesRegex(OfflineGraphUnavailable, "source URL or explicitly state"):
            _load_graph_provenance(self.graph_path, self.digest)

    def test_missing_sidecar_keeps_legacy_graph_but_marks_it_unverified(self):
        result = _load_graph_provenance(self.graph_path, self.digest)
        self.assertEqual(result["integrity_status"], "legacy_unverified")
        self.assertIsNone(result["provenance_sidecar"])


if __name__ == "__main__":
    unittest.main()
