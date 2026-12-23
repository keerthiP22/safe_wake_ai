export type JourneySummary = {
  routeId: string;
  routeIds: string[];
  rerouteCount: number;
  destinationLabel: string;
  startedAt: number;
  endedAt: number;
  wallClockElapsedMs: number;
  activeDurationMs: number;
  distanceTravelledM: number;
  currentRouteLengthM: number;
  currentRouteProgressPercent: number;
  gpsStatus: string;
  lastFixAt: number | null;
  lastFixAccuracyM: number | null;
};

export function createJourneySummary(
  journey: import("./journey.mjs").JourneyState,
  endedAt?: number,
  gpsStatus?: string,
): JourneySummary | null;

export function formatJourneySummaryText(summary: JourneySummary | null | undefined): string;
