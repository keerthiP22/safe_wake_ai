const EARTH_RADIUS_M = 6_371_008.8;
export const MAX_PROGRESS_ACCURACY_M = 50;
export const MAX_GPS_FIX_AGE_MS = 30_000;
const SNAPSHOT_KEY = "safewalk.journey.snapshot.v1";

function toRad(value) { return value * Math.PI / 180; }

export function haversineMeters(a, b) {
  const lat1 = toRad(a.latitude);
  const lat2 = toRad(b.latitude);
  const dLat = lat2 - lat1;
  const dLon = toRad(b.longitude - a.longitude);
  const h = Math.sin(dLat / 2) ** 2
    + Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLon / 2) ** 2;
  return 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(h)));
}

function validCoordinates(geometry) {
  if (geometry?.type !== "LineString" || !Array.isArray(geometry.coordinates) || geometry.coordinates.length < 2) return null;
  const coordinates = [];
  for (const pair of geometry.coordinates) {
    if (!Array.isArray(pair) || pair.length < 2) return null;
    const longitude = Number(pair[0]);
    const latitude = Number(pair[1]);
    if (!Number.isFinite(longitude) || !Number.isFinite(latitude) || longitude < -180 || longitude > 180 || latitude < -90 || latitude > 90) return null;
    coordinates.push({ latitude, longitude });
  }
  return coordinates;
}

export function routeGeometryLengthMeters(geometry) {
  const coordinates = validCoordinates(geometry);
  if (!coordinates) return 0;
  let total = 0;
  for (let i = 1; i < coordinates.length; i++) total += haversineMeters(coordinates[i - 1], coordinates[i]);
  return total;
}

export function normalizeGpsFix(position, now = Date.now(), maxAgeMs = MAX_GPS_FIX_AGE_MS) {
  const latitude = Number(position?.coords?.latitude);
  const longitude = Number(position?.coords?.longitude);
  const accuracy = Number(position?.coords?.accuracy);
  const timestamp = Number(position?.timestamp);
  if (!Number.isFinite(latitude) || !Number.isFinite(longitude) || latitude < -90 || latitude > 90 || longitude < -180 || longitude > 180 || !Number.isFinite(accuracy) || accuracy < 0 || !Number.isFinite(timestamp) || timestamp <= 0) {
    return { ok: false, status: "invalid", reason: "The device returned an invalid location fix." };
  }
  const ageMs = now - timestamp;
  if (ageMs > maxAgeMs || ageMs < -5_000) {
    return { ok: false, status: "stale", reason: "The device location is stale; waiting for a fresh GPS fix." };
  }
  return {
    ok: true,
    status: accuracy <= MAX_PROGRESS_ACCURACY_M ? "accurate" : "low_accuracy",
    fix: { latitude, longitude, accuracy, timestamp },
  };
}

export function hasProgressAccuracy(fix) {
  return Number.isFinite(fix?.accuracy) && fix.accuracy <= MAX_PROGRESS_ACCURACY_M;
}

export function isPlausibleGpsUpdate(previous, next, maxSpeedMps = 8) {
  if (!previous || !next) return true;
  if (next.timestamp < previous.timestamp) return false;
  const elapsed = Math.max(0, (next.timestamp - previous.timestamp) / 1000);
  const displacement = haversineMeters(previous, next);
  if (displacement <= 2) return true;
  const accuracyAllowance = (Number(previous.accuracy) || 0) + (Number(next.accuracy) || 0);
  return displacement <= Math.max(35, elapsed * maxSpeedMps + accuracyAllowance);
}

function localMeters(point, origin) {
  const referenceLatitude = toRad((point.latitude + origin.latitude) / 2);
  return {
    x: toRad(point.longitude - origin.longitude) * EARTH_RADIUS_M * Math.cos(referenceLatitude),
    y: toRad(point.latitude - origin.latitude) * EARTH_RADIUS_M,
  };
}

export function projectLocationOntoRoute(geometry, fix, previousProgressM = 0) {
  const coordinates = validCoordinates(geometry);
  if (!coordinates) return { accepted: false, progressM: Math.max(0, previousProgressM), routeLengthM: 0, fraction: 0, distanceFromRouteM: null };
  const segmentLengths = [];
  let routeLengthM = 0;
  for (let i = 1; i < coordinates.length; i++) {
    const length = haversineMeters(coordinates[i - 1], coordinates[i]);
    segmentLengths.push(length);
    routeLengthM += length;
  }
  if (!(routeLengthM > 0)) return { accepted: false, progressM: Math.max(0, previousProgressM), routeLengthM, fraction: 0, distanceFromRouteM: null };

  const previous = Math.max(0, Math.min(routeLengthM, Number(previousProgressM) || 0));
  let cumulative = 0;
  let best = null;
  for (let i = 0; i < segmentLengths.length; i++) {
    const length = segmentLengths[i];
    const start = coordinates[i];
    const end = coordinates[i + 1];
    const a = localMeters(start, fix);
    const b = localMeters(end, fix);
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const denom = dx * dx + dy * dy;
    const rawT = denom > 0 ? -((a.x * dx) + (a.y * dy)) / denom : 0;
    const minT = Math.max(0, Math.min(1, (previous - cumulative) / Math.max(length, 0.001)));
    const t = Math.max(minT, Math.max(0, Math.min(1, rawT)));
    const distance = Math.hypot(a.x + t * dx, a.y + t * dy);
    const progressM = cumulative + t * length;
    if (!best || distance < best.distanceFromRouteM || (distance === best.distanceFromRouteM && progressM > best.progressM)) best = { distanceFromRouteM: distance, progressM };
    cumulative += length;
  }
  const maxOffset = Math.min(100, Math.max(40, (Number(fix.accuracy) || 0) * 1.5));
  const accepted = Boolean(best && best.distanceFromRouteM <= maxOffset);
  const progressM = accepted ? Math.max(previous, best.progressM) : previous;
  return { accepted, progressM, routeLengthM, fraction: progressM / routeLengthM, distanceFromRouteM: best?.distanceFromRouteM ?? null };
}

