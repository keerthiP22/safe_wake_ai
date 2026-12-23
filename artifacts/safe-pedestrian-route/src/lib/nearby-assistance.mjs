export const ASSISTANCE_CATEGORIES = ["police", "hospital", "pharmacy", "transport"] as const;

export function isAssistanceCategory(value) {
  return typeof value === "string" && ASSISTANCE_CATEGORIES.includes(value.trim().toLowerCase());
}

export function buildNearbyAssistanceUrl({
  latitude,
  longitude,
  category,
  radiusM = 3000,
  limit = 50,
}) {
  if (!Number.isFinite(latitude) || latitude < -90 || latitude > 90) {
    throw new RangeError("Latitude must be a finite value between -90 and 90.");
  }
  if (!Number.isFinite(longitude) || longitude < -180 || longitude > 180) {
    throw new RangeError("Longitude must be a finite value between -180 and 180.");
  }
  if (!isAssistanceCategory(category)) {
    throw new TypeError("Choose police, hospital, pharmacy or transport.");
  }
  if (!Number.isInteger(radiusM) || radiusM < 250 || radiusM > 5000) {
    throw new RangeError("Search radius must be between 250 and 5000 metres.");
  }
  if (!Number.isInteger(limit) || limit < 1 || limit > 200) {
    throw new RangeError("Result limit must be between 1 and 200.");
  }

  const params = new URLSearchParams({
    latitude: String(latitude),
    longitude: String(longitude),
    radius_m: String(radiusM),
    limit: String(limit),
    category: category.trim().toLowerCase(),
  });
  return `/api/nearby?${params.toString()}`;
}

export function normalizeNearbyAssistanceResponse(payload, expectedCategory) {
  const raw = Array.isArray(payload) ? payload : payload?.results;
  if (!Array.isArray(raw)) {
    throw new TypeError("Nearby assistance response did not contain a results array.");
  }

  return raw.flatMap((item) => {
    if (!item || typeof item !== "object") return [];
    const placeName = item.place_name ?? item.name ?? item.tags?.["name:en"] ?? item.tags?.name;
    const latitude = Number(item.latitude ?? item.lat);
    const longitude = Number(item.longitude ?? item.lon);
    const distanceM = Number(item.distance_m);
    const assistanceCategory = item.assistance_category;

    if (
      typeof placeName !== "string" ||
      !placeName.trim() ||
      !Number.isFinite(latitude) ||
      latitude < -90 || latitude > 90 ||
      !Number.isFinite(longitude) ||
      longitude < -180 || longitude > 180 ||
      !Number.isFinite(distanceM) ||
      distanceM < 0 ||
      assistanceCategory !== expectedCategory
    ) {
      return [];
    }

    return [{
      place_name: placeName.trim(),
      latitude,
      longitude,
      distance_m: distanceM,
      distance_km: Number.isFinite(Number(item.distance_km))
        ? Number(item.distance_km)
        : distanceM / 1000,
      category: String(item.category ?? ""),
      type: String(item.type ?? ""),
      assistance_category: assistanceCategory,
      tags: item.tags && typeof item.tags === "object" ? item.tags : {},
      osm_type: String(item.osm_type ?? ""),
      osm_id: Number.isInteger(Number(item.osm_id)) ? Number(item.osm_id) : null,
      source: String(item.source ?? "OpenStreetMap"),
    }];
  }).sort((a, b) => a.distance_m - b.distance_m);
}
