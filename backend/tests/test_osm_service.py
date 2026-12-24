"""Unit tests for nearby OSM search and route feature extraction."""

import unittest
from unittest.mock import patch

import httpx

from backend import osm_service


class _FakeResponse:
    def __init__(self, payload=None, status_code=200):
        self._payload = payload or {"elements": []}
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            request = httpx.Request("POST", "https://overpass.example/api/interpreter")
            response = httpx.Response(self.status_code, request=request)
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}",
                request=request,
                response=response,
            )

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, responses, calls):
        self.responses = responses
        self.calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class NearbySearchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        osm_service._NEARBY_CACHE.clear()

    async def test_invalid_coordinates_are_rejected_before_network_call(self):
        with patch("backend.osm_service.httpx.AsyncClient") as client:
            with self.assertRaises(osm_service.OSMError):
                await osm_service.search_nearby_places(91, 77.6)
            client.assert_not_called()

    async def test_invalid_radius_is_rejected(self):
        with self.assertRaises(osm_service.OSMError):
            await osm_service.search_nearby_places(12.97, 77.6, radius_m=100)

    async def test_normalizes_and_sorts_named_places(self):
        payload = {
            "elements": [
                {
                    "type": "way",
                    "id": 2,
                    "center": {"lat": 12.9710, "lon": 77.6010},
                    "tags": {"name": "Far Clinic", "amenity": "clinic"},
                },
                {
                    "type": "node",
                    "id": 1,
                    "lat": 12.9701,
                    "lon": 77.6001,
                    "tags": {"name": "City Hospital", "amenity": "hospital"},
                },
                {
                    "type": "node",
                    "id": 3,
                    "lat": 12.9702,
                    "lon": 77.6002,
                    "tags": {"amenity": "hospital"},
                },
                {
                    "type": "node",
                    "id": 4,
                    "tags": {"name": "No coordinates", "amenity": "hospital"},
                },
                {
                    "type": "node",
                    "id": 1,
                    "lat": 12.9701,
                    "lon": 77.6001,
                    "tags": {"name": "Duplicate", "amenity": "hospital"},
                },
            ]
        }
        calls = []
        fake_client = _FakeClient([_FakeResponse(payload)], calls)

        with patch("backend.osm_service.httpx.AsyncClient", return_value=fake_client):
            results = await osm_service.search_nearby_places(
                12.97, 77.6, radius_m=1500, limit=20
            )

        self.assertEqual([item["place_name"] for item in results], ["City Hospital", "Far Clinic"])
        self.assertEqual(results[0]["category"], "amenity")
        self.assertEqual(results[0]["type"], "hospital")
        self.assertGreaterEqual(results[0]["distance_m"], 0)
        self.assertEqual(len(calls), 1)

    async def test_provider_fallback_is_used_after_http_error(self):
        payload = {
            "elements": [
                {
                    "type": "node",
                    "id": 9,
                    "lat": 12.971,
                    "lon": 77.601,
                    "tags": {"name": "Central Pharmacy", "amenity": "pharmacy"},
                }
            ]
        }
        calls = []
        fake_client = _FakeClient(
            [_FakeResponse(status_code=503), _FakeResponse(payload)],
            calls,
        )

        with patch("backend.osm_service.httpx.AsyncClient", return_value=fake_client):
            results = await osm_service.search_nearby_places(
                12.97, 77.6, radius_m=1500, limit=20
            )

        self.assertEqual(len(calls), 2)
        self.assertEqual(results[0]["place_name"], "Central Pharmacy")
        self.assertIn("overpass.kumi.systems", calls[1][0])

    async def test_successful_results_are_cached(self):
        payload = {
            "elements": [
                {
                    "type": "node",
                    "id": 11,
                    "lat": 12.971,
                    "lon": 77.601,
                    "tags": {"name": "Test Bank", "amenity": "bank"},
                }
            ]
        }
        calls = []
        fake_client = _FakeClient([_FakeResponse(payload)], calls)

        with patch("backend.osm_service.httpx.AsyncClient", return_value=fake_client):
            first = await osm_service.search_nearby_places(12.97, 77.6)
            second = await osm_service.search_nearby_places(12.97, 77.6)

        self.assertEqual(first, second)
        self.assertEqual(len(calls), 1)


    async def test_assistance_category_filter_happens_before_result_limit(self):
        payload = {
            "elements": [
                {
                    "type": "node",
                    "id": 101,
                    "lat": 12.97001,
                    "lon": 77.60001,
                    "tags": {"name": "Nearby Cafe", "amenity": "cafe"},
                },
                {
                    "type": "node",
                    "id": 102,
                    "lat": 12.97100,
                    "lon": 77.60100,
                    "tags": {"name": "Central Hospital", "amenity": "hospital"},
                },
                {
                    "type": "node",
                    "id": 103,
                    "lat": 12.97002,
                    "lon": 77.60002,
                    "tags": {"name": "Roadside Shop", "shop": "convenience"},
                },
            ]
        }
        calls = []
        fake_client = _FakeClient([_FakeResponse(payload)], calls)

        with patch("backend.osm_service.httpx.AsyncClient", return_value=fake_client):
            results = await osm_service.search_nearby_places(
                12.97, 77.6, radius_m=1500, limit=1, category="hospital"
            )

        self.assertEqual([item["place_name"] for item in results], ["Central Hospital"])
        self.assertEqual(results[0]["assistance_category"], "hospital")
        query = calls[0][1]["data"]["data"]
        self.assertIn('["amenity"="hospital"]', query)
        self.assertNotIn('["amenity"="cafe"]', query)

    async def test_assistance_categories_match_supported_osm_tag_variants(self):
        cases = [
            ("police", {"amenity": "police"}, "Police Station"),
            ("hospital", {"healthcare": "clinic"}, "Community Clinic"),
            ("hospital", {"amenity": "doctors"}, "Medical Practice"),
            ("pharmacy", {"healthcare": "pharmacy"}, "Health Pharmacy"),
            ("transport", {"public_transport": "platform"}, "Bus Platform"),
            ("transport", {"highway": "bus_stop"}, "Named Bus Stop"),
            ("transport", {"railway": "tram_stop"}, "Tram Stop"),
        ]
        for index, (category, tag, name) in enumerate(cases, start=201):
            with self.subTest(category=category, tag=tag):
                osm_service._NEARBY_CACHE.clear()
                payload = {
                    "elements": [{
                        "type": "node",
                        "id": index,
                        "lat": 12.971,
                        "lon": 77.601,
                        "tags": {"name": name, **tag},
                    }]
                }
                fake_client = _FakeClient([_FakeResponse(payload)], [])
                with patch("backend.osm_service.httpx.AsyncClient", return_value=fake_client):
                    result = await osm_service.search_nearby_places(
                        12.97, 77.6, category=category
                    )
                self.assertEqual(len(result), 1)
                self.assertEqual(result[0]["assistance_category"], category)

    async def test_assistance_search_includes_english_only_named_places(self):
        payload = {
            "elements": [{
                "type": "node",
                "id": 250,
                "lat": 12.971,
                "lon": 77.601,
                "tags": {"name:en": "Central Police Station", "amenity": "police"},
            }]
        }
        calls = []
        fake_client = _FakeClient([_FakeResponse(payload)], calls)

        with patch("backend.osm_service.httpx.AsyncClient", return_value=fake_client):
            results = await osm_service.search_nearby_places(
                12.97, 77.6, category="police"
            )

        self.assertEqual(results[0]["place_name"], "Central Police Station")
        query = calls[0][1]["data"]["data"]
        self.assertIn('["amenity"="police"]', query)
        self.assertNotIn('["name"]', query)

    async def test_invalid_assistance_category_is_rejected_before_network_call(self):
        with patch("backend.osm_service.httpx.AsyncClient") as client:
            with self.assertRaisesRegex(osm_service.OSMError, "Unsupported assistance category"):
                await osm_service.search_nearby_places(
                    12.97, 77.6, category="restaurants"
                )
            client.assert_not_called()

    async def test_assistance_category_is_part_of_cache_key(self):
        hospital_payload = {
            "elements": [{
                "type": "node",
                "id": 301,
                "lat": 12.971,
                "lon": 77.601,
                "tags": {"name": "Central Hospital", "amenity": "hospital"},
            }]
        }
        pharmacy_payload = {
            "elements": [{
                "type": "node",
                "id": 302,
                "lat": 12.971,
                "lon": 77.601,
                "tags": {"name": "Central Pharmacy", "amenity": "pharmacy"},
            }]
        }
        calls = []
        fake_client = _FakeClient(
            [_FakeResponse(hospital_payload), _FakeResponse(pharmacy_payload)],
            calls,
        )

        with patch("backend.osm_service.httpx.AsyncClient", return_value=fake_client):
            hospitals = await osm_service.search_nearby_places(
                12.97, 77.6, category="hospital"
            )
            pharmacies = await osm_service.search_nearby_places(
                12.97, 77.6, category="pharmacy"
            )

        self.assertEqual(hospitals[0]["place_name"], "Central Hospital")
        self.assertEqual(pharmacies[0]["place_name"], "Central Pharmacy")
        self.assertEqual(len(calls), 2)


