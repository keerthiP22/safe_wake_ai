import test from "node:test";
import assert from "node:assert/strict";
import {
  calculateJourneyProgress,
  clearJourneySnapshot,
  createIdleJourney,
  hasProgressAccuracy,
  isPlausibleGpsUpdate,
  normalizeGpsFix,
  projectLocationOntoRoute,
  restoreJourneySnapshot,
  saveJourneySnapshot,
  transitionJourney,
  watchGeolocation,
} from "./journey.mjs";

const route = {
  route_id: "route-a",
  distance_m: 1000,
  duration_s: 600,
  geometry: {
    type: "LineString",
    coordinates: [
      [0, 0],
      [0.009, 0],
    ],
  },
};

function memoryStorage() {
  const values = new Map();
  return {
    getItem(key) { return values.has(key) ? values.get(key) : null; },
    setItem(key, value) { values.set(key, String(value)); },
    removeItem(key) { values.delete(key); },
    values,
  };
}

function position(latitude, longitude, accuracy, timestamp) {
  return { coords: { latitude, longitude, accuracy }, timestamp };
}

test("journey starts, pauses, resumes and ends through explicit transitions", () => {
  let state = createIdleJourney();
  state = transitionJourney(state, "start", route, 10_000);
  assert.equal(state.status, "active");
  assert.equal(state.route.route_id, "route-a");
  state = transitionJourney(state, "pause");
  assert.equal(state.status, "paused");
  state = transitionJourney(state, "resume");
  assert.equal(state.status, "active");
  state = transitionJourney(state, "end");
  assert.equal(state.status, "ended");
  assert.equal(state.latestFix, null);
});

test("active duration excludes explicit pauses and is frozen at journey end", () => {
  let state = transitionJourney(createIdleJourney(), "start", route, 1_000);
  state = transitionJourney(state, "pause", null, 5_000);
  assert.equal(state.activeDurationMs, 4_000);
  state = transitionJourney(state, "resume", null, 20_000);
  state = transitionJourney(state, "end", null, 26_000);
  assert.equal(state.activeDurationMs, 10_000);
  assert.equal(state.activeSince, null);
});

test("rerouting records GPS-projected distance from the route being replaced", () => {
  let state = transitionJourney(createIdleJourney(), "start", route, 1_000);
  state = {
    ...state,
    progressM: 400,
    lastKnownFix: { latitude: 0, longitude: 0.004, accuracy: 5, timestamp: 2_000 },
  };
  const replacement = {
    ...route,
    route_id: "route-b",
    geometry: { type: "LineString", coordinates: [[0, 0], [0.006, 0]] },
  };
  const rerouted = transitionJourney(state, "reroute", replacement, 3_000);
  assert.deepEqual(rerouted.completedSegments, [
    { routeId: "route-a", distanceTravelledM: 400 },
  ]);
  assert.equal(rerouted.progressM, 0);
  assert.deepEqual(rerouted.lastKnownFix, state.lastKnownFix);
});

test("invalid route geometry cannot start a journey", () => {
  assert.throws(
    () => transitionJourney(createIdleJourney(), "start", {
      route_id: "bad",
      geometry: { type: "Point", coordinates: [0, 0] },
    }),
    /LineString geometry/,
  );
});

test("GPS fixes validate ranges, staleness and progress accuracy", () => {
  const valid = normalizeGpsFix(position(0, 0, 5, 10_000), 11_000);
  assert.equal(valid.ok, true);
  assert.equal(hasProgressAccuracy(valid.fix), true);
  const weak = normalizeGpsFix(position(0, 0, 80, 10_000), 11_000);
  assert.equal(weak.status, "low_accuracy");
  assert.equal(hasProgressAccuracy(weak.fix), false);
  const stale = normalizeGpsFix(position(0, 0, 5, 1_000), 40_000);
  assert.equal(stale.status, "stale");
  const invalid = normalizeGpsFix(position(91, 0, 5, 10_000), 11_000);
  assert.equal(invalid.status, "invalid");
});

test("GPS jump detection rejects implausible movement and backward time", () => {
  const previous = { latitude: 0, longitude: 0, accuracy: 4, timestamp: 10_000 };
  const nearby = { latitude: 0, longitude: 0.0001, accuracy: 4, timestamp: 20_000 };
  const jump = { latitude: 0, longitude: 0.1, accuracy: 4, timestamp: 20_000 };
  const older = { ...nearby, timestamp: 9_000 };
  assert.equal(isPlausibleGpsUpdate(previous, nearby), true);
  assert.equal(isPlausibleGpsUpdate(previous, jump), false);
  assert.equal(isPlausibleGpsUpdate(previous, older), false);
});

