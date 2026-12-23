export type AssistanceCategory = "police" | "hospital" | "pharmacy" | "transport";

export type NearbyAssistancePlace = {
  place_name: string;
  latitude: number;
  longitude: number;
  distance_m: number;
  distance_km: number;
  category: string;
  type: string;
  assistance_category: AssistanceCategory;
  tags: Record<string, unknown>;
  osm_type: string;
  osm_id: number | null;
  source: string;
};

export const ASSISTANCE_CATEGORIES: readonly AssistanceCategory[];
export function isAssistanceCategory(value: unknown): value is AssistanceCategory;
export function buildNearbyAssistanceUrl(options: {
  latitude: number;
  longitude: number;
  category: AssistanceCategory;
  radiusM?: number;
  limit?: number;
}): string;
export function normalizeNearbyAssistanceResponse(
  payload: unknown,
  expectedCategory: AssistanceCategory,
): NearbyAssistancePlace[];