class RouteFeatureExtractionTests(unittest.TestCase):
    def test_extracts_sidewalk_crossing_and_road_type_counts(self):
        data = {
            "elements": [
                {
                    "type": "way",
                    "id": 1,
                    "nodes": [1, 2, 3],
                    "tags": {
                        "highway": "residential",
                        "sidewalk": "both",
                        "surface": "asphalt",
                        "width": "5",
                        "lit": "no",
                        "foot": "private",
                    },
                },
                {
                    "type": "node",
                    "id": 4,
                    "tags": {"highway": "crossing"},
                },
                {
                    "type": "way",
                    "id": 2,
                    "nodes": [2, 3, 4],
                    "tags": {"highway": "footway", "footway": "crossing"},
                },
            ]
        }

        result = osm_service.extract_route_features(data)

        self.assertEqual(result["crossing_count"], 2)
        self.assertEqual(result["road_type_distribution"]["local"], 1)
        self.assertEqual(result["road_type_value_distribution"]["residential"], 1)
        self.assertEqual(result["lit_value_distribution"]["no"], 1)
        self.assertEqual(result["foot_access_distribution"]["private"], 1)
        self.assertEqual(result["sidewalk_coverage"], 1.0)
        self.assertEqual(result["road_width_mean_m"], 5.0)
        self.assertEqual(result["feature_way_count"], 2)
        self.assertEqual(result["sidewalk_known_fraction"], 0.5)
        self.assertEqual(result["sidewalk_positive_fraction"], 0.5)
        self.assertEqual(result["surface_distribution"]["__missing__"], 1)
        self.assertEqual(result["foot_access_distribution"]["__missing__"], 1)
        self.assertEqual(result["lit_value_distribution"]["__missing__"], 1)
        self.assertEqual(result["width_score_distribution"]["__missing__"], 1)


