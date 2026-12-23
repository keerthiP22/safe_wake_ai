import test from "node:test";
import assert from "node:assert/strict";
import {
  createIdleJourney,
  hasProgressAccuracy,
  normalizeGpsFix,
  projectLocationOntoRoute,
  transitionJourney,
} from "./journey.mjs";
import {
  createRouteDeviationState,
  updateRouteDeviation,
} from "./route-deviation.mjs";
import {
  advanceJourneyCheckIn,
  confirmJourneyCheckIn,
  createJourneyCheckInState,
  pauseJourneyCheckIn,
  resumeJourneyCheckIn,
} from "./journey-check-in.mjs";
import { createJourneySOSSharePayload } from "./journey-sos.mjs";
import {
  createJourneySummary,
  formatJourneySummaryText,
} from "./journey-summary.mjs";

const routeA = {
  route_id: "route-a",
  rank: 1,
  distance_m: 1_000,
  duration_s: 600,
  destination: {
    latitude: 0,
    longitude: 0.009,
    place_name: "Test destination",
  },
  geometry: {
    type: "LineString",
    coordinates: [[0, 0], [0.009, 0]],
  },
};

const routeB = {
  route_id: "route-b",
  rank: 2,
  distance_m: 1_900,
  duration_s: 1_100,
  geometry: {
    type: "LineString",
    coordinates: [[0, 0], [0.018, 0]],
  },
};

function fixAt(longitude, timestamp, accuracy = 8) {
  return normalizeGpsFix({
    coords: { latitude: 0, longitude, accuracy },
    timestamp,
  }, timestamp + 100).fix;
}

function applyAcceptedFix(journey, fix) {
  const projection = projectLocationOntoRoute(
    journey.route.geometry,
    fix,
    journey.progressM,
  );
  assert.equal(projection.accepted, true, "test GPS fix should project onto route");
  assert.equal(hasProgressAccuracy(fix), true);
  return {
    ...journey,
    latestFix: fix,
    lastKnownFix: fix,
    progressM: Math.max(journey.progressM, projection.progressM),
  };
}

test("end-to-end journey lifecycle keeps route history, pause timing, SOS and summary coherent", () => {
  let journey = transitionJourney(createIdleJourney(), "start", routeA, 1_000);
  assert.equal(journey.status, "active");

  journey = applyAcceptedFix(journey, fixAt(0.004, 2_000));
  const firstLegDistance = journey.progressM;
  assert.ok(firstLegDistance > 400 && firstLegDistance < 500);

  // The personal check-in clock pauses with the journey and resumes with it.
  let checkIn = createJourneyCheckInState(5, 1_000, true);
  checkIn = pauseJourneyCheckIn(checkIn, 5_000);
  checkIn = resumeJourneyCheckIn(checkIn, 25_000);
  checkIn = advanceJourneyCheckIn(checkIn, 325_000).state;
  assert.equal(checkIn.status, "due");
  checkIn = confirmJourneyCheckIn(checkIn, 326_000);
  assert.equal(checkIn.status, "waiting");

  journey = transitionJourney(journey, "pause", null, 5_000);
  assert.equal(journey.activeDurationMs, 4_000);
  assert.equal(journey.latestFix, null);
  assert.ok(journey.lastKnownFix);

  journey = transitionJourney(journey, "resume", null, 25_000);
  assert.equal(journey.status, "active");

  journey = transitionJourney(journey, "reroute", routeB, 30_000);
  assert.equal(journey.route.route_id, "route-b");
  assert.equal(journey.route.destination.place_name, "Test destination");
  assert.equal(journey.completedSegments.length, 1);
  assert.ok(Math.abs(journey.completedSegments[0].distanceTravelledM - firstLegDistance) < 0.01);

  journey = applyAcceptedFix(journey, fixAt(0.005, 40_000));
  const finalLegDistance = journey.progressM;
  assert.ok(finalLegDistance > 500 && finalLegDistance < 650);

  const sos = createJourneySOSSharePayload(journey.lastKnownFix, journey.route.destination, 40_100);
  assert.equal(sos.status, "fresh");
  assert.match(sos.message, /Test destination/);
  assert.match(sos.message, /FRESH GPS FIX/);

  const ended = transitionJourney(journey, "end", null, 50_000);
  assert.equal(ended.status, "ended");
  assert.equal(ended.latestFix, null);
  assert.equal(ended.activeDurationMs, 29_000);

  const summary = createJourneySummary(ended, 50_000, "stopped");
  assert.ok(summary);
  assert.equal(summary.rerouteCount, 1);
  assert.deepEqual(summary.routeIds, ["route-a", "route-b"]);
  assert.ok(Math.abs(summary.distanceTravelledM - (firstLegDistance + finalLegDistance)) < 0.01);
  assert.equal(summary.activeDurationMs, 29_000);
  assert.equal(summary.wallClockElapsedMs, 49_000);
  assert.equal(summary.lastFixAt, 40_000);
  assert.equal(summary.lastFixAccuracyM, 8);

  const exportText = formatJourneySummaryText(summary);
  assert.match(exportText, /Routes used: route-a → route-b/);
  assert.match(exportText, /not uploaded to a server/);
});

test("GPS deviation requires repeated accurate fixes and does not promote a single noisy point", () => {
  const route = {
    type: "LineString",
    coordinates: [[0, 0], [0.009, 0]],
  };
  let state = createRouteDeviationState();
  const offRouteFix = (timestamp) => ({
    latitude: 0.001,
    longitude: 0.004,
    accuracy: 8,
    timestamp,
  });

  const first = updateRouteDeviation(state, route, offRouteFix(1_000));
  state = first.state;
  assert.equal(state.status, "suspected");

  const second = updateRouteDeviation(state, route, offRouteFix(2_000));
  state = second.state;
  assert.equal(state.status, "suspected");

  const third = updateRouteDeviation(state, route, offRouteFix(3_000));
  state = third.state;
  assert.equal(state.status, "deviated");
  assert.equal(third.event, "deviation_confirmed");

  const ignored = updateRouteDeviation(state, route, {
    ...offRouteFix(4_000),
    accuracy: 90,
  });
  assert.equal(ignored.ignored, true);
  assert.equal(ignored.state, state);
});
