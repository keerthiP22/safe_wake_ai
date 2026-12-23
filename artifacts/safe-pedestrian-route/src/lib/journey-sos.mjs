export const JOURNEY_SOS_MAX_FIX_AGE_MS = 30_000;
export const JOURNEY_SOS_MAX_ACCURACY_M = 30;
const MAX_FUTURE_CLOCK_SKEW_MS = 5_000;

function isValidCoordinatePair(latitude, longitude) {
  return Number.isFinite(latitude)
    && Number.isFinite(longitude)
    && latitude >= -90
    && latitude <= 90
    && longitude >= -180
    && longitude <= 180;
}

function cleanLabel(value) {
  return String(value ?? "").replace(/[\\r\\n]+/g, " ").trim().slice(0, 120);
}

export function createJourneySOSSharePayload(
  fix,
  destination = null,
  now = Date.now(),
  maxAgeMs = JOURNEY_SOS_MAX_FIX_AGE_MS,
) {
  if (
    !fix
    || !isValidCoordinatePair(fix.latitude, fix.longitude)
    || !Number.isFinite(fix.timestamp)
    || fix.timestamp <= 0
  ) {
    return {
      status: "unavailable",
      reason: "No valid GPS position is available in this journey.",
      mapUrl: null,
      message: null,
      ageMs: null,
      accuracyM: null,
    };
  }

  const rawAgeMs = now - fix.timestamp;
  if (rawAgeMs < -MAX_FUTURE_CLOCK_SKEW_MS) {
    return {
      status: "unavailable",
      reason: "The GPS timestamp is ahead of the device clock. Refresh your location before sharing.",
      mapUrl: null,
      message: null,
      ageMs: null,
      accuracyM: Number.isFinite(fix.accuracy) ? fix.accuracy : null,
    };
  }

  const ageMs = Math.max(0, rawAgeMs);
  const accuracyM = Number.isFinite(fix.accuracy) && fix.accuracy >= 0
    ? fix.accuracy
    : null;
  const isStale = ageMs > maxAgeMs;
  const isLowAccuracy = accuracyM === null || accuracyM > JOURNEY_SOS_MAX_ACCURACY_M;
  const status = isStale ? "stale" : isLowAccuracy ? "low_accuracy" : "fresh";
  const latitude = fix.latitude.toFixed(6);
  const longitude = fix.longitude.toFixed(6);
  const mapUrl = `https://www.google.com/maps?q=${latitude},${longitude}`;
  const statusLabel = status === "stale"
    ? "LAST KNOWN LOCATION — GPS fix is older than 30 seconds"
    : status === "low_accuracy"
      ? "LOW ACCURACY — GPS uncertainty is over 30 metres or unavailable"
      : "FRESH GPS FIX";
  const destinationName = cleanLabel(destination?.place_name);
  const hasDestination = destination
    && isValidCoordinatePair(destination.latitude, destination.longitude);
  const destinationLine = hasDestination
    ? `Destination: ${destinationName || "Not named"} (${destination.latitude.toFixed(6)}, ${destination.longitude.toFixed(6)})`
    : null;

  const messageLines = [
    "SafeWalk AI — I need assistance. This location is being shared by me.",
    `Location: ${latitude}, ${longitude}`,
    `Map: ${mapUrl}`,
    `GPS status: ${statusLabel}`,
    `GPS accuracy: ${accuracyM === null ? "not reported" : `±${Math.round(accuracyM)} m`}`,
    `Recorded at: ${new Date(fix.timestamp).toISOString()}`,
    `Fix age: ${Math.round(ageMs / 1000)} seconds`,
  ];
  if (destinationLine) messageLines.push(destinationLine);

  return {
    status,
    reason: status === "stale"
      ? "This is the last known GPS position, not a live location."
      : status === "low_accuracy"
        ? "GPS accuracy is not sufficient to treat this as a precise position."
        : "Recent GPS fix with reported accuracy within 30 metres.",
    mapUrl,
    message: messageLines.join("\\n"),
    ageMs,
    accuracyM,
  };
}