class SharedFeatureScoringTests(unittest.TestCase):
    def test_width_scoring_matches_training_thresholds(self):
        from ml.feature_scoring import score_width_value

        self.assertEqual(score_width_value("3.0 m"), 1.0)
        self.assertEqual(score_width_value("2 m"), 0.85)
        self.assertEqual(score_width_value("1 m"), 0.65)
        self.assertEqual(score_width_value("0.8 m"), 0.35)
        self.assertEqual(score_width_value(None), 0.5)

    def test_surface_access_lighting_and_road_encodings(self):
        from ml.feature_scoring import (
            score_explicit_lit_value,
            score_foot_access_value,
            score_road_type_value,
            score_surface_value,
        )

        self.assertEqual(score_road_type_value("residential"), 0.60)
        self.assertEqual(score_road_type_value("footway"), 0.90)
        self.assertEqual(score_surface_value("asphalt"), 1.0)
        self.assertEqual(score_surface_value("gravel"), 0.35)
        self.assertEqual(score_foot_access_value("designated"), 1.0)
        self.assertEqual(score_foot_access_value("private"), 0.25)
        self.assertEqual(score_explicit_lit_value("no"), 0.20)
        self.assertEqual(score_explicit_lit_value("limited"), 0.65)

    def test_weighted_tag_score_is_count_weighted(self):
        from ml.feature_scoring import (
            FOOT_ACCESS_SCORES,
            weighted_tag_score,
        )

        result = weighted_tag_score(
            {"yes": 3, "private": 1},
            FOOT_ACCESS_SCORES,
        )
        self.assertAlmostEqual(result, (3 * 1.0 + 1 * 0.25) / 4)

    def test_missing_surface_and_width_values_are_neutral(self):
        from ml.feature_scoring import (
            score_surface_value,
            score_width_value,
            weighted_score_distribution,
            weighted_surface_score,
        )

        self.assertEqual(score_surface_value("__missing__"), 0.5)
        self.assertEqual(score_surface_value("<NA>"), 0.5)
        self.assertEqual(score_width_value("__missing__"), 0.5)
        self.assertAlmostEqual(
            weighted_score_distribution(
                {"4 m": 1, "__missing__": 1},
                score_width_value,
            ),
            0.75,
        )
        self.assertAlmostEqual(
            weighted_surface_score({"asphalt": 1, "__missing__": 1}),
            0.75,
        )


