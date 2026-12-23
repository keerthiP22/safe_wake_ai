import { routeGeometryLengthMeters } from "./journey.mjs";

function finiteNonNegative(value) {
  return Number.isFinite(value) && value >= 0 ? value : 0;
}

function formatDestination(destination) {
  if (!destination) return "Not recorded";
  const name = typeof destination.place_name === "string" ? destination.place_name.trim() : "";
  const coordinates = Number.isFinite(destination.latitude) && Number.isFinite(destination.longitude)
    ? `(${destination.latitude.toFixed(6)}, ${destination.longitude.toFixed(6)})`
    : "";
  return [name || "Unnamed destination", coordinates].filter(Boolean).join(" ");
}

export function createJourneySummary(journey, endedAt = Date.now(), gpsStatus = "unknown") {
  if (
    !journey
    || !journey.route
    || !journey.route.geometry
    || !Number.isFinite(journey.startedAt)
    || journey.startedAt <= 0
    || !Number.isFinite(endedAt)
    || endedAt < journey.startedAt
  ) {
    return null;
  }

  const routeLengthM = routeGeometryLengthMeters(journey.route.geometry);
  const currentProgressM = Math.min(routeLengthM, finiteNonNegative(journey.progressM));
  const segments = Array.isArray(journey.completedSegments)
    ? journey.completedSegments.filter((segment) =>
        segment
        && typeof segment.routeId === "string"
        && segment.routeId.length > 0
        && Number.isFinite(segment.distanceTravelledM)
        && segment.distanceTravelledM >= 0)
    : [];
  const completedDistanceM = segments.reduce((total, segment) => total + segment.distanceTravelledM, 0);
  const activeDurationMs = finiteNonNegative(journey.activeDurationMs)
    + (journey.status === "active" && Number.isFinite(journey.activeSince)
      ? Math.max(0, endedAt - journey.activeSince)
      : 0);
  const lastFix = journey.lastKnownFix ?? journey.latestFix ?? null;
  const routeIds = [...segments.map((segment) => segment.routeId), journey.route.route_id];

  return {
    routeId: journey.route.route_id,
    routeIds,
    rerouteCount: segments.length,
    destinationLabel: formatDestination(journey.route.destination),
    startedAt: journey.startedAt,
    endedAt,
    wallClockElapsedMs: Math.max(0, endedAt - journey.startedAt),
    activeDurationMs,
    distanceTravelledM: completedDistanceM + currentProgressM,
    currentRouteLengthM: routeLengthM,
    currentRouteProgressPercent: routeLengthM > 0 ? Math.min(100, (currentProgressM / routeLengthM) * 100) : 0,
    gpsStatus: String(gpsStatus || "unknown"),
    lastFixAt: Number.isFinite(lastFix?.timestamp) ? lastFix.timestamp : null,
    lastFixAccuracyM: Number.isFinite(lastFix?.accuracy) && lastFix.accuracy >= 0 ? lastFix.accuracy : null,
  };
}

export function formatJourneySummaryText(summary) {
  if (!summary) return "";
  const distance = summary.distanceTravelledM >= 1000
    ? `${(summary.distanceTravelledM / 1000).toFixed(2)} km`
    : `${Math.round(summary.distanceTravelledM)} m`;
  const duration = (milliseconds) => {
    const totalSeconds = Math.floor(Math.max(0, milliseconds) / 1000);
    const hours = Math.floor(totalSeconds / 3600);
    const minutes = Math.floor((totalSeconds % 3600) / 60);
    const seconds = totalSeconds % 60;
    return hours > 0
      ? `${hours}h ${minutes}m ${seconds}s`
      : `${minutes}m ${seconds}s`;
  };
  return [
    "SafeWalk AI — Journey Summary",
    `Destination: ${summary.destinationLabel}`,
    `Routes used: ${summary.routeIds.join(" → ")}`,
    `Reroutes: ${summary.rerouteCount}`,
    `GPS-projected distance travelled: ${distance}`,
    `Time marked active (pauses excluded): ${duration(summary.activeDurationMs)}`,
    `Total elapsed clock time: ${duration(summary.wallClockElapsedMs)}`,
    `Final route progress: ${summary.currentRouteProgressPercent.toFixed(0)}%`,
    `GPS status at end: ${summary.gpsStatus}`,
    `Last GPS fix: ${summary.lastFixAt === null ? "Not available" : new Date(summary.lastFixAt).toISOString()}`,
    `Last GPS accuracy: ${summary.lastFixAccuracyM === null ? "Not available" : `±${Math.round(summary.lastFixAccuracyM)} m`}`,
    "",
    "Distance is estimated from accepted GPS projections along route geometry, not a raw odometer track.",
    "Time marked active excludes explicit pauses but is not a measurement of continuous walking.",
    "This summary was held in page memory and was not uploaded to a server.",
  ].join("\n");
}
