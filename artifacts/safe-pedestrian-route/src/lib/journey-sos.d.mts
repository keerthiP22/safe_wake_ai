import type { JourneyFix, JourneyRoute } from "./journey.mjs";

export const JOURNEY_SOS_MAX_FIX_AGE_MS: number;
export const JOURNEY_SOS_MAX_ACCURACY_M: number;

export type JourneySOSShareStatus = "fresh" | "stale" | "low_accuracy" | "unavailable";

export type JourneySOSSharePayload = {
  status: JourneySOSShareStatus;
  reason: string;
  mapUrl: string | null;
  message: string | null;
  ageMs: number | null;
  accuracyM: number | null;
};

export function createJourneySOSSharePayload(
  fix: JourneyFix | null | undefined,
  destination?: JourneyRoute["destination"] | null,
  now?: number,
  maxAgeMs?: number,
): JourneySOSSharePayload;
