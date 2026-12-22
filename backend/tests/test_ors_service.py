"""Tests for OpenRouteService online integration."""
import os
import unittest
from unittest.mock import patch

from backend import ors_service


class FakeResponse:
    status_code = 200

    def json(self):
        return {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[77.6, 12.97], [77.61, 12.98]],
                    },
                    "properties": {"summary": {"distance": 1000, "duration": 800}},
                }
            ],
        }


class FakeAsyncClient:
    def __init__(self, calls, **kwargs):
        self.calls = calls
        self.timeout = kwargs.get("timeout")

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    async def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return FakeResponse()


class ORSOnlineIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_walking_routes_use_current_heigit_endpoint(self):
        calls = []
        client = FakeAsyncClient(calls)

        with (
            patch.dict(os.environ, {"ORS_API_KEY": "test-key"}),
            patch(
                "backend.ors_service.httpx.AsyncClient",
                return_value=client,
            ),
        ):
            result = await ors_service.get_walking_routes(
                start_latitude=12.97,
                start_longitude=77.60,
                destination_latitude=12.98,
                destination_longitude=77.61,
            )

        self.assertEqual(len(result["features"]), 1)
        self.assertEqual(len(calls), 1)
        url, request = calls[0]
        self.assertEqual(
            url,
            "https://api.heigit.org/openrouteservice/v2/directions/foot-walking/geojson",
        )
        self.assertEqual(request["headers"]["Authorization"], "test-key")
        self.assertEqual(
            request["json"]["coordinates"],
            [[77.60, 12.97], [77.61, 12.98]],
        )
        self.assertEqual(request["json"]["alternative_routes"]["target_count"], 3)

    async def test_missing_api_key_fails_before_network_request(self):
        with patch.dict(os.environ, {}, clear=True):
            with patch("backend.ors_service.httpx.AsyncClient") as client:
                with self.assertRaises(ors_service.ORSError):
                    await ors_service.get_walking_routes(
                        12.97, 77.60, 12.98, 77.61
                    )
                client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
