import test from "node:test";
import assert from "node:assert/strict";
import {
  createRouteDeviationState,
  measureDistanceFromRoute,
  updateRouteDeviation,
} from "./route-deviation.mjs";

const geometry = {
  type: "LineString",
  coordinates: [
    [77.5900, 12.9700],
    [77.5950, 12.9700],
    [77.6000, 12.9700],
  ],
};

function fix(longitude, latitude, timestamp, accuracy = 5) {
  return { longitude, latitude, accuracy, timestamp };
}

test("measures perpendicular distance to the full route geometry", () => {
  const close = measureDistanceFromRoute(geometry, fix(77.594, 12.9701, 1_000));
  const far = measureDistanceFromRoute(geometry, fix(77.594, 12.971, 1_000));
  assert.equal(close.valid, true);
  assert.ok(close.distanceFromRouteM < 15);
  assert.ok(far.distanceFromRouteM > 100);
});

test("walking backwards along the route is not classified as deviation", () => {
  let state = createRouteDeviationState();
  const fixes = [
    fix(77.599, 12.9700, 1_000),
    fix(77.596, 12.9700, 2_000),
    fix(77.592, 12.9700, 3_000),
  ];
  for (const gpsFix of fixes) {
    const result = updateRouteDeviation(state, geometry, gpsFix);
    state = result.state;
    assert.equal(state.status, "on_route");
  }
});

test("requires three accurate consecutive readings before confirming deviation", () => {
  let state = createRouteDeviationState();
  const first = updateRouteDeviation(state, geometry, fix(77.594, 12.971, 1_000));
  state = first.state;
  assert.equal(state.status, "suspected");
  assert.equal(first.event, null);

  const second = updateRouteDeviation(state, geometry, fix(77.594, 12.971, 2_000));
  state = second.state;
  assert.equal(state.status, "suspected");
  assert.equal(second.event, null);

  const third = updateRouteDeviation(state, geometry, fix(77.594, 12.971, 3_000));
  state = third.state;
  assert.equal(state.status, "deviated");
  assert.equal(third.event, "deviation_confirmed");
  assert.equal(state.deviationCount, 1);
});

test("poor GPS accuracy and out-of-order fixes cannot trigger a deviation", () => {
  let state = createRouteDeviationState();
  const weak = updateRouteDeviation(state, geometry, fix(77.594, 12.971, 1_000, 45));
  assert.equal(weak.ignored, true);
  assert.equal(weak.state.status, "on_route");

  state = updateRouteDeviation(state, geometry, fix(77.594, 12.970, 2_000)).state;
  const old = updateRouteDeviation(state, geometry, fix(77.594, 12.971, 1_500));
  assert.equal(old.ignored, true);
  assert.equal(old.reason, "gps_fix_out_of_order");
  assert.equal(old.state.status, "on_route");
});

test("a single noisy reading between thresholds does not advance the deviation counter", () => {
  let state = createRouteDeviationState();
  state = updateRouteDeviation(state, geometry, fix(77.594, 12.9707, 1_000)).state;
  assert.equal(state.status, "suspected");
  assert.equal(state.consecutiveOffRouteReadings, 1);

  state = updateRouteDeviation(state, geometry, fix(77.594, 12.97045, 2_000)).state;
  assert.equal(state.status, "suspected");
  assert.equal(state.consecutiveOffRouteReadings, 1);
});

test("requires two fixes back on the route before clearing a confirmed deviation", () => {
  let state = createRouteDeviationState();
  for (const timestamp of [1_000, 2_000, 3_000]) {
    state = updateRouteDeviation(state, geometry, fix(77.594, 12.971, timestamp)).state;
  }
  assert.equal(state.status, "deviated");

  const first = updateRouteDeviation(state, geometry, fix(77.594, 12.970, 4_000));
  state = first.state;
  assert.equal(state.status, "deviated");
  assert.equal(first.event, null);

  const second = updateRouteDeviation(state, geometry, fix(77.594, 12.970, 5_000));
  state = second.state;
  assert.equal(state.status, "on_route");
  assert.equal(second.event, "route_rejoined");
  assert.equal(state.deviationCount, 1);
});

test("invalid route geometry is ignored without changing deviation status", () => {
  const state = createRouteDeviationState();
  const result = updateRouteDeviation(state, { type: "Point", coordinates: [77, 12] }, fix(77.5, 12.5, 1_000));
  assert.equal(result.ignored, true);
  assert.equal(result.reason, "route_geometry_invalid");
  assert.equal(result.state.status, "on_route");
});
