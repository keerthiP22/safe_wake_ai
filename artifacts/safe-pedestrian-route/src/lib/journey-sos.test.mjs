import test from "node:test";
import assert from "node:assert/strict";
import {
  createJourneySOSSharePayload,
  JOURNEY_SOS_MAX_ACCURACY_M,
  JOURNEY_SOS_MAX_FIX_AGE_MS,
} from "./journey-sos.mjs";

const NOW = 1_800_000_000_000;
const fix = {
  latitude: 13.2875712,
  longitude: 77.5968864,
  accuracy: 12,
  timestamp: NOW - 10_000,
};

test("creates a fresh location share with a map link and timestamp", () => {
  const payload = createJourneySOSSharePayload(fix, null, NOW);

  assert.equal(payload.status, "fresh");
  assert.equal(payload.mapUrl, "https://www.google.com/maps?q=13.287571,77.596886");
  assert.match(payload.message, /I need assistance/);
  assert.match(payload.message, /FRESH GPS FIX/);
  assert.match(payload.message, /Recorded at: 2027-01-15T07:59:50.000Z/);
  assert.match(payload.message, /GPS accuracy: ±12 m/);
});

test("marks a fix older than the freshness window as last known", () => {
  const oldFix = { ...fix, timestamp: NOW - JOURNEY_SOS_MAX_FIX_AGE_MS - 1 };
  const payload = createJourneySOSSharePayload(oldFix, null, NOW);

  assert.equal(payload.status, "stale");
  assert.match(payload.message, /LAST KNOWN LOCATION/);
  assert.match(payload.reason, /not a live location/);
});

test("marks a recent but inaccurate fix as low accuracy", () => {
  const payload = createJourneySOSSharePayload(
    { ...fix, accuracy: JOURNEY_SOS_MAX_ACCURACY_M + 1 },
    null,
    NOW,
  );

  assert.equal(payload.status, "low_accuracy");
  assert.match(payload.message, /LOW ACCURACY/);
});

test("labels missing accuracy as low accuracy instead of hiding uncertainty", () => {
  const payload = createJourneySOSSharePayload(
    { ...fix, accuracy: Number.NaN },
    null,
    NOW,
  );

  assert.equal(payload.status, "low_accuracy");
  assert.match(payload.message, /GPS accuracy: not reported/);
});

test("includes the destination label and coordinates when available", () => {
  const payload = createJourneySOSSharePayload(fix, {
    latitude: 12.971599,
    longitude: 77.594567,
    place_name: "Cubbon Park",
  }, NOW);

  assert.match(payload.message, /Destination: Cubbon Park \(12.971599, 77.594567\)/);
});

test("does not include an invalid destination", () => {
  const payload = createJourneySOSSharePayload(fix, {
    latitude: 999,
    longitude: 77,
    place_name: "Invalid",
  }, NOW);

  assert.doesNotMatch(payload.message, /Destination:/);
});

test("rejects missing or invalid GPS coordinates", () => {
  for (const invalidFix of [
    null,
    { ...fix, latitude: 91 },
    { ...fix, longitude: 181 },
    { ...fix, timestamp: 0 },
  ]) {
    const payload = createJourneySOSSharePayload(invalidFix, null, NOW);
    assert.equal(payload.status, "unavailable");
    assert.equal(payload.mapUrl, null);
    assert.equal(payload.message, null);
  }
});

test("rejects timestamps materially ahead of the device clock", () => {
  const payload = createJourneySOSSharePayload(
    { ...fix, timestamp: NOW + 10_000 },
    null,
    NOW,
  );

  assert.equal(payload.status, "unavailable");
  assert.equal(payload.message, null);
  assert.match(payload.reason, /ahead of the device clock/);
});

test("does not silently treat an expired position as fresh at the exact boundary", () => {
  const payload = createJourneySOSSharePayload(
    { ...fix, timestamp: NOW - JOURNEY_SOS_MAX_FIX_AGE_MS },
    null,
    NOW,
  );

  assert.equal(payload.status, "fresh");
});
