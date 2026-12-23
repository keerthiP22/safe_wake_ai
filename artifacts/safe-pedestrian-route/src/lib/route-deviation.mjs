const EARTH_RADIUS_M = 6_371_008.8;

export const DEVIATION_ACCURACY_LIMIT_M = 30;
export const OFF_ROUTE_THRESHOLD_M = 50;
export const REJOIN_THRESHOLD_M = 35;
export const REQUIRED_OFF_ROUTE_READINGS = 3;
export const REQUIRED_REJOIN_READINGS = 2;

const toRad = (value) => value * Math.PI / 180;

function haversineMeters(a, b) {
  const lat1 = toRad(a.latitude);
  const lat2 = toRad(b.latitude);
  const dLat = lat2 - lat1;
  const dLon = toRad(b.longitude - a.longitude);
  const h = Math.sin(dLat / 2) ** 2
    + Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLon / 2) ** 2;
  return 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(h)));
}

function validRouteCoordinates(geometry) {
  if (geometry?.type !== "LineString" || !Array.isArray(geometry.coordinates) || geometry.coordinates.length < 2) return null;
  const result = [];
  for (const pair of geometry.coordinates) {
    if (!Array.isArray(pair) || pair.length < 2) return null;
    const longitude = Number(pair[0]);
    const latitude = Number(pair[1]);
    if (!Number.isFinite(longitude) || !Number.isFinite(latitude)
      || longitude < -180 || longitude > 180 || latitude < -90 || latitude > 90) return null;
    result.push({ latitude, longitude });
  }
  return result;
}

function localMeters(point, origin) {
  const referenceLatitude = toRad((point.latitude + origin.latitude) / 2);
  return {
    x: toRad(point.longitude - origin.longitude) * EARTH_RADIUS_M * Math.cos(referenceLatitude),
    y: toRad(point.latitude - origin.latitude) * EARTH_RADIUS_M,
  };
}

/**
 * Measures distance to the entire route geometry, independent of saved progress.
 * This is deliberately separate from monotonic journey-progress projection so
 * walking backwards along the route is not mistaken for route deviation.
 */
export function measureDistanceFromRoute(geometry, fix) {
  const coordinates = validRouteCoordinates(geometry);
  const latitude = Number(fix?.latitude);
  const longitude = Number(fix?.longitude);
  if (!coordinates || !Number.isFinite(latitude) || !Number.isFinite(longitude)
    || latitude < -90 || latitude > 90 || longitude < -180 || longitude > 180) {
    return { valid: false, distanceFromRouteM: null, progressM: null };
  }

  let cumulativeM = 0;
  let bestDistanceM = Infinity;
  let bestProgressM = 0;

  for (let i = 1; i < coordinates.length; i++) {
    const start = coordinates[i - 1];
    const end = coordinates[i];
    const segmentLengthM = haversineMeters(start, end);
    const a = localMeters(start, { latitude, longitude });
    const b = localMeters(end, { latitude, longitude });
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const denominator = dx * dx + dy * dy;
    const rawT = denominator > 0 ? -((a.x * dx) + (a.y * dy)) / denominator : 0;
    const t = Math.max(0, Math.min(1, rawT));
    const distanceM = Math.hypot(a.x + t * dx, a.y + t * dy);

    if (distanceM < bestDistanceM) {
      bestDistanceM = distanceM;
      bestProgressM = cumulativeM + t * segmentLengthM;
    }
    cumulativeM += segmentLengthM;
  }

  return Number.isFinite(bestDistanceM)
    ? { valid: true, distanceFromRouteM: bestDistanceM, progressM: bestProgressM }
    : { valid: false, distanceFromRouteM: null, progressM: null };
}

export function createRouteDeviationState() {
  return {
    status: "on_route",
    consecutiveOffRouteReadings: 0,
    consecutiveRejoinReadings: 0,
    lastFixTimestamp: null,
    distanceFromRouteM: null,
    deviationCount: 0,
  };
}

/**
 * Updates a debounced deviation state. A low-accuracy, malformed or out-of-order
 * GPS fix is ignored and cannot trigger or clear a deviation.
 */
export function updateRouteDeviation(state, geometry, fix, options = {}) {
  const current = state ?? createRouteDeviationState();
  const accuracy = Number(fix?.accuracy);
  const timestamp = Number(fix?.timestamp);
  const maxAccuracyM = options.maxAccuracyM ?? DEVIATION_ACCURACY_LIMIT_M;
  const offRouteThresholdM = options.offRouteThresholdM ?? OFF_ROUTE_THRESHOLD_M;
  const rejoinThresholdM = options.rejoinThresholdM ?? REJOIN_THRESHOLD_M;
  const requiredOffRouteReadings = options.requiredOffRouteReadings ?? REQUIRED_OFF_ROUTE_READINGS;
  const requiredRejoinReadings = options.requiredRejoinReadings ?? REQUIRED_REJOIN_READINGS;

  if (!Number.isFinite(accuracy) || accuracy < 0 || accuracy > maxAccuracyM
    || !Number.isFinite(timestamp) || timestamp <= 0) {
    return { state: current, measurement: null, event: null, ignored: true, reason: "gps_accuracy_or_timestamp_invalid" };
  }
  if (current.lastFixTimestamp !== null && timestamp <= current.lastFixTimestamp) {
    return { state: current, measurement: null, event: null, ignored: true, reason: "gps_fix_out_of_order" };
  }

  const measurement = measureDistanceFromRoute(geometry, fix);
  if (!measurement.valid) {
    return { state: current, measurement, event: null, ignored: true, reason: "route_geometry_invalid" };
  }

  const distance = measurement.distanceFromRouteM;
  const next = {
    ...current,
    lastFixTimestamp: timestamp,
    distanceFromRouteM: distance,
  };

  if (current.status === "on_route") {
    if (distance > offRouteThresholdM) {
      next.status = "suspected";
      next.consecutiveOffRouteReadings = 1;
      next.consecutiveRejoinReadings = 0;
    }
  } else if (current.status === "suspected") {
    if (distance > offRouteThresholdM) {
      next.consecutiveOffRouteReadings = current.consecutiveOffRouteReadings + 1;
      if (next.consecutiveOffRouteReadings >= requiredOffRouteReadings) {
        next.status = "deviated";
        next.deviationCount = current.deviationCount + 1;
        next.consecutiveRejoinReadings = 0;
        return { state: next, measurement, event: "deviation_confirmed", ignored: false, reason: null };
      }
    } else if (distance <= rejoinThresholdM) {
      next.status = "on_route";
      next.consecutiveOffRouteReadings = 0;
      next.consecutiveRejoinReadings = 0;
    }
  } else if (current.status === "deviated") {
    if (distance <= rejoinThresholdM) {
      next.consecutiveRejoinReadings = current.consecutiveRejoinReadings + 1;
      if (next.consecutiveRejoinReadings >= requiredRejoinReadings) {
        next.status = "on_route";
        next.consecutiveOffRouteReadings = 0;
        next.consecutiveRejoinReadings = 0;
        return { state: next, measurement, event: "route_rejoined", ignored: false, reason: null };
      }
    } else {
      next.consecutiveRejoinReadings = 0;
    }
  }

  return { state: next, measurement, event: null, ignored: false, reason: null };
}