export function calculateJourneyProgress(route, progressM) {
  const routeLengthM = routeGeometryLengthMeters(route?.geometry);
  const fraction = routeLengthM > 0 ? Math.max(0, Math.min(1, (Number(progressM) || 0) / routeLengthM)) : 0;
  const routeDistanceM = Number.isFinite(route?.distance_m) && route.distance_m >= 0 ? route.distance_m : routeLengthM;
  const durationS = Number.isFinite(route?.duration_s) && route.duration_s >= 0 ? route.duration_s : null;
  return {
    routeLengthM,
    fraction,
    percentComplete: fraction * 100,
    distanceTravelledM: Math.max(0, Math.min(routeLengthM, Number(progressM) || 0)),
    remainingDistanceM: Math.max(0, routeDistanceM * (1 - fraction)),
    remainingDurationS: durationS === null ? null : durationS * (1 - fraction),
    estimateBasis: "original route distance and duration; no measured walking speed",
  };
}

export function createIdleJourney() {
  return {
    status: "idle",
    route: null,
    startedAt: null,
    progressM: 0,
    latestFix: null,
    lastKnownFix: null,
    activeDurationMs: 0,
    activeSince: null,
    completedSegments: [],
    error: null,
  };
}

function getActiveDurationMs(state, now) {
  const accumulated = Number.isFinite(state.activeDurationMs) && state.activeDurationMs >= 0
    ? state.activeDurationMs
    : 0;
  const activeElapsed = state.status === "active" && Number.isFinite(state.activeSince)
    ? Math.max(0, now - state.activeSince)
    : 0;
  return accumulated + activeElapsed;
}

export function transitionJourney(current, action, routeOrError = null, now = Date.now()) {
  const state = current ?? createIdleJourney();
  if (action === "start") {
    if (!["idle", "ended"].includes(state.status)) throw new Error("End the active journey before starting another route.");
    if (!routeOrError?.route_id || !validCoordinates(routeOrError.geometry)) throw new Error("A route with valid LineString geometry is required to start a journey.");
    return {
      status: "active",
      completedSegments: [
        ...(Array.isArray(state.completedSegments) ? state.completedSegments : []),
        {
          routeId: state.route.route_id,
          distanceTravelledM: Math.min(
            routeGeometryLengthMeters(state.route.geometry),
            Math.max(0, Number(state.progressM) || 0),
          ),
        },
      ],
      route: {
        route_id: String(routeOrError.route_id),
        rank: routeOrError.rank,
        distance_m: routeOrError.distance_m,
        duration_s: routeOrError.duration_s,
        ...(routeOrError.destination
          && Number.isFinite(Number(routeOrError.destination.latitude))
          && Number.isFinite(Number(routeOrError.destination.longitude))
          ? { destination: {
              latitude: Number(routeOrError.destination.latitude),
              longitude: Number(routeOrError.destination.longitude),
              ...(typeof routeOrError.destination.place_name === "string" ? { place_name: routeOrError.destination.place_name } : {}),
            } }
          : {}),
        geometry: { type: "LineString", coordinates: routeOrError.geometry.coordinates.map((pair) => [Number(pair[0]), Number(pair[1])]) },
      },
      startedAt: now,
      progressM: 0,
      latestFix: null,
      lastKnownFix: null,
      activeDurationMs: 0,
      activeSince: now,
      completedSegments: [],
      error: null,
    };
  }
  if (action === "reroute") {
    if (state.status !== "active") throw new Error("Only an active journey can be rerouted.");
    if (!routeOrError?.route_id || !validCoordinates(routeOrError.geometry)) throw new Error("A replacement route with valid LineString geometry is required.");
    const destination = state.route?.destination ?? routeOrError.destination ?? null;
    return {
      ...state,
      route: {
        route_id: String(routeOrError.route_id),
        rank: routeOrError.rank,
        distance_m: routeOrError.distance_m,
        duration_s: routeOrError.duration_s,
        ...(destination ? { destination } : {}),
        geometry: { type: "LineString", coordinates: routeOrError.geometry.coordinates.map((pair) => [Number(pair[0]), Number(pair[1])]) },
      },
      progressM: 0,
      error: null,
    };
  }
  if (action === "pause") {
    if (state.status !== "active") throw new Error("Only an active journey can be paused.");
    return {
      ...state,
      status: "paused",
      latestFix: null,
      activeDurationMs: getActiveDurationMs(state, now),
      activeSince: null,
      error: null,
    };
  }
  if (action === "resume") {
    if (state.status !== "paused") throw new Error("Only a paused journey can be resumed.");
    return { ...state, status: "active", latestFix: null, activeSince: now, error: null };
  }
  if (action === "end") {
    if (!["active", "paused"].includes(state.status)) throw new Error("There is no active journey to end.");
    return {
      ...state,
      status: "ended",
      latestFix: null,
      activeDurationMs: getActiveDurationMs(state, now),
      activeSince: null,
      error: null,
    };
  }
  if (action === "gps_error") {
    return {
      ...state,
      status: "paused",
      latestFix: null,
      activeDurationMs: getActiveDurationMs(state, now),
      activeSince: null,
      error: String(routeOrError?.message ?? "GPS tracking was interrupted."),
    };
  }
  throw new Error(`Unsupported journey action: ${action}`);
}