class NearbyEndpointTests(unittest.TestCase):
    def test_nearby_endpoint_returns_normalized_response(self):
        from unittest.mock import AsyncMock
        from fastapi.testclient import TestClient
        from backend import main as backend_main

        places = [{
            "place_name": "Central Hospital",
            "latitude": 12.971,
            "longitude": 77.601,
            "distance_m": 125.0,
            "distance_km": 0.125,
            "category": "amenity",
            "type": "hospital",
            "tags": {"amenity": "hospital", "name": "Central Hospital"},
            "osm_type": "node",
            "osm_id": 42,
            "source": "OpenStreetMap",
        }]
        with patch(
            "backend.main.search_nearby_places",
            new=AsyncMock(return_value=places),
        ):
            with TestClient(backend_main.app) as client:
                response = client.get(
                    "/api/nearby",
                    params={
                        "latitude": 12.97,
                        "longitude": 77.6,
                        "radius_m": 1500,
                        "limit": 20,
                    },
                )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["count"], 1)
        self.assertEqual(body["results"][0]["place_name"], "Central Hospital")
        self.assertEqual(body["center"]["latitude"], 12.97)
        self.assertEqual(body["source"], "openstreetmap_overpass")

    def test_nearby_endpoint_passes_assistance_category_to_service(self):
        from unittest.mock import AsyncMock
        from fastapi.testclient import TestClient
        from backend import main as backend_main

        places = [{
            "place_name": "Central Hospital",
            "latitude": 12.971,
            "longitude": 77.601,
            "distance_m": 125.0,
            "distance_km": 0.125,
            "category": "amenity",
            "type": "hospital",
            "assistance_category": "hospital",
            "tags": {"amenity": "hospital", "name": "Central Hospital"},
            "osm_type": "node",
            "osm_id": 42,
            "source": "OpenStreetMap",
        }]
        service = AsyncMock(return_value=places)
        with patch("backend.main.search_nearby_places", new=service):
            with TestClient(backend_main.app) as client:
                response = client.get(
                    "/api/nearby",
                    params={
                        "latitude": 12.97,
                        "longitude": 77.6,
                        "category": "hospital",
                    },
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["results"][0]["assistance_category"], "hospital")
        self.assertEqual(service.await_args.kwargs["category"], "hospital")

    def test_nearby_endpoint_rejects_unknown_assistance_category(self):
        from unittest.mock import AsyncMock
        from fastapi.testclient import TestClient
        from backend import main as backend_main

        service = AsyncMock(return_value=[])
        with patch("backend.main.search_nearby_places", new=service):
            with TestClient(backend_main.app) as client:
                response = client.get(
                    "/api/nearby",
                    params={
                        "latitude": 12.97,
                        "longitude": 77.6,
                        "category": "restaurant",
                    },
                )

        self.assertEqual(response.status_code, 422)
        service.assert_not_awaited()

    def test_nearby_endpoint_validates_radius(self):
        from fastapi.testclient import TestClient
        from backend import main as backend_main

        with TestClient(backend_main.app) as client:
            response = client.get(
                "/api/nearby",
                params={
                    "latitude": 12.97,
                    "longitude": 77.6,
                    "radius_m": 100,
                },
            )

        self.assertEqual(response.status_code, 422)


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
            "buffer_meters": 40.0,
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
                {
                    "type": "node",
                    "id": 104,
                    "lat": 12.9706,
                    "lon": 77.6006,
                    "tags": {"name": "Route Cafe", "amenity": "cafe"},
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
                request_payload = {
                    "start": {"latitude": 12.9700, "longitude": 77.6000},
                    "destination": {"latitude": 12.9800, "longitude": 77.6100},
                    "start_name": "Start test location",
                    "destination_name": "Destination test location",
                }
                response = client.post("/api/routes", json=request_payload)
                night_response = client.post(
                    "/api/routes",
                    params={"context_mode": "night"},
                    json=request_payload,
                )

        self.assertEqual(night_response.status_code, 200, night_response.text)
        night_body = night_response.json()
        self.assertEqual(night_body["context_mode"], "night")
        self.assertEqual(night_body["route_ranking"]["weights"]["lighting"], 0.20)
        self.assertEqual(night_body["routes"][0]["route_rank_status"], "scored")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["route_count"], 1)
        self.assertEqual(body["routing_mode"], "online")
        self.assertEqual(body["routing_algorithm"], "ors_alternatives")
        self.assertEqual(body["context_mode"], "normal")
        self.assertEqual(body["route_ranking"]["weights"]["infrastructure"], 0.80)
        self.assertEqual(body["origin"]["requested_name"], "Start test location")
        self.assertEqual(body["destination_name"], "Destination test location")
        self.assertEqual(body["recommended_route_id"], "route_1", body)
        route = body["routes"][0]
        self.assertEqual(route["osm_status"], "ok")
        self.assertEqual(route["establishment_distribution"]["count"], 1)
        self.assertEqual(route["establishment_distribution"]["corridor_buffer_m"], 40.0)
        self.assertEqual(route["establishment_distribution"]["places_per_km"], 0.833)
        self.assertEqual(
            route["establishment_distribution"]["by_category"]["amenity"]["cafe"],
            1,
        )
        self.assertIsNotNone(route["lighting_score"])
        self.assertEqual(route["osm_features"]["safety_prediction"]["safety_score"], prediction["safety_score"])
        self.assertEqual(route["osm_features"]["safety_prediction"]["safety_class"], prediction["safety_class"])
        self.assertEqual(
            route["osm_features"]["safety_prediction"]["aggregation"],
            "route_length_weighted_per_road_probabilities",
        )
        self.assertAlmostEqual(route["osm_features"]["ml_features"]["sidewalk_known"], 0.5, delta=0.01)
        self.assertAlmostEqual(route["osm_features"]["ml_features"]["sidewalk_positive"], 0.5, delta=0.01)
        self.assertAlmostEqual(route["osm_features"]["ml_features"]["width_score"], 0.75, delta=0.01)
        self.assertEqual(body["recommendation"]["ground_truth_validated"], False)
        self.assertEqual(
            body["recommendation"]["score_semantics"],
            "pseudo_label_infrastructure_suitability",
        )
        self.assertNotIn("Safest", body["recommendation"]["title"])
        self.assertIn(
            "Dedicated pedestrian infrastructure is mapped along the route",
            route["osm_features"]["explanation"]["positive_reasons"],
        )


