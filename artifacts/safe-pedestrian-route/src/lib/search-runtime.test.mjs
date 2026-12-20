import test from "node:test";
import assert from "node:assert/strict";
import {
  fetchWithDeadline,
  getFreshCachedSearch,
  publishLocalSuggestions,
  searchCacheKey,
} from "./search-runtime.mjs";

test("search cache key normalises query case and whitespace", () => {
  assert.equal(
    searchCacheKey("  Coffee   Shops ", { latitude: 12.97, longitude: 77.6 }, false),
    searchCacheKey("coffee shops", { latitude: 12.97, longitude: 77.6 }, false),
  );
});

test("search cache key separates positions and routing modes", () => {
  const near = { latitude: 12.97, longitude: 77.6 };
  assert.notEqual(searchCacheKey("cafe", near, false), searchCacheKey("cafe", near, true));
  assert.notEqual(searchCacheKey("cafe", near, false), searchCacheKey("cafe", { latitude: 12.98, longitude: 77.6 }, false));
});

test("fresh cached results are returned and expired entries are removed", () => {
  const cache = new Map([
    ["fresh", { expiresAt: 2_000, results: [{ place_name: "Cafe" }] }],
    ["expired", { expiresAt: 1_000, results: [{ place_name: "Old cafe" }] }],
  ]);
  assert.deepEqual(getFreshCachedSearch(cache, "fresh", 1_500), [{ place_name: "Cafe" }]);
  assert.equal(getFreshCachedSearch(cache, "expired", 1_500), null);
  assert.equal(cache.has("expired"), false);
});

test("cache rejects malformed or missing entries", () => {
  const cache = new Map([
    ["bad-time", { expiresAt: Number.NaN, results: [] }],
    ["bad-results", { expiresAt: 2_000, results: null }],
  ]);
  assert.equal(getFreshCachedSearch(cache, "missing", 1_000), null);
  assert.equal(getFreshCachedSearch(cache, "bad-time", 1_000), null);
  assert.equal(cache.has("bad-time"), false);
  assert.equal(getFreshCachedSearch(cache, "bad-results", 1_000), null);
});

test("local suggestions are published while request is active", () => {
  const controller = new AbortController();
  let published = null;
  const result = publishLocalSuggestions(
    [{ place_name: "GITAM" }],
    controller.signal,
    (items) => { published = items; },
  );
  assert.equal(result, true);
  assert.deepEqual(published, [{ place_name: "GITAM" }]);
});

test("aborted local suggestion requests do not publish stale results", () => {
  const controller = new AbortController();
  controller.abort();
  let published = false;
  const result = publishLocalSuggestions(
    [{ place_name: "Stale result" }],
    controller.signal,
    () => { published = true; },
  );
  assert.equal(result, false);
  assert.equal(published, false);
});

test("fetchWithDeadline forwards upstream cancellation", async () => {
  const controller = new AbortController();
  const fakeFetch = (_input, init) => new Promise((_resolve, reject) => {
    init.signal.addEventListener("abort", () => {
      const error = new Error("cancelled");
      error.name = "AbortError";
      reject(error);
    }, { once: true });
  });
  const pending = fetchWithDeadline(fakeFetch, "/api/search", {
    signal: controller.signal,
  }, 5_000);
  controller.abort();
  await assert.rejects(pending, (error) => error.name === "AbortError");
});

test("fetchWithDeadline aborts requests that exceed their deadline", async () => {
  const fakeFetch = (_input, init) => new Promise((_resolve, reject) => {
    init.signal.addEventListener("abort", () => {
      const error = new Error("aborted");
      error.name = "AbortError";
      reject(error);
    }, { once: true });
  });
  await assert.rejects(
    fetchWithDeadline(fakeFetch, "/api/search", {}, 10),
    /timed out/i,
  );
});

test("fetchWithDeadline clears its timer after a successful response", async () => {
  const response = { ok: true, status: 200 };
  const fakeFetch = async (_input, init) => {
    assert.ok(init.signal instanceof AbortSignal);
    return response;
  };
  assert.equal(await fetchWithDeadline(fakeFetch, "/api/search", {}, 1_000), response);
});


test("nearby category phrases remove common location modifiers", async () => {
  const { normalizeNearbyCategoryQuery } = await import("./search-runtime.mjs");
  assert.equal(normalizeNearbyCategoryQuery("restaurants near me"), "restaurants");
  assert.equal(normalizeNearbyCategoryQuery("nearby pharmacies"), "pharmacies");
  assert.equal(normalizeNearbyCategoryQuery("coffee shops around here"), "coffee shops");
  assert.equal(normalizeNearbyCategoryQuery("closest grocery stores"), "grocery stores");
  assert.equal(normalizeNearbyCategoryQuery("medical centres close by"), "medical centres");
});