export function watchGeolocation(geolocation, onPosition, onError, options = {}) {
  if (!geolocation || typeof geolocation.watchPosition !== "function") throw new Error("Browser geolocation is unavailable.");
  const watchId = geolocation.watchPosition(onPosition, onError, {
    enableHighAccuracy: true,
    timeout: 15_000,
    maximumAge: 3_000,
    ...options,
  });
  let stopped = false;
  return () => {
    if (stopped) return;
    stopped = true;
    if (typeof geolocation.clearWatch === "function") geolocation.clearWatch(watchId);
  };
}

function resolveStorage(storage) {
  if (storage) return storage;
  try { return globalThis.sessionStorage ?? null; } catch { return null; }
}

export function saveJourneySnapshot(journey, storage, now = Date.now()) {
  const target = resolveStorage(storage);
  if (!target || !journey || !["active", "paused"].includes(journey.status) || !journey.route || !validCoordinates(journey.route.geometry)) return false;
  const snapshot = {
    version: 1,
    savedAt: now,
    status: journey.status,
    route: journey.route,
    startedAt: journey.startedAt,
    progressM: Math.max(0, Number(journey.progressM) || 0),
    activeDurationMs: getActiveDurationMs(journey, now),
    completedSegments: (Array.isArray(journey.completedSegments) ? journey.completedSegments : [])
      .filter((segment) => typeof segment?.routeId === "string"
        && segment.routeId.length > 0
        && Number.isFinite(segment.distanceTravelledM)
        && segment.distanceTravelledM >= 0)
      .map((segment) => ({
        routeId: segment.routeId,
        distanceTravelledM: segment.distanceTravelledM,
      })),
  };
  try {
    target.setItem(SNAPSHOT_KEY, JSON.stringify(snapshot));
    return true;
  } catch {
    return false;
  }
}

export function restoreJourneySnapshot(storage, now = Date.now(), maxAgeMs = 12 * 60 * 60 * 1000) {
  const target = resolveStorage(storage);
  if (!target) return null;
  try {
    const raw = target.getItem(SNAPSHOT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    const valid = parsed?.version === 1 && ["active", "paused"].includes(parsed.status) && parsed.route?.route_id && validCoordinates(parsed.route.geometry)
      && Number.isFinite(parsed.startedAt) && parsed.startedAt > 0 && Number.isFinite(parsed.savedAt)
      && Number.isFinite(parsed.progressM) && parsed.progressM >= 0 && parsed.progressM <= routeGeometryLengthMeters(parsed.route.geometry) + 100
      && (parsed.activeDurationMs === undefined || (Number.isFinite(parsed.activeDurationMs) && parsed.activeDurationMs >= 0))
      && (parsed.completedSegments === undefined || (Array.isArray(parsed.completedSegments)
        && parsed.completedSegments.every((segment) => typeof segment?.routeId === "string"
          && segment.routeId.length > 0
          && Number.isFinite(segment.distanceTravelledM)
          && segment.distanceTravelledM >= 0)))
      && now >= parsed.savedAt && now - parsed.savedAt <= maxAgeMs;
    if (!valid) {
      target.removeItem(SNAPSHOT_KEY);
      return null;
    }
    // GPS position is deliberately not persisted. Restored sessions require explicit resume.
    return {
      status: "paused",
      route: parsed.route,
      startedAt: parsed.startedAt,
      progressM: parsed.progressM,
      latestFix: null,
      lastKnownFix: null,
      activeDurationMs: parsed.activeDurationMs ?? 0,
      activeSince: null,
      completedSegments: parsed.completedSegments ?? [],
      error: null,
    };
  } catch {
    try { target.removeItem(SNAPSHOT_KEY); } catch {}
    return null;
  }
}

export function clearJourneySnapshot(storage) {
  const target = resolveStorage(storage);
  if (!target) return false;
  try { target.removeItem(SNAPSHOT_KEY); return true; } catch { return false; }
}