test("route projection advances only when GPS is close to the route", () => {
  const onRoute = { latitude: 0, longitude: 0.0045, accuracy: 5, timestamp: 1_000 };
  const projected = projectLocationOntoRoute(route.geometry, onRoute, 0);
  assert.equal(projected.accepted, true);
  assert.ok(projected.progressM > 400 && projected.progressM < 600);
  const farAway = { latitude: 0.01, longitude: 0.0045, accuracy: 5, timestamp: 2_000 };
  const rejected = projectLocationOntoRoute(route.geometry, farAway, projected.progressM);
  assert.equal(rejected.accepted, false);
  assert.equal(rejected.progressM, projected.progressM);
});

test("journey progress is monotonic and estimated remaining time is labelled", () => {
  const projection = projectLocationOntoRoute(route.geometry, {
    latitude: 0,
    longitude: 0.0045,
    accuracy: 5,
    timestamp: 1_000,
  });
  const metrics = calculateJourneyProgress(route, projection.progressM);
  assert.ok(Math.abs(metrics.percentComplete - 50) < 2);
  assert.ok(Math.abs(metrics.remainingDurationS - 300) < 5);
  assert.match(metrics.estimateBasis, /no measured walking speed/);
});

test("journey snapshot excludes GPS fixes and restores paused", () => {
  const storage = memoryStorage();
  let state = transitionJourney(createIdleJourney(), "start", route, 10_000);
  state = { ...state, progressM: 100, latestFix: { latitude: 0, longitude: 0, accuracy: 2, timestamp: 11_000 } };
  assert.equal(saveJourneySnapshot(state, storage, 12_000), true);
  const raw = storage.values.values().next().value;
  assert.equal(raw.includes("latestFix"), false);
  assert.equal(raw.includes("11_000"), false);
  const restored = restoreJourneySnapshot(storage, 13_000);
  assert.equal(restored.status, "paused");
  assert.equal(restored.route.route_id, "route-a");
  assert.equal(restored.progressM, 100);
  assert.equal(restored.latestFix, null);
  assert.equal(restored.lastKnownFix, null);
  assert.equal(restored.activeDurationMs, 2_000);
  assert.equal(restored.activeSince, null);
  assert.deepEqual(restored.completedSegments, []);
});

test("expired and corrupted snapshots are removed", () => {
  const storage = memoryStorage();
  storage.setItem("safewalk.journey.snapshot.v1", "{broken");
  assert.equal(restoreJourneySnapshot(storage, 20_000), null);
  assert.equal(storage.values.size, 0);
  let state = transitionJourney(createIdleJourney(), "start", route, 1_000);
  saveJourneySnapshot(state, storage, 2_000);
  assert.equal(restoreJourneySnapshot(storage, 50_000, 10_000), null);
  assert.equal(storage.values.size, 0);
});

test("clearing and ending a journey remove persisted snapshots", () => {
  const storage = memoryStorage();
  const state = transitionJourney(createIdleJourney(), "start", route, 10_000);
  saveJourneySnapshot(state, storage, 11_000);
  assert.equal(clearJourneySnapshot(storage), true);
  assert.equal(restoreJourneySnapshot(storage), null);
});

test("geolocation watcher is cleaned up exactly once", () => {
  let success;
  let error;
  let cleared = 0;
  const geolocation = {
    watchPosition(onSuccess, onError) {
      success = onSuccess;
      error = onError;
      return 42;
    },
    clearWatch(id) { assert.equal(id, 42); cleared += 1; },
  };
  const stop = watchGeolocation(geolocation, () => {}, () => {});
  stop();
  stop();
  assert.equal(cleared, 1);
  assert.equal(typeof success, "function");
  assert.equal(typeof error, "function");
});


test("active journey can reroute while preserving its original destination", () => {
  const destination = { latitude: 0, longitude: 0.009, place_name: "Original destination" };
  let state = transitionJourney(createIdleJourney(), "start", { ...route, destination }, 10_000);
  state = {
    ...state,
    progressM: 450,
    latestFix: { latitude: 0.0002, longitude: 0.0045, accuracy: 5, timestamp: 20_000 },
  };
  const replacement = {
    ...route,
    route_id: "route-b",
    distance_m: 900,
    geometry: { type: "LineString", coordinates: [[0.0045, 0.0002], [0.009, 0]] },
  };
  const rerouted = transitionJourney(state, "reroute", replacement, 30_000);
  assert.equal(rerouted.status, "active");
  assert.equal(rerouted.route.route_id, "route-b");
  assert.deepEqual(rerouted.route.destination, destination);
  assert.equal(rerouted.progressM, 0);
  assert.deepEqual(rerouted.latestFix, state.latestFix);
  assert.equal(rerouted.startedAt, 10_000);
});

test("reroute is rejected when there is no active journey or valid geometry", () => {
  assert.throws(
    () => transitionJourney(createIdleJourney(), "reroute", route),
    /Only an active journey/,
  );
  const active = transitionJourney(createIdleJourney(), "start", route);
  assert.throws(
    () => transitionJourney(active, "reroute", { route_id: "bad", geometry: { type: "Point", coordinates: [0, 0] } }),
    /replacement route with valid LineString geometry/,
  );
});
