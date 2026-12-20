

class RouteEndpointRegressionTests(unittest.TestCase):
    def test_route_endpoint_completes_feature_scoring_and_explanation(self):
        from unittest.mock import AsyncMock
        from fastapi.testclient import TestClient
        from backend import main as backend_main

        ors_response = {
            "features": [
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [
                            [77.6000, 12.9700],
                            [77.6010, 12.9710],
                        ],
                    },
                    "properties": {
                        "summary": {
                            "distance": 1200.0,
                            "duration": 900.0,
                        },
                        "segments": [],
                    },
                }
            ]
        }
        osm_response = {
            "elements": [
                {
                    "type": "way",
                    "id": 100,
                    "nodes": [1, 2, 3],
                    "tags": {
                        "highway": "footway",
                        "surface": "asphalt",
                        "width": "4",
                        "sidewalk": "both",
                        "foot": "designated",
                        "lit": "yes",
                    },
                    "geometry": [
                        {"lon": 77.6000, "lat": 12.9700},
                        {"lon": 77.6005, "lat": 12.9705},
                    ],
                },
                {
                    "type": "way",
                    "id": 101,
                    "nodes": [2, 4, 5],
                    "tags": {
                        "highway": "footway",
                        "surface": "paving_stones",
                        "foot": "yes",
                    },
                    "geometry": [
                        {"lon": 77.6005, "lat": 12.9705},
                        {"lon": 77.6010, "lat": 12.9710},
                    ],
                },
                {
                    "type": "node",
                    "id": 102,
                    "lat": 12.9702,
                    "lon": 77.6002,
                    "tags": {"highway": "crossing"},
                },
                {
                    "type": "node",
                    "id": 103,
                    "lat": 12.9708,
                    "lon": 77.6008,
                    "tags": {"highway": "street_lamp"},
                },
            ]
        }
        prediction = {
            "safety_score": 72.5,
            "safety_class": "high",
            "confidence": 0.75,
            "probabilities": {"low": 0.1, "medium": 0.15, "high": 0.75},
        }

        with patch(
            "backend.main.get_walking_routes",
            new=AsyncMock(return_value=ors_response),
        ), patch(
            "backend.main.query_route_features",
            new=AsyncMock(return_value=osm_response),
        ), patch(
            "backend.main.predict_safety",
            return_value=prediction,
        ):
            with TestClient(backend_main.app) as client:
                response = client.post(
                    "/api/routes",
                    json={
                        "start": {"latitude": 12.9700, "longitude": 77.6000},
                        "destination": {"latitude": 12.9800, "longitude": 77.6100},
                        "start_name": "Start test location",
                        "destination_name": "Destination test location",
                    },
                )

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["route_count"], 1)
        self.assertEqual(body["routing_mode"], "online")
        self.assertEqual(body["routing_algorithm"], "ors_alternatives")
        self.assertEqual(body["origin"]["requested_name"], "Start test location")
        self.assertEqual(body["destination_name"], "Destination test location")
        self.assertEqual(body["recommended_route_id"], "route_1", body)
        route = body["routes"][0]
        self.assertEqual(route["osm_status"], "ok")
        self.assertEqual(route["osm_features"]["safety_prediction"]["safety_score"], prediction["safety_score"])
        self.assertEqual(route["osm_features"]["safety_prediction"]["safety_class"], prediction["safety_class"])
        self.assertEqual(
            route["osm_features"]["safety_prediction"]["aggregation"],
            "route_length_weighted_per_road_probabilities",
        )
        self.assertEqual(route["osm_features"]["ml_features"]["sidewalk_known"], 0.5)
        self.assertEqual(route["osm_features"]["ml_features"]["sidewalk_positive"], 0.5)
        self.assertEqual(route["osm_features"]["ml_features"]["width_score"], 0.75)
        self.assertEqual(body["recommendation"]["ground_truth_validated"], False)
        self.assertEqual(
            body["recommendation"]["score_semantics"],
            "pseudo_label_infrastructure_suitability",
        )
        self.assertNotIn("Safest", body["recommendation"]["title"])
        self.assertIn(
            "Dedicated pedestrian infrastructure is mapped along the route",