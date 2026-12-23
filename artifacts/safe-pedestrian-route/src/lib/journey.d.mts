export type JourneyFix = {
  latitude: number;
  longitude: number;
  accuracy: number;
  timestamp: number;
};

export type JourneyRoute = {
  route_id: string;
  rank?: number;
  distance_m?: number;
  duration_s?: number;
  destination?: { latitude: number; longitude: number; place_name?: string };
  geometry: { type: "LineString"; coordinates: [number, number][] };
};

export type JourneyCompletedSegment = {
  routeId: string;
  distanceTravelledM: number;
};

export type JourneyState = {
  status: "idle" | "active" | "paused" | "ended";
  route: JourneyRoute | null;
  startedAt: number | null;
  progressM: number;
  latestFix: JourneyFix | null;
  lastKnownFix: JourneyFix | null;
  activeDurationMs: number;
  activeSince: number | null;
  completedSegments: JourneyCompletedSegment[];
  error: string | null;
};

export const MAX_PROGRESS_ACCURACY_M: number;
export const MAX_GPS_FIX_AGE_MS: number;
export function haversineMeters(a: { latitude: number; longitude: number }, b: { latitude: number; longitude: number }): number;
export function routeGeometryLengthMeters(geometry: JourneyRoute["geometry"] | null | undefined): number;
export function normalizeGpsFix(position: GeolocationPosition, now?: number, maxAgeMs?: number): {ok: true; status: "accurate" | "low_accuracy"; fix: JourneyFix} | {ok: false; status: "invalid" | "stale"; reason: string};
export function hasProgressAccuracy(fix: JourneyFix | null | undefined): boolean;
export function isPlausibleGpsUpdate(previous: JourneyFix | null, next: JourneyFix, maxSpeedMps?: number): boolean;
export function projectLocationOntoRoute(geometry: JourneyRoute["geometry"], fix: JourneyFix, previousProgressM?: number): {accepted: boolean; progressM: number; routeLengthM: number; fraction: number; distanceFromRouteM: number | null};
export function calculateJourneyProgress(route: JourneyRoute, progressM: number): {routeLengthM: number; fraction: number; percentComplete: number; distanceTravelledM: number; remainingDistanceM: number; remainingDurationS: number | null; estimateBasis: string};
export function createIdleJourney(): JourneyState;
export function transitionJourney(current: JourneyState, action: "start" | "reroute", route: JourneyRoute, now?: number): JourneyState;
export function transitionJourney(current: JourneyState, action: "pause" | "resume" | "end", route?: null, now?: number): JourneyState;
export function transitionJourney(current: JourneyState, action: "gps_error", error: {message?: string}, now?: number): JourneyState;
export function watchGeolocation(geolocation: Pick<Geolocation, "watchPosition" | "clearWatch">, onPosition: PositionCallback, onError: PositionErrorCallback, options?: PositionOptions): () => void;
export function saveJourneySnapshot(journey: JourneyState, storage?: Storage, now?: number): boolean;
export function restoreJourneySnapshot(storage?: Storage, now?: number, maxAgeMs?: number): JourneyState | null;
export function clearJourneySnapshot(storage?: Storage): boolean;
