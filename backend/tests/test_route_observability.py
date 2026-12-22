"""Tests for bounded route workers and privacy-safe route observability."""
import asyncio
import json
import logging
import time
import unittest
from unittest.mock import patch

from backend.main import (
    ROUTE_SYNC_WORKERS,
    _RouteWorkerCapacityError,
    _RouteWorkerTimeoutError,
    _run_bounded_route_work,
)
from backend.route_observability import emit_route_event


class RouteObservabilityTests(unittest.TestCase):
    def test_event_is_json_and_strips_coordinates_and_secrets(self):
        with self.assertLogs("safewalk.routes", level="INFO") as captured:
            emit_route_event({
                "request_id": "req-1",
                "stage": "route_scoring",
                "latitude": 12.97,
                "longitude": 77.60,
                "coordinates": [[77.6, 12.9]],
                "api_key": "secret",
                "token": "secret-token",
                "route_count": 2,
            })
        payload = json.loads(captured.output[0].split(":", 2)[-1].strip())
        self.assertEqual(payload["request_id"], "req-1")
        self.assertEqual(payload["stage"], "route_scoring")
        self.assertEqual(payload["route_count"], 2)
        self.assertNotIn("latitude", payload)
        self.assertNotIn("longitude", payload)
        self.assertNotIn("coordinates", payload)
        self.assertNotIn("api_key", payload)
        self.assertNotIn("token", payload)


class BoundedRouteWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_runs_sync_function_off_event_loop(self):
        result = await _run_bounded_route_work(lambda value: value * 2, 21, timeout_seconds=1.0)
        self.assertEqual(result, 42)

    async def test_timeout_keeps_capacity_reserved_until_worker_finishes(self):
        def slow_work():
            time.sleep(0.08)
            return "finished"

        with self.assertRaises(_RouteWorkerTimeoutError):
            await _run_bounded_route_work(slow_work, timeout_seconds=0.005)

        # The worker thread is still active. A second request may use the
        # remaining slot but must not queue unbounded work.
        result = await _run_bounded_route_work(lambda: "other", timeout_seconds=1.0)
        self.assertEqual(result, "other")
        await asyncio.sleep(0.1)
        result = await _run_bounded_route_work(lambda: "after-release", timeout_seconds=1.0)
        self.assertEqual(result, "after-release")

    async def test_worker_capacity_is_explicit_when_all_slots_are_busy(self):
        gate = __import__("threading").Event()
        started = __import__("threading").Event()

        def blocking_work():
            started.set()
            gate.wait(timeout=1.0)
            return "released"

        first = asyncio.create_task(_run_bounded_route_work(blocking_work))
        await asyncio.to_thread(started.wait, 1.0)

        second = asyncio.create_task(_run_bounded_route_work(blocking_work))
        await asyncio.to_thread(lambda: time.sleep(0.01))
        # If the configured pool has more than one worker, both slots are
        # consumed. This test checks that no extra call can be queued.
        with self.assertRaises(_RouteWorkerCapacityError):
            await _run_bounded_route_work(lambda: "should-not-queue")

        gate.set()
        self.assertEqual(await first, "released")
        if not second.done():
            self.assertEqual(await second, "released")


if __name__ == "__main__":
    unittest.main()