class EstablishmentDistributionTests(unittest.TestCase):
    def test_counts_unique_named_places_by_primary_osm_category(self):
        elements = [
            {"type": "node", "id": 1, "tags": {"name": "Cafe One", "amenity": "cafe", "shop": "coffee"}},
            {"type": "node", "id": 1, "tags": {"name": "Duplicate Cafe", "amenity": "cafe"}},
            {"type": "way", "id": 2, "tags": {"name:en": "City Pharmacy", "healthcare": "pharmacy"}},
            {"type": "way", "id": 3, "tags": {"name": "Local Market", "shop": "supermarket"}},
            {"type": "node", "id": 4, "tags": {"amenity": "restaurant"}},
            {"type": "node", "id": 5, "tags": {"name": "Unnamed tag family", "highway": "bus_stop"}},
        ]
        result = osm_service._extract_establishment_distribution(elements)
        self.assertEqual(result["count"], 3)
        self.assertEqual(result["by_category"], {
            "amenity": {"cafe": 1},
            "healthcare": {"pharmacy": 1},
            "shop": {"supermarket": 1},
        })
        self.assertIn("not proof of opening hours", result["interpretation"])

    def test_empty_corridor_is_not_described_as_proof_no_places_exist(self):
        result = osm_service._extract_establishment_distribution([])
        self.assertEqual(result["count"], 0)
        self.assertEqual(result["status"], "no_named_features_mapped")
        self.assertIn("not proof", result["interpretation"])


class RouteOverpassProviderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        osm_service._ROUTE_FEATURE_CACHE.clear()

    def _geometry(self):
        return {
            "type": "LineString",
            "coordinates": [
                [77.6000, 12.9700],
                [77.6010, 12.9710],
                [77.6020, 12.9720],
            ],
        }

    async def test_route_feature_query_uses_fallback_and_caches_success(self):
        payload = {
            "elements": [
                {
                    "type": "way",
                    "id": 100,
                    "tags": {"highway": "residential"},
                }
            ]
        }
        calls = []
        fake_client = _FakeClient(
            [_FakeResponse(status_code=503), _FakeResponse(payload)],
            calls,
        )

        with patch("backend.osm_service.httpx.AsyncClient", return_value=fake_client):
            first = await osm_service.query_route_features(self._geometry())
            second = await osm_service.query_route_features(self._geometry())

        self.assertEqual(len(calls), 2)
        self.assertIn("overpass.kumi.systems", calls[1][0])
        self.assertIn("[timeout:15]", calls[0][1]["data"]["data"])
        self.assertIn('nwr["amenity"]', calls[0][1]["data"]["data"])
        self.assertIn('nwr["shop"]', calls[0][1]["data"]["data"])
        self.assertEqual(first["element_count"], 1)
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual(second["elements"][0]["id"], 100)

    async def test_route_feature_query_rejects_invalid_geometry(self):
        with self.assertRaises(osm_service.OSMError):
            await osm_service.query_route_features(
                {"type": "LineString", "coordinates": []}
            )

    async def test_route_feature_query_rejects_invalid_buffer(self):
        with self.assertRaises(osm_service.OSMError):
            await osm_service.query_route_features(
                self._geometry(),
                buffer_meters=500,
            )


if __name__ == "__main__":
    unittest.main()
