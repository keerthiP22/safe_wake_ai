import test from "node:test";
import assert from "node:assert/strict";
import {
  ASSISTANCE_CATEGORIES,
  buildNearbyAssistanceUrl,
  isAssistanceCategory,
  normalizeNearbyAssistanceResponse,
} from "./nearby-assistance.mjs";

const validPlace = {
  place_name: "Central Hospital",
  latitude: 12.971,
  longitude: 77.601,
  distance_m: 125,
  category: "amenity",
  type: "hospital",
  assistance_category: "hospital",
  tags: { amenity: "hospital" },
  osm_type: "node",
  osm_id: 42,
  source: "OpenStreetMap",
};

test("exposes only the four supported assistance categories", () => {
  assert.deepEqual(ASSISTANCE_CATEGORIES, ["police", "hospital", "pharmacy", "transport"]);
  assert.equal(isAssistanceCategory("hospital"), true);
  assert.equal(isAssistanceCategory(" Restaurant "), false);
});

test("builds a category-scoped nearby API URL", () => {
  const url = new URL(
    buildNearbyAssistanceUrl({
      latitude: 12.97,
      longitude: 77.6,
      category: "hospital",
      radiusM: 3000,
      limit: 50,
    }),
    "https://safewalk.example",
  );
  assert.equal(url.pathname, "/api/nearby");
  assert.equal(url.searchParams.get("category"), "hospital");
  assert.equal(url.searchParams.get("radius_m"), "3000");
  assert.equal(url.searchParams.get("limit"), "50");
});

test("rejects invalid coordinates, category, radius and result limit", () => {
  assert.throws(() => buildNearbyAssistanceUrl({ latitude: 91, longitude: 77, category: "hospital" }), /Latitude/);
  assert.throws(() => buildNearbyAssistanceUrl({ latitude: 12, longitude: 181, category: "hospital" }), /Longitude/);
  assert.throws(() => buildNearbyAssistanceUrl({ latitude: 12, longitude: 77, category: "restaurant" }), /Choose/);
  assert.throws(() => buildNearbyAssistanceUrl({ latitude: 12, longitude: 77, category: "hospital", radiusM: 100 }), /radius/);
  assert.throws(() => buildNearbyAssistanceUrl({ latitude: 12, longitude: 77, category: "hospital", limit: 0 }), /limit/);
});

test("normalizes valid results and sorts by distance", () => {
  const results = normalizeNearbyAssistanceResponse({
    results: [
      { ...validPlace, osm_id: 2, place_name: "Far Hospital", distance_m: 500 },
      { ...validPlace, osm_id: 1, place_name: "Nearby Clinic", distance_m: 100 },
    ],
  }, "hospital");
  assert.deepEqual(results.map((place) => place.place_name), ["Nearby Clinic", "Far Hospital"]);
  assert.equal(results[0].distance_km, 0.1);
});

test("supports English-only names and alternative coordinate field names", () => {
  const results = normalizeNearbyAssistanceResponse([{
    name: undefined,
    tags: { "name:en": "English Named Clinic" },
    lat: 12.97,
    lon: 77.6,
    distance_m: 200,
    assistance_category: "hospital",
  }], "hospital");
  assert.equal(results[0].place_name, "English Named Clinic");
  assert.equal(results[0].latitude, 12.97);
});

test("rejects malformed and mismatched-category provider results", () => {
  const results = normalizeNearbyAssistanceResponse([
    validPlace,
    { ...validPlace, assistance_category: "pharmacy" },
    { ...validPlace, latitude: 999 },
    { ...validPlace, place_name: " " },
    null,
  ], "hospital");
  assert.equal(results.length, 1);
  assert.equal(results[0].place_name, "Central Hospital");
});

test("throws when the API response has no results array", () => {
  assert.throws(() => normalizeNearbyAssistanceResponse({ status: "ok" }, "hospital"), /results array/);
});
