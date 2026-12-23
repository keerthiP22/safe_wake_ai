import test from "node:test";
import assert from "node:assert/strict";
import { createJourneySummary, formatJourneySummaryText } from "./journey-summary.mjs";

const geometry = {
  type: "LineString",
  coordinates: [[0, 0], [0.009, 0]],
};

function journey(overrides = {}) {
  return {
    status: "active",
    route: {
      route_id: "route-current",
      distance_m: 1000,
      duration_s: 600,
      destination: { latitude: 0, longitude: 0.009, place_name: "Destination" },
      geometry,
    },
    startedAt: 10_000,
    activeSince: 40_000,
    activeDurationMs: 30_000,
    progressM: 400,
    completedSegments: [],
    latestFix: { latitude: 0, longitude: 0.004, accuracy: 8, timestamp: 48_000 },
    lastKnownFix: { latitude: 0, longitude: 0.004, accuracy: 8, timestamp: 48_000 },
    ...overrides,
  };
}

test("summary calculates active time excluding pauses and wall-clock elapsed time", () => {
  const summary = createJourneySummary(journey(), 50_000, "tracking");

  assert.equal(summary.activeDurationMs, 40_000);
  assert.equal(summary.wallClockElapsedMs, 40_000);
  assert.equal(summary.gpsStatus, "tracking");
  assert.equal(summary.lastFixAt, 48_000);
  assert.equal(summary.lastFixAccuracyM, 8);
});

test("summary includes completed route segments when journey was rerouted", () => {
  const summary = createJourneySummary(journey({
    completedSegments: [
      { routeId: "route-first", distanceTravelledM: 250 },
      { routeId: "route-second", distanceTravelledM: 100 },
    ],
    progressM: 300,
  }), 50_000);

  assert.deepEqual(summary.routeIds, ["route-first", "route-second", "route-current"]);
  assert.equal(summary.rerouteCount, 2);
  assert.equal(summary.distanceTravelledM, 650);
});

test("summary clamps progress to the current route geometry length", () => {
  const summary = createJourneySummary(journey({ progressM: 9_999_999 }), 50_000);
  assert.equal(summary.distanceTravelledM, summary.currentRouteLengthM);
  assert.equal(summary.currentRouteProgressPercent, 100);
});

test("paused journey does not add time after the pause", () => {
  const summary = createJourneySummary(journey({
    status: "paused",
    activeDurationMs: 45_000,
    activeSince: null,
    latestFix: null,
  }), 90_000);

  assert.equal(summary.activeDurationMs, 45_000);
  assert.equal(summary.wallClockElapsedMs, 80_000);
});

test("summary rejects invalid or incomplete journeys", () => {
  assert.equal(createJourneySummary(null, 50_000), null);
  assert.equal(createJourneySummary(journey({ startedAt: null }), 50_000), null);
  assert.equal(createJourneySummary(journey(), 5_000), null);
});

test("text export contains key metrics and honesty notes", () => {
  const summary = createJourneySummary(journey(), 50_000, "low_accuracy");
  const text = formatJourneySummaryText(summary);

  assert.match(text, /GPS-projected distance travelled/);
  assert.match(text, /Time marked active/);
  assert.match(text, /Distance is estimated/);
  assert.match(text, /not uploaded to a server/);
});
