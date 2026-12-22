"""Tests that routing and contextual APIs report actual configured capabilities."""

import unittest
from unittest.mock import patch

import networkx as nx
from shapely.geometry import LineString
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


    def test_offline_route_uses_local_context_and_per_road_scoring_without_network(self):
        graph = nx.MultiDiGraph(crs="EPSG:4326")
        graph.add_node("start", x=77.6000, y=12.9700)
        graph.add_node("end", x=77.6010, y=12.9710)
        graph.add_edge(
            "start",
            "end",
            key="walk",
            highway="footway",
            length=145.0,
            geometry=LineString([(77.6000, 12.9700), (77.6010, 12.9710)]),
        )
        local_osm = {
            "elements": [
                {
                    "type": "way",
                    "id": "9001",
                    "tags": {
                        "highway": "footway",
                        "surface": "asphalt",
                        "foot": "designated",
                        "width": "3",
                        "sidewalk": "both",
                        "lit": "yes",
                    },
                    "geometry": [
                        {"lon": 77.6000, "lat": 12.9700},
                        {"lon": 77.6010, "lat": 12.9710},
                    ],
                },
            ]
        }
        local_context = {
            "status": "complete",
            "coverage_status": "complete",
            "complete_coverage": True,
            "coverage_by_category": {
                "roads": True,
                "crossings": True,
                "street_lamps": True,
                "lit_features": True,
            },
            "returned_element_count": 1,
            "provenance": {"provider": "local_sqlite"},
            "overpass_data": local_osm,
        }
        prediction = {
            "safety_score": 70.0,
            "score_label": "Infrastructure suitability index",
            "score_semantics": "pseudo_label_infrastructure_suitability",
            "ground_truth_validated": False,
            "safety_class": "high",
            "confidence": 0.7,
            "probabilities": {"low": 0.1, "medium": 0.2, "high": 0.7},
        }

        with (
            patch("backend.main.load_offline_graph", return_value=graph),
            patch("backend.main.query_local_osm_context", return_value=local_context),
            patch("backend.main.predict_safety", return_value=prediction) as predict,
        ):
            response = self.client.post(
                "/api/routes?mode=offline&algorithm=yen&k=1",
                json={
                    "start": {"latitude": 12.9700, "longitude": 77.6000},
                    "destination": {"latitude": 12.9710, "longitude": 77.6010},
                },
            )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["x-request-id"], response.json()["request_id"])
        self.assertTrue(response.json()["request_id"])
        route = response.json()["routes"][0]
        self.assertEqual(route["osm_data_source"], "local_sqlite")
        self.assertEqual(route["osm_status"], "ok")
        self.assertEqual(route["infrastructure_suitability"]["status"], "available")
        self.assertEqual(route["infrastructure_suitability"]["score"], 70.0)
        self.assertEqual(
            route["osm_features"]["feature_contract"]["aggregation"],
            "route_length_weighted_per_road_probabilities",
        )
        self.assertEqual(route["local_context"]["provenance"]["provider"], "local_sqlite")
        predict.assert_called_once()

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
