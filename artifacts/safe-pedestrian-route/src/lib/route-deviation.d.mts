export type RouteDeviationStatus = "on_route" | "suspected" | "deviated";

export type RouteDeviationState = {
  status: RouteDeviationStatus;
  consecutiveOffRouteReadings: number;
  consecutiveRejoinReadings: number;
  lastFixTimestamp: number | null;
  distanceFromRouteM: number | null;
  deviationCount: number;
};

export const DEVIATION_ACCURACY_LIMIT_M: number;
export const OFF_ROUTE_THRESHOLD_M: number;
export const REJOIN_THRESHOLD_M: number;
export const REQUIRED_OFF_ROUTE_READINGS: number;
export const REQUIRED_REJOIN_READINGS: number;

export function measureDistanceFromRoute(
  geometry: { type: "LineString"; coordinates: [number, number][] } | null | undefined,
  fix: { latitude: number; longitude: number },
): { valid: boolean; distanceFromRouteM: number | null; progressM: number | null };

export function createRouteDeviationState(): RouteDeviationState;

export function updateRouteDeviation(
  state: RouteDeviationState | null | undefined,
  geometry: { type: "LineString"; coordinates: [number, number][] } | null | undefined,
  fix: { latitude: number; longitude: number; accuracy: number; timestamp: number },
  options?: {
    maxAccuracyM?: number;
    offRouteThresholdM?: number;
    rejoinThresholdM?: number;
    requiredOffRouteReadings?: number;
    requiredRejoinReadings?: number;
  },
): {
  state: RouteDeviationState;
  measurement: { valid: boolean; distanceFromRouteM: number | null; progressM: number | null } | null;
  event: "deviation_confirmed" | "route_rejoined" | null;
  ignored: boolean;
  reason: string | null;
};
