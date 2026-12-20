"""Tests that routing and contextual APIs report actual configured capabilities."""

import unittest
from fastapi.testclient import TestClient

from backend.main import app


class ModeAndContextEndpointTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_offline_mode_reports_missing_graph_without_silent_online_fallback(self):
        response = self.client.post(
            "/api/routes?mode=offline&algorithm=yen",
            json={
                "start": {"latitude": 12.97, "longitude": 77.60},
                "destination": {"latitude": 12.98, "longitude": 77.61},
            },
        )
        self.assertEqual(response.status_code, 409)
        detail = response.json()["detail"]
        self.assertEqual(detail["code"], "offline_graph_unavailable")
        self.assertIn("Yen/MPS", detail["message"])
        self.assertEqual(detail["available_modes"], ["online"])


    def test_routing_capabilities_report_missing_local_graph_and_available_algorithms(self):
        response = self.client.get("/api/routing/capabilities")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["online"]["available"])
        self.assertTrue(data["algorithms"]["yen"]["implemented"])
        self.assertTrue(data["algorithms"]["mps1999"]["implemented"])
        self.assertFalse(data["offline"]["available"])
        self.assertFalse(data["contextual_live_monitoring"]["available"])

    def test_routing_capabilities_include_local_context_asset_presence(self):
        response = self.client.get("/api/routing/capabilities")
        self.assertEqual(response.status_code, 200)
        local_context = response.json()["local_context_database"]
        self.assertFalse(local_context["asset_present"])
        self.assertIn("route enrichment only", local_context["role"])

    def test_context_assessment_reports_no_camera_evidence(self):
        response = self.client.post(
            "/api/context/routes/route-123/assessment",
            json={
                "route_geometry": {
                    "type": "LineString",
                    "coordinates": [[77.60, 12.97], [77.61, 12.98]],
                }
            },
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["route_id"], "route-123")
        self.assertEqual(data["camera_coverage"]["verified_camera_count"], 0)
        self.assertEqual(data["camera_coverage"]["status"], "not_configured")
        self.assertFalse(data["monitoring"]["can_start"])
        self.assertIsNone(data["safety_score"])
        self.assertEqual(data["data_sufficiency"], "insufficient")

    def test_context_monitoring_does_not_claim_live_cctv(self):
        response = self.client.post(
            "/api/context/routes/route-123/monitoring",
            json={"route_geometry": {"type": "LineString", "coordinates": [[77.60, 12.97], [77.61, 12.98]]}},
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "authorised_camera_source_unavailable")

    def test_demo_config_reports_unavailable_without_local_clip_and_model(self):
        response = self.client.get("/api/context/demo/config")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["available"])
        self.assertEqual(data["status"], "not_configured")
        self.assertIsNotNone(data["unavailable_reason"])

    def test_demo_processing_is_not_started_without_assets(self):
        response = self.client.post("/api/context/demo/monitoring")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "local_demo_source_unavailable")


if __name__ == "__main__":
    unittest.main()
