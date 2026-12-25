import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import {
  ArrowLeft,
  ArrowRight,
  Clock3,
  Crosshair,
  MapPin,
  Navigation,
  Pause,
  Play,
  Square,
  Route as RouteIcon,
  Search,
  Mic,
  MicOff,
  ShieldCheck,
  Sparkles,
  TriangleAlert,
  X,
} from "lucide-react";
import { Link } from "wouter";
import NearbyAssistancePanel from "@/components/nearby-assistance-panel";
import JourneyCheckInPanel from "@/components/journey-check-in-panel";
import JourneySOSPanel from "@/components/journey-sos-panel";
import JourneySummaryPanel from "@/components/journey-summary-panel";
import { createJourneySummary, type JourneySummary } from "@/lib/journey-summary.mjs";
import {
  fetchWithDeadline,
  getFreshCachedSearch,
  publishLocalSuggestions,
  normalizeNearbyCategoryQuery,
  searchCacheKey as buildSearchCacheKey,
} from "@/lib/search-runtime.mjs";
import {
  getSpeechRecognitionConstructor,
  normalizeSpeechTranscript,
} from "@/lib/voice-search.mjs";

import L from "leaflet";
import {
  MapContainer,
  Marker,
  Circle,
  CircleMarker,
  Polyline,
  Popup,
  TileLayer,
  useMap,
  useMapEvents,
} from "react-leaflet";

import "leaflet/dist/leaflet.css";
import {
  calculateJourneyProgress,
  clearJourneySnapshot,
  createIdleJourney,
  hasProgressAccuracy,
  isPlausibleGpsUpdate,
  normalizeGpsFix,
  projectLocationOntoRoute,
  restoreJourneySnapshot,
  saveJourneySnapshot,
  transitionJourney,
  watchGeolocation,
  type JourneyState,
} from "@/lib/journey.mjs";
import {
  createRouteDeviationState,
  updateRouteDeviation,
} from "@/lib/route-deviation.mjs";

/* -------------------------------------------------------------------------- */
/* Types (mirror the backend API contract)                                    */
/* -------------------------------------------------------------------------- */

type Coordinates = {
  latitude: number;
  longitude: number;
  accuracy?: number;
  timestamp?: number;
};

type SearchResult = {
  place_name: string;
  latitude: number;
  longitude: number;
  type?: string;
  category?: string;
  city?: string;
  state?: string;
};

type SafetyPrediction = {
  safety_score?: number | null;
  safety_class?: string;
  confidence?: number;
};

type Explanation = {
  positive_reasons?: string[];
  caution_reasons?: string[];
};

type Route = {
  route_id: string;
  rank?: number;
  distance_m?: number;
  duration_s?: number;
  route_score?: number | null;
  algorithm?: "yen" | "mps1999";
  algorithm_rank?: number;
  navigation_eligible?: boolean;
  rejection_reason?: string | null;
  algorithm_metrics?: {
    execution_time_ms?: number;
    execution_time_median_ms?: number;
    execution_time_min_ms?: number;
    execution_time_max_ms?: number;
    benchmark_run_count?: number;
    returned_candidate_count?: number;
    repeated_node_count?: number;
    loopless?: boolean;
    navigation_eligible?: boolean;
    route_overlap_with_other_algorithm?: Record<string, number>;
  };
  infrastructure_suitability?: { status: string; reason?: string; score?: number | null };
  lighting_score?: number | null;
  establishment_distribution?: EstablishmentDistribution;
  route_rank_status?: "scored" | "insufficient_data";
  ranking_reason?: string;
  score_breakdown?: {
    context_mode: ContextMode;
    infrastructure_score: number;
    lighting_score: number | null;
    distance_score: number;
    weights: { infrastructure: number; lighting: number; distance: number };
  };
  geometry?: {
    type: "LineString";
    coordinates: [number, number][];
  };
  osm_status?: string;
  osm_error?: string;
  osm_features?: {
    safety_prediction?: SafetyPrediction;
    explanation?: Explanation;
    lighting_score?: number | null;
    ml_features?: { lighting_score?: number | null };
    establishment_distribution?: EstablishmentDistribution;
    street_lamp_count?: number;
    lit_feature_count?: number;
  } | null;
};

function isNavigableRoute(route: Route): route is Route & { geometry: NonNullable<Route["geometry"]> } {
  return route.navigation_eligible !== false
    && Boolean(route.geometry && route.geometry.coordinates.length >= 2);
}

type RouteContextAssessment = {
  route_id: string;
  status: string;
  assessment_type: string;
  camera_coverage: {
    status: string;
    verified_camera_count: number;
    route_camera_count: number;
    covered_segment_count: number;
    total_segment_count: number;
    covered_segments: string[];
    uncovered_segments: string[];
    camera_locations: { camera_id: string; latitude: number; longitude: number; source_mode: string; source_available: boolean; feed_availability: string; processing_status: string; last_successful_observation_at_utc: string | null; evidence_freshness: string; segment_ids: string[]; source_attribution: string; license: string; is_demo?: boolean }[];
    segments: { segment_id: string; segment_index: number; geometry: { coordinates: [number, number][] }; coverage_status: string; camera_ids: string[] }[];
  };
  monitoring: { status: string; session_id: string | null; can_start: boolean; reason: string | null };
  activity_by_camera: { camera_id: string; segment_indices: number[]; observed_at_utc: string; observation_window_seconds: number; pedestrian_observation_count: number; vehicle_observation_count: number; vehicle_observations_by_class: Record<string, number>; pedestrian_to_vehicle_observation_ratio: number | null; source_mode: string; mean_detection_confidence?: number | null; evidence_freshness?: string; source_type?: string; is_demo?: boolean; session_summary?: { pedestrian_observation_count: number; vehicle_observation_count: number; vehicle_observation_count_by_class: Record<string, number>; pedestrian_to_vehicle_observation_ratio: number | null; unique_pedestrian_track_count: number; unique_vehicle_track_count: number; unique_tracks_by_class: Record<string, number>; sampled_frame_count: number; yolo_detection_count: number; tracking_observation_count: number; activity_over_time: { interval_index: number; pedestrian_observation_count: number; vehicle_observation_count: number; start_seconds: number; end_seconds: number }[]; track_summaries: { track_id: number; class_id: number; label: string; observation_count: number; observed_duration_seconds: number; frame_indices: number[]; observed_timestamps_seconds: number[]; confidence_values: number[] }[]; tracks_observed_in_multiple_frames: number; track_ids_are_video_local_labels: boolean }; activity_metrics?: { unique_pedestrian_track_count?: number; unique_vehicle_track_count?: number; unique_vehicle_track_count_by_class?: Record<string, number>; sampled_frame_count?: number; detection_count?: number; activity_over_time?: { interval_index: number; pedestrian_observation_count: number; vehicle_observation_count: number; start_seconds: number; end_seconds: number }[]; track_summaries?: { track_id: number; label: string; observation_count: number; observed_duration_seconds: number; frame_indices: number[]; observed_timestamps_seconds: number[]; confidence_values: number[] }[]; processing?: { processed_frames?: number; detection_count?: number; tracking_observation_count?: number; unique_track_count?: number; unique_tracks_by_class?: Record<string, number> } } }[];
  warnings: { segment_id?: string | null; segment_index: number | null; codes: string[] }[];
  evidence_freshness: string;
  data_sufficiency: string;
  route_context_confidence: number | null;
  safety_score: null;
};
type RouteMonitoringSession = { route_id?: string; session_id: string; status: string; observation_count: number; errors: string[] };
type RouteContextRouteState = {
  assessment: RouteContextAssessment | null;
  loading: boolean;
  error: string;
};
type DemoConfig = {
  mode: "TEST/DEMO"; demo_id: string; label: string; available: boolean; status: string;
  sample_id: string; source_attribution: string; license: string; license_url: string;
  source_page: string; disclaimer: string; route_id: string; route_label: string;
  interval_seconds: number; frame_stride: number; unavailable_reason: string | null;
};
type DemoSnapshot = { demo: DemoConfig; session: RouteMonitoringSession; assessment: RouteContextAssessment };

type RouteResponse = {
  status: string;
  profile: string;
  routing_mode?: string;
  context_mode?: ContextMode;
  route_ranking?: {
    context_mode: ContextMode;
    weights: { infrastructure: number; lighting: number; distance: number };
    ranked_candidate_count: number;
    unranked_candidate_count: number;
    ranking_status: string;
    score_semantics: string;
    recommended_route_id?: string | null;
  };
  route_count: number;
  navigable_route_count?: number;
  algorithm_comparison?: {
    algorithms: Record<string, {
      status: string;
      execution_time_ms: number;
      execution_time_median_ms?: number;
      execution_time_min_ms?: number;
      execution_time_max_ms?: number;
      benchmark_run_count?: number;
      returned_candidate_count: number;
      requested_candidate_count: number;
      path_semantics: string;
      error: string | null;
    }>;
    comparison_basis?: {
      same_graph: boolean;
      graph_node_count: number;
      graph_edge_count: number;
      origin_node: string;
      destination_node: string;
      edge_weight: string;
      edge_weight_unit: string;
      requested_k_per_algorithm: number;
      benchmark_repetitions: number;
      execution_time_statistic: string;
    };
    route_diversity: number;
    candidate_count: number;
    navigation_eligible_count: number;
  };

  origin?: {
    requested_name: string | null;
    requested: Coordinates;
    resolved: Coordinates;
    snap_distance_m: number;
    adjusted: boolean;
    warning: string | null;
  };

  destination: {
    requested: Coordinates;
    resolved: Coordinates | null;
    adjusted: boolean;
    adjustment_reason: string | null;
  };

  recommended_route_id: string | null;

  recommendation: {
    title?: string;
    route_id?: string;
    safety_score?: number;
    route_score?: number;
    distance_m?: number;
    reason?: string;
    explanation?: Explanation;
  } | null;

  routes: Route[];
};

type MapPoint = [number, number];

/* Where the walk starts from: the user's live GPS position, or a place
 * they searched for manually. The backend still just receives a plain
 * { latitude, longitude } as `start`. */
type StartMode = "live" | "manual";
type RoutingMode = "online" | "offline";
type ContextMode = "normal" | "night";
type EstablishmentDistribution = {
  status?: string;
  count: number | null;
  by_category?: Record<string, Record<string, number>>;
  corridor_buffer_m?: number | null;
  places_per_km?: number | null;
  reason?: string;
  interpretation?: string;
};

/* -------------------------------------------------------------------------- */
/* Config                                                                     */
/* -------------------------------------------------------------------------- */

/*
 * Tile source. Defaults to public OpenStreetMap tiles (needs internet).
 * For offline use, run a local tile server and set, in .env:
 *   VITE_TILE_URL=http://localhost:8080/tiles/{z}/{x}/{y}.png
 */
const TILE_URL: string =
  (import.meta as unknown as { env?: Record<string, string | undefined> }).env
    ?.VITE_TILE_URL ?? "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png";

/* -------------------------------------------------------------------------- */
/* Search helper                                                              */
/* -------------------------------------------------------------------------- */

/*
 * Calls /api/search and normalises the response. Throws a readable Error
 * on any failure (non-JSON body, HTTP error) instead of silently returning
 * an empty list, so the UI can tell "no results" apart from "request broke".
 * Accepts several common response shapes and field names.
 */
/* Bundled POI index: offline graph search finds roads, not landmarks. */
const OFFLINE_PLACES: Array<SearchResult & { aliases: string[] }> = [
  {
    place_name: "GITAM University Bengaluru Campus",
    latitude: 13.287571,
    longitude: 77.596886,
    type: "university",
    category: "education",
    city: "Bengaluru",
    state: "Karnataka",
    aliases: [
      "gitam", "gitam university", "gitam bengaluru", "gitam bangalore",
      "gitam university bengaluru", "gitam university bangalore",
      "gitam campus", "gitam university bengaluru campus", "nagadenehalli gitam",
    ],
  },

];

let offlinePlacesCache: Array<SearchResult & { aliases?: string[] }> | null = null;
const ONLINE_SEARCH_CACHE_TTL_MS = 30_000;
const onlineSearchCache = new Map<string, { expiresAt: number; results: SearchResult[] }>();

function searchCacheKey(query: string, near: Coordinates | null, offlineMode: boolean) {
  return buildSearchCacheKey(query, near, offlineMode);
}

async function loadOfflinePlaces(signal: AbortSignal): Promise<Array<SearchResult & { aliases?: string[] }>> {
  if (offlinePlacesCache) return offlinePlacesCache;
  try {
    const response = await fetch("/data/offline_places.json", { signal, cache: "no-store" });
    if (response.ok) {
      const data: unknown = await response.json();
      const rows: unknown[] = Array.isArray(data)
        ? data
        : typeof data === "object" && data !== null && Array.isArray((data as { places?: unknown }).places)
          ? (data as { places: unknown[] }).places
          : [];
      if (rows.length) {
        const parsed = rows.map((p: any) => ({
          place_name: p.place_name ?? p.name,
          latitude: Number(p.latitude ?? p.lat),
          longitude: Number(p.longitude ?? p.lon ?? p.lng),
          type: p.type, category: p.category, city: p.city, state: p.state,
          aliases: Array.isArray(p.aliases) ? p.aliases : [],
        })).filter((p: any) => typeof p.place_name === "string" && Number.isFinite(p.latitude) && Number.isFinite(p.longitude));
        offlinePlacesCache = [...OFFLINE_PLACES, ...parsed];
        return offlinePlacesCache;
      }
    }
  } catch (error) {
    if ((error as Error).name === "AbortError") throw error;
  }
  offlinePlacesCache = OFFLINE_PLACES;
  return offlinePlacesCache;
}

function editDistanceAtMostOne(a: string, b: string): boolean {
  if (a === b) return true;
  if (Math.abs(a.length - b.length) > 1) return false;
  let i = 0;
  let j = 0;
  let edits = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) { i++; j++; continue; }
    if (++edits > 1) return false;
    if (a.length > b.length) i++;
    else if (b.length > a.length) j++;
    else { i++; j++; }
  }
  return edits + (i < a.length || j < b.length ? 1 : 0) <= 1;
}

function localOfflineSearch(query: string, places: Array<SearchResult & { aliases?: string[] }> = OFFLINE_PLACES): SearchResult[] {
  const q = query.toLocaleLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  if (!q) return [];
  const words = q.split(/\s+/).filter(Boolean);
  return places
    .map(({ aliases = [], ...place }) => {
      const searchable = [place.place_name, ...aliases]
        .join(" ").toLocaleLowerCase().replace(/[^a-z0-9]+/g, " ");
      const exact = aliases.some((alias) => alias === q) || searchable.includes(q);
      const tokens = searchable.split(/\s+/).filter(Boolean);
      const allWordsMatch = words.every((word) =>
        tokens.some((token) => token.includes(word) || (word.length >= 5 && editDistanceAtMostOne(word, token))),
      );
      return { place, score: exact ? 3 : allWordsMatch ? 1 : 0 };
    })
    .filter((item) => item.score > 0)
    .sort((a, b) => b.score - a.score)
    .map((item) => item.place);
}

async function searchPlaces(
  query: string,
  near: Coordinates | null,
  signal: AbortSignal,
  offlineMode: boolean,
): Promise<SearchResult[]> {
  const normalizedQuery = query
    .toLocaleLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();

  if (!normalizedQuery) return [];

  const words = normalizedQuery.split(/\s+/).filter(Boolean);

  // Detect category searches separately from exact business-name searches.
  const categories: Record<string, string[]> = {
    food: ["food court", "food courts", "restaurant", "restaurants", "cafe", "cafes", "coffee", "coffee shop", "coffee shops", "tea shop", "tea shops", "bakery", "bakeries"],
    shop: ["shop", "shops", "store", "stores", "supermarket", "supermarkets", "grocery", "groceries", "grocery store", "grocery stores", "convenience store", "convenience stores", "mini mart", "mini marts"],
    pharmacy: ["pharmacy", "pharmacies", "chemist", "medical store", "medical stores"],
    atm: ["atm", "atms", "cash machine", "cash machines"],
    hospital: ["hospital", "hospitals", "clinic", "clinics", "doctor", "doctors", "medical centre", "medical centres", "medical center", "medical centers"],
    education: ["university", "universities", "college", "colleges", "school", "schools"],
    transport: ["bus stop", "bus stops", "bus station", "bus stations", "railway station", "metro station"],
    fuel: ["petrol pump", "petrol pumps", "fuel station", "fuel stations", "gas station", "gas stations"],
    bank: ["bank", "banks"],
    hotel: ["hotel", "hotels", "hostel", "hostels"],
  };

  const categoryValues: Record<string, string[]> = {
    food: ["food_court", "restaurant", "fast_food", "cafe", "bakery"],
    shop: ["shop"],
    pharmacy: ["pharmacy", "chemist", "drugstore"],
    atm: ["atm"],
    hospital: ["hospital", "clinic", "doctors"],
    education: ["university", "college", "school"],
    transport: ["bus_stop", "bus_station", "station", "halt", "public_transport"],
    fuel: ["fuel"],
    bank: ["bank"],
    hotel: ["hotel", "hostel", "guest_house"],
  };

  const categoryQuery = normalizeNearbyCategoryQuery(normalizedQuery);
  let requestedCategory: string | null = null;

  for (const [category, phrases] of Object.entries(categories)) {
    if (phrases.includes(categoryQuery)) {
      requestedCategory = category;
      break;
    }
  }

  const cacheKey = searchCacheKey(
    normalizedQuery,
    near,
    offlineMode || !navigator.onLine,
  );

  const cached = getFreshCachedSearch(onlineSearchCache, cacheKey);
  if (cached) return cached;

  // Category searches use the nearby OSM endpoint.
  if (requestedCategory && near && !offlineMode && navigator.onLine) {
    const params = new URLSearchParams({
      latitude: String(near.latitude),
      longitude: String(near.longitude),
      radius_m: "5000",
      limit: "150",
    });

    const response = await fetchWithDeadline(
      fetch,
      `/api/nearby?${params.toString()}`,
      { signal },
      22_000,
    );

    if (!response.ok) {
      throw new Error(`Nearby search failed (HTTP ${response.status}).`);
    }

    const data = await response.json();
    const raw: any[] = Array.isArray(data)
      ? data
      : (data?.results ?? []);

    const allowedValues = categoryValues[requestedCategory];

    const results = raw
      .map((place) => ({
        ...place,
        place_name: place.place_name ?? place.name,
        latitude: Number(place.latitude ?? place.lat),
        longitude: Number(place.longitude ?? place.lon),
      }))
      .filter((place) => {
        if (
          typeof place.place_name !== "string" ||
          !Number.isFinite(place.latitude) ||
          !Number.isFinite(place.longitude)
        ) return false;

        const type = String(place.type ?? "").toLowerCase();
        const category = String(place.category ?? "").toLowerCase();

        return allowedValues.some((value) =>
          type === value || category === value ||
          type.includes(value) || category.includes(value)
        );
      }) as SearchResult[];

    results.sort((a, b) =>
      (Number((a as any).distance_km) || Infinity) -
      (Number((b as any).distance_km) || Infinity)
    );

    if (results.length) {
      onlineSearchCache.set(cacheKey, {
        expiresAt: Date.now() + ONLINE_SEARCH_CACHE_TTL_MS,
        results,
      });
    }

    return results;
  }

  // Exact-name searches continue using /api/search.
  const params = new URLSearchParams({ q: query });

  if (offlineMode || !navigator.onLine) {
    params.set("offline", "true");
  }

  if (near) {
    params.set("latitude", String(near.latitude));
    params.set("longitude", String(near.longitude));
  }

  const indexedPlaces = await loadOfflinePlaces(signal);
  const localResults = localOfflineSearch(query, indexedPlaces);

  let backendResults: SearchResult[] = [];

  if (!offlineMode && navigator.onLine) {
    const response = await fetchWithDeadline(
      fetch,
      `/api/search?${params.toString()}`,
      { signal },
      15_000,
    );

    if (!response.ok) {
      if (localResults.length) return localResults;
      throw new Error(`Place search failed (HTTP ${response.status}).`);
    }

    const data = await response.json();

    const raw: any[] = Array.isArray(data)
      ? data
      : (data?.results ?? data?.places ?? data?.items ?? data?.data ?? []);

    backendResults = raw
      .map((place) => ({
        ...place,
        place_name: place.place_name ?? place.name ?? place.display_name ?? place.displayName ?? place.label,
        latitude: Number(place.latitude ?? place.lat ?? place.center?.[1]),
        longitude: Number(place.longitude ?? place.lon ?? place.lng ?? place.center?.[0]),
      }))
      .filter((place) =>
        typeof place.place_name === "string" &&
        Number.isFinite(place.latitude) &&
        Number.isFinite(place.longitude) &&
        Math.abs(place.latitude) <= 90 &&
        Math.abs(place.longitude) <= 180
      ) as SearchResult[];
  }

  // Reject unrelated geocoder matches.
  const relevant = [...localResults, ...backendResults].filter((place) => {
    const name = place.place_name
      .toLocaleLowerCase()
      .replace(/[^a-z0-9]+/g, " ");

    const nameWords = name.split(/\s+/).filter(Boolean);

    return words.every((word) =>
      nameWords.some((token) => token.includes(word))
    );
  });

  // Remove duplicate coordinates and names.
  const seen = new Set<string>();

  const results = relevant.filter((place) => {
    const key = `${place.place_name.toLowerCase()}|${place.latitude.toFixed(5)}|${place.longitude.toFixed(5)}`;

    if (seen.has(key)) return false;

    seen.add(key);
    return true;
  });

  if (!offlineMode && navigator.onLine && results.length) {
    onlineSearchCache.set(cacheKey, {
      expiresAt: Date.now() + ONLINE_SEARCH_CACHE_TTL_MS,
      results,
    });
  }

  return results;
}

function formatDistance(meters?: number) {
  if (meters === undefined || meters === null) return "--";

  return meters >= 1000
    ? `${(meters / 1000).toFixed(1)} km`
    : `${Math.round(meters)} m`;
}

function formatDuration(seconds?: number) {
  if (seconds === undefined || seconds === null) return "--";

  const minutes = Math.round(seconds / 60);

  if (minutes < 60) {
    return `${minutes} min`;
  }

  const hours = Math.floor(minutes / 60);
  const remaining = minutes % 60;

  return remaining === 0 ? `${hours} hr` : `${hours} hr ${remaining} min`;
}

function suitabilityLabel(score?: number | null, modelClass?: string) {
  if (modelClass === "high") return "Higher infrastructure suitability";
  if (modelClass === "medium") return "Moderate infrastructure suitability";
  if (modelClass === "low") return "Lower infrastructure suitability";
  if (typeof score !== "number" || !Number.isFinite(score)) return "Suitability unavailable";
  if (score >= 70) return "Higher infrastructure suitability";
  if (score >= 50) return "Moderate infrastructure suitability";
  return "Lower infrastructure suitability";
}

function suitabilityBadge(score?: number | null) {
  if (typeof score !== "number" || !Number.isFinite(score)) {
    return "bg-muted text-muted-foreground border-border";
  }

  if (score >= 70) {
    return "bg-emerald-100 text-emerald-800 border-emerald-200";
  }

  if (score >= 50) {
    return "bg-amber-100 text-amber-800 border-amber-200";
  }

  return "bg-rose-100 text-rose-800 border-rose-200";
}

function routeStroke(score?: number | null) {
  if (typeof score !== "number" || !Number.isFinite(score)) return "#64748b";
  if (score >= 70) return "#16865c";
  if (score >= 50) return "#c58b13";
  return "#c2413b";
}

/*
 * Converts ORS GeoJSON coordinates [longitude, latitude]
 * into Leaflet coordinates [latitude, longitude].
 */
function toLeafletCoordinates(coordinates: [number, number][]): MapPoint[] {
  return coordinates.map(([longitude, latitude]) => [latitude, longitude]);
}

/* -------------------------------------------------------------------------- */
/* Map marker icons                                                           */
/* -------------------------------------------------------------------------- */

const userLocationIcon = L.divIcon({
  className: "safewalk-user-location-marker",
  html: `<span class="safewalk-user-halo"></span><span class="safewalk-user-dot"></span>`,
  iconSize: [22, 22],
  iconAnchor: [11, 11],
});

const startPinIcon = L.divIcon({
  className: "safewalk-start-marker",
  html: `<span class="safewalk-start-pin"></span>`,
  iconSize: [24, 32],
  iconAnchor: [12, 30],
});

const destinationIcon = L.divIcon({
  className: "safewalk-destination-marker",
  html: `<span class="safewalk-pin"></span>`,
  iconSize: [26, 34],
  iconAnchor: [13, 32],
});

/* -------------------------------------------------------------------------- */
/* Map helper components                                                      */
/* -------------------------------------------------------------------------- */

function FitMapToView({
  routes,
  startPoint,
  destination,
  journeyRoute,
}: {
  routes: Route[];
  startPoint: Coordinates | null;
  destination: Coordinates | null;
  journeyRoute?: Route | null;
}) {
  const map = useMap();

  useEffect(() => {
    const points: MapPoint[] = [];

    if (startPoint) {
      points.push([startPoint.latitude, startPoint.longitude]);
    }

    if (destination) {
      points.push([destination.latitude, destination.longitude]);
    }

    for (const route of [...routes, ...(journeyRoute ? [journeyRoute] : [])]) {
      const coordinates = route.geometry?.coordinates ?? [];

      for (const [longitude, latitude] of coordinates) {
        points.push([latitude, longitude]);
      }
    }

    if (points.length === 0) return;

    if (points.length === 1) {
      map.setView(points[0], Math.max(map.getZoom(), 15), {
        animate: true,
      });
      return;
    }

    map.fitBounds(points, {
      padding: [48, 48],
      maxZoom: 16,
    });
  }, [map, routes, startPoint, destination, journeyRoute]);

  return null;
}

function DestinationMapClickHandler({
  selected,
  onSelect,
}: {
  selected: Coordinates | null;
  onSelect: (coordinates: Coordinates) => void;
}) {
  const map = useMapEvents({
    click(event) {
      onSelect({
        latitude: event.latlng.lat,
        longitude: event.latlng.lng,
      });
    },
  });

  useEffect(() => {
    if (!selected) return;
    map.panTo([selected.latitude, selected.longitude], { animate: true });
  }, [map, selected?.latitude, selected?.longitude]);

  return selected ? (
    <Marker
      position={[selected.latitude, selected.longitude]}
      icon={destinationIcon}
      alt="Map-selected destination"
    />
  ) : null;
}

function RecenterControl({
  liveLocation,
}: {
  liveLocation: Coordinates | null;
}) {
  const map = useMap();

  if (!liveLocation) return null;

  return (
    <button
      type="button"
      onClick={() =>
        map.flyTo(
          [liveLocation.latitude, liveLocation.longitude],
          Math.max(map.getZoom(), 16),
          { animate: true },
        )
      }
      title="Recenter on my location"
      aria-label="Recenter map on my current location"
      className="absolute bottom-4 right-4 z-[1000] flex h-11 w-11 items-center justify-center rounded-full border border-border bg-card text-foreground shadow-lg transition hover:bg-muted active:scale-95"
    >
      <Crosshair className="h-5 w-5" />
    </button>
  );
}

function AppMap({
  routes,
  selectedRouteId,
  liveLocation,
  startPoint,
  startIsLive,
  destination,
  routeContext,
  journeyRoute,
  liveLocationAccuracyM,
  heightClassName = "h-[520px]",
}: {
  routes: Route[];
  selectedRouteId: string | null;
  liveLocation: Coordinates | null;
  startPoint: Coordinates | null;
  startIsLive: boolean;
  destination: Coordinates | null;
  routeContext?: RouteContextAssessment | null;
  journeyRoute?: Route | null;
  liveLocationAccuracyM?: number | null;
  heightClassName?: string;
}) {
  const journeyStart = journeyRoute?.geometry?.coordinates?.[0];
  const defaultCenter: [number, number] = startPoint
    ? [startPoint.latitude, startPoint.longitude]
    : liveLocation
      ? [liveLocation.latitude, liveLocation.longitude]
      : journeyStart
        ? [journeyStart[1], journeyStart[0]]
        : [12.9716, 77.5946];

  return (
    <div
      className={`relative w-full overflow-hidden rounded-3xl ${heightClassName}`}
    >
      <MapContainer
        center={defaultCenter}
        zoom={15}
        scrollWheelZoom
        zoomControl={false}
        className="h-full w-full"
        style={{ background: "hsl(var(--muted))" }}
      >
        <TileLayer
          attribution="&copy; OpenStreetMap contributors"
          url={TILE_URL}
        />

        <FitMapToView
          routes={routes}
          startPoint={startPoint}
          destination={destination}
          journeyRoute={journeyRoute}
        />

        {routes.map((route) => {
          const coordinates = route.geometry?.coordinates ?? [];

          if (coordinates.length < 2) {
            return null;
          }

          const score = route.osm_features?.safety_prediction?.safety_score;
          const selected = route.route_id === selectedRouteId;
          const comparisonColor = route.algorithm === "yen"
            ? "#2563eb"
            : route.algorithm === "mps1999"
              ? "#ea580c"
              : selected
                ? routeStroke(score)
                : "#94a3b8";
          const rawNonNavigable = route.navigation_eligible === false;

          return (
            <Polyline
              key={route.route_id}
              positions={toLeafletCoordinates(coordinates)}
              pathOptions={{
                color: comparisonColor,
                weight: selected ? 7 : route.algorithm ? 5 : 4,
                opacity: selected ? 0.98 : rawNonNavigable ? 0.36 : route.algorithm ? 0.78 : 0.45,
                dashArray: rawNonNavigable ? "7 7" : undefined,
                lineCap: "round",
                lineJoin: "round",
              }}
            />
          );
        })}

        {journeyRoute?.geometry?.type === "LineString" && journeyRoute.geometry.coordinates.length >= 2 && (
          <Polyline key={`active-journey-${journeyRoute.route_id}`} positions={toLeafletCoordinates(journeyRoute.geometry.coordinates)} pathOptions={{ color: "#7c3aed", weight: 8, opacity: 0.9, lineCap: "round", lineJoin: "round" }} />
        )}
        {liveLocation && liveLocationAccuracyM !== null && liveLocationAccuracyM !== undefined && Number.isFinite(liveLocationAccuracyM) && liveLocationAccuracyM > 0 && (
          <Circle center={[liveLocation.latitude, liveLocation.longitude]} radius={liveLocationAccuracyM} pathOptions={{ color: "#2563eb", fillColor: "#60a5fa", fillOpacity: 0.12, weight: 1 }} />
        )}
        {routeContext?.camera_coverage.verified_camera_count ? routeContext.camera_coverage.segments.filter((segment) => segment.coverage_status === "covered" || segment.coverage_status === "uncovered").map((segment) => {
          const hasObservation = routeContext.activity_by_camera.some((activity) => activity.segment_indices.includes(segment.segment_index));
          return <Polyline key={`context-segment-${segment.segment_index}`} positions={toLeafletCoordinates(segment.geometry.coordinates)} pathOptions={{ color: segment.coverage_status === "uncovered" ? "#d97706" : hasObservation ? "#059669" : "#0f766e", weight: 11, opacity: 0.54, dashArray: segment.coverage_status === "uncovered" || !hasObservation ? "5 8" : undefined }} />;
        }) : null}
        {routeContext?.camera_coverage.camera_locations.map((camera) => (
          <CircleMarker key={`context-camera-${camera.camera_id}`} center={[camera.latitude, camera.longitude]} radius={7} pathOptions={{ color: "#0f766e", fillColor: "#5eead4", fillOpacity: 0.95 }}>
            <Popup>Verified camera {camera.camera_id} · {camera.source_mode} source · {camera.source_attribution} · {camera.license}</Popup>
          </CircleMarker>
        ))}

        {/* Live GPS position — always shown as the blue dot when known. */}
        {liveLocation && (
          <Marker
            position={[liveLocation.latitude, liveLocation.longitude]}
            icon={userLocationIcon}
            interactive={false}
            keyboard={false}
            alt="Your current location"
          />
        )}

        {/* A manually chosen start gets its own distinct marker. */}
        {startPoint && !startIsLive && (
          <Marker
            position={[startPoint.latitude, startPoint.longitude]}
            icon={startPinIcon}
            interactive={false}
            keyboard={false}
            alt="Selected starting location"
          />
        )}

        {destination && (
          <Marker
            position={[destination.latitude, destination.longitude]}
            icon={destinationIcon}
            interactive={false}
            keyboard={false}
            alt="Selected destination"
          />
        )}

        <RecenterControl liveLocation={liveLocation} />
      </MapContainer>

      {routes.length > 1 && (
        <div className="pointer-events-none absolute left-4 top-4 z-[500]">
          <div className="rounded-full border border-border bg-card/95 px-3.5 py-1.5 text-xs font-bold shadow-lg backdrop-blur">
            {routes.some((route) => route.algorithm === "yen" || route.algorithm === "mps1999")
              ? "Blue: Yen · Orange: MPS 1999"
              : "Route alternatives · select a route below"}
          </div>
        </div>
      )}

      {(liveLocation || (startPoint && !startIsLive) || destination) && (
        <div className="pointer-events-none absolute bottom-4 left-4 z-[500] flex flex-wrap gap-2">
          {liveLocation && (
            <div className="rounded-full border border-border bg-card/95 px-3 py-1.5 text-xs font-semibold shadow-lg">
              <span className="mr-1.5 inline-block h-2 w-2 rounded-full bg-blue-600" />
              You
            </div>
          )}

          {startPoint && !startIsLive && (
            <div className="rounded-full border border-border bg-card/95 px-3 py-1.5 text-xs font-semibold shadow-lg">
              <span className="mr-1.5 inline-block h-2 w-2 rounded-full bg-violet-600" />
              Start
            </div>
          )}

          {destination && (
            <div className="rounded-full border border-border bg-card/95 px-3 py-1.5 text-xs font-semibold shadow-lg">
              <span className="mr-1.5 inline-block h-2 w-2 rounded-full bg-red-600" />
              Destination
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/* Page                                                                        */
/* -------------------------------------------------------------------------- */

export default function Home() {
  const [userLocation, setUserLocation] = useState<Coordinates | null>(null);
  const [isOnline, setIsOnline] = useState(navigator.onLine);
  const [routingMode, setRoutingMode] = useState<RoutingMode>("online");
  const [contextMode, setContextMode] = useState<ContextMode>("normal");
  const [offlineAvailable, setOfflineAvailable] = useState(false);
  const [offlineReason, setOfflineReason] = useState("Checking local routing capability…");
  const [locationStatus, setLocationStatus] = useState<
    "idle" | "loading" | "ready" | "error"
  >("idle");
  // Read the snapshot synchronously during initialization so an initial idle
  // render can never overwrite a journey saved before a page refresh.
  const [initialJourney] = useState<JourneyState | null>(() => restoreJourneySnapshot());
  const [journey, setJourney] = useState<JourneyState>(() => initialJourney ?? createIdleJourney());
  const [completedJourneySummary, setCompletedJourneySummary] = useState<JourneySummary | null>(null);
  const [journeyRestored, setJourneyRestored] = useState(Boolean(initialJourney));
  const [journeyGpsStatus, setJourneyGpsStatus] = useState<"idle" | "acquiring" | "tracking" | "low_accuracy" | "progress_not_updated" | "stale" | "invalid" | "jump_ignored" | "unavailable" | "permission_denied" | "stopped">("idle");
  const journeyRef = useRef<JourneyState>(journey);
  journeyRef.current = journey;
  const [routeDeviation, setRouteDeviation] = useState(createRouteDeviationState);
  const routeDeviationRef = useRef(routeDeviation);
  routeDeviationRef.current = routeDeviation;
  const journeyWatchStopRef = useRef<(() => void) | null>(null);
  const journeyWatchGenerationRef = useRef(0);
  const nearbyAssistanceRef = useRef<HTMLDivElement | null>(null);

  /* ---- Starting location (FROM) ---- */
  const [startMode, setStartMode] = useState<StartMode>("live");
  const [manualStart, setManualStart] = useState<SearchResult | null>(null);
  const [fromPanelOpen, setFromPanelOpen] = useState(false);
  const [fromSearchActive, setFromSearchActive] = useState(false);
  const [fromQuery, setFromQuery] = useState("");
  const [fromResults, setFromResults] = useState<SearchResult[]>([]);
  const [fromSearching, setFromSearching] = useState(false);
  const [fromShowResults, setFromShowResults] = useState(false);
  const [fromActiveIndex, setFromActiveIndex] = useState(-1);
  const [fromSearchError, setFromSearchError] = useState("");
  const fromContainerRef = useRef<HTMLDivElement | null>(null);

  /* ---- Destination (TO) ---- */
  const [destinationQuery, setDestinationQuery] = useState("");
  const [destination, setDestination] = useState<SearchResult | null>(null);
  const [searchResults, setSearchResults] = useState<SearchResult[]>([]);
  const [searching, setSearching] = useState(false);
  const [loading, setLoading] = useState(false);
  const routeRequestControllerRef = useRef<AbortController | null>(null);
  const [showResults, setShowResults] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const [searchError, setSearchError] = useState("");
  const toContainerRef = useRef<HTMLDivElement | null>(null);
  const [voiceSearchListening, setVoiceSearchListening] = useState(false);
  const [voiceSearchMessage, setVoiceSearchMessage] = useState("");
  const voiceRecognitionRef = useRef<any>(null);
  const [destinationMapPickerOpen, setDestinationMapPickerOpen] = useState(false);
  const [mapPickedDestination, setMapPickedDestination] = useState<Coordinates | null>(null);
  const [recentDestinations, setRecentDestinations] = useState<SearchResult[]>(() => {
    try {
      const stored = JSON.parse(window.localStorage.getItem("safewalk.recent-destinations.v1") || "[]");
      return Array.isArray(stored)
        ? stored.filter((place) =>
            place && typeof place.place_name === "string"
            && Number.isFinite(Number(place.latitude))
            && Number.isFinite(Number(place.longitude))
          ).slice(0, 5)
        : [];
    } catch {
      return [];
    }
  });

  const [response, setResponse] = useState<RouteResponse | null>(null);
  const [selectedRouteId, setSelectedRouteId] = useState<string | null>(null);
  const [routeContextsById, setRouteContextsById] = useState<Record<string, RouteContextRouteState>>({});
  const [routeMonitoring, setRouteMonitoring] = useState<RouteMonitoringSession | null>(null);
  const routeContextControllersRef = useRef(new Map<string, AbortController>());
  const [contextViewerToken, setContextViewerToken] = useState("");
  const [contextOperatorToken, setContextOperatorToken] = useState("");
  const [routeMonitoringSubmitting, setRouteMonitoringSubmitting] = useState(false);
  const [demoConfig, setDemoConfig] = useState<DemoConfig | null>(null);
  const [demoSnapshot, setDemoSnapshot] = useState<DemoSnapshot | null>(null);
  const [demoError, setDemoError] = useState("");
  const [demoSubmitting, setDemoSubmitting] = useState(false);

  const [error, setError] = useState("");

  useEffect(() => () => {
    routeRequestControllerRef.current?.abort();
    routeRequestControllerRef.current = null;
    voiceRecognitionRef.current?.stop?.();
  }, []);

  /*
   * Network connectivity is monitored automatically. Location access is
   * requested only in response to an explicit user action.
   */
  useEffect(() => {
    const updateConnection = () => setIsOnline(navigator.onLine);
    window.addEventListener("online", updateConnection);
    window.addEventListener("offline", updateConnection);
    return () => {
      window.removeEventListener("online", updateConnection);
      window.removeEventListener("offline", updateConnection);
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/routing/capabilities", { signal: controller.signal })
      .then((response) => {
        if (!response.ok) throw new Error(`Capability check failed (HTTP ${response.status}).`);
        return response.json();
      })
      .then((data) => {
        const available = Boolean(data?.offline?.available);
        setOfflineAvailable(available);
        setOfflineReason(
          available
            ? "The local pedestrian graph is available. Offline routing uses the local graph and does not fall back to ORS."
            : data?.offline?.reason ?? "The local pedestrian graph is not configured.",
        );
        setRoutingMode((current) => {
          if (!available && current === "offline") return "online";
          if (available && !navigator.onLine) return "offline";
          return current;
        });
      })
      .catch((error) => {
        if ((error as Error).name === "AbortError") return;
        setOfflineAvailable(false);
        setOfflineReason("Unable to verify the local pedestrian graph. Offline routing stays disabled.");
        setRoutingMode((current) => current === "offline" ? "online" : current);
      });
    return () => controller.abort();
  }, []);

  /* Destination (TO) search — biased toward the live location when known. */
  useEffect(() => {
    const query = destinationQuery.trim();

    if (query.length < 2) {
      setSearchResults([]);
      setSearchError("");
      setShowResults(false);
      return;
    }

    if (destination) {
      return;
    }

    const controller = new AbortController();
    const immediateResults = localOfflineSearch(query, offlinePlacesCache ?? OFFLINE_PLACES);
    publishLocalSuggestions(immediateResults, controller.signal, setSearchResults);
    setSearchError("");
    setShowResults(true);
    setActiveIndex(-1);
    // The bundled index is read immediately; online geocoding remains debounced.
    void loadOfflinePlaces(controller.signal).then((places) => {
      if (controller.signal.aborted) return;
      setSearchResults(localOfflineSearch(query, places));
      setShowResults(true);
    }).catch((loadError) => {
      if ((loadError as Error).name !== "AbortError" && !controller.signal.aborted) {
        setSearchError((loadError as Error).message || "Local search is unavailable.");
      }
    });

    const timer = window.setTimeout(async () => {
      setSearching(true);
      setSearchError("");

      try {
        const results = await searchPlaces(
          query,
          userLocation,
          controller.signal,
          routingMode === "offline",
        );
        if (controller.signal.aborted) return;
        setSearchResults(results);
      } catch (e) {
        if ((e as Error).name === "AbortError" || controller.signal.aborted) {
          return;
        }
        setSearchResults((current) => current.length ? current : localOfflineSearch(query, offlinePlacesCache ?? OFFLINE_PLACES));
        setSearchError("Online place search is temporarily unavailable. You can still use saved places, try a nearby category, or choose a point on the map.");
      } finally {
        if (!controller.signal.aborted) {
          setSearching(false);
          // Always open the panel so errors / empty state are visible.
          setShowResults(true);
          setActiveIndex(-1);
        }
      }
    }, 450);

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [destinationQuery, userLocation, destination, routingMode]);

  /* Starting location (FROM) search — same helper, same bias. */
  useEffect(() => {    if (!fromSearchActive) return;

    const query = fromQuery.trim();

    if (query.length < 2) {
      setFromResults([]);
      setFromSearchError("");
      setFromShowResults(false);
      return;
    }

    const controller = new AbortController();
    const immediateResults = localOfflineSearch(query, offlinePlacesCache ?? OFFLINE_PLACES);
    publishLocalSuggestions(immediateResults, controller.signal, setFromResults);
    setFromSearchError("");
    setFromShowResults(true);
    setFromActiveIndex(-1);
    void loadOfflinePlaces(controller.signal).then((places) => {
      if (controller.signal.aborted) return;
      setFromResults(localOfflineSearch(query, places));
      setFromShowResults(true);
    }).catch((loadError) => {
      if ((loadError as Error).name !== "AbortError" && !controller.signal.aborted) {
        setFromSearchError((loadError as Error).message || "Local search is unavailable.");
      }
    });

    const timer = window.setTimeout(async () => {
      setFromSearching(true);
      setFromSearchError("");

      try {
        const results = await searchPlaces(
          query,
          userLocation,
          controller.signal,
          routingMode === "offline",
        );
        if (controller.signal.aborted) return;
        setFromResults(results);
      } catch (e) {
        if ((e as Error).name === "AbortError" || controller.signal.aborted) {
          return;
        }
        setFromResults([]);
        setFromSearchError(
          (e as Error).message || "Starting location search failed.",
        );
      } finally {
        if (!controller.signal.aborted) {
          setFromSearching(false);
          setFromShowResults(true);
          setFromActiveIndex(-1);
        }
      }
    }, 450);

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [fromQuery, fromSearchActive, userLocation, routingMode]);

  /* Close either dropdown / popover on an outside click. */
  useEffect(() => {
    function handlePointerDown(event: MouseEvent) {
      if (
        toContainerRef.current &&
        !toContainerRef.current.contains(event.target as Node)
      ) {
        setShowResults(false);
      }

      if (
        fromContainerRef.current &&
        !fromContainerRef.current.contains(event.target as Node)
      ) {
        setFromPanelOpen(false);
        setFromShowResults(false);
      }
    }

    document.addEventListener("mousedown", handlePointerDown);
    return () => document.removeEventListener("mousedown", handlePointerDown);
  }, []);

  const selectedRoute = useMemo(() => {
    if (!response?.routes?.length) {
      return null;
    }

    const routeId = selectedRouteId ?? response.recommended_route_id;

    return (
      response.routes.find((route) => route.route_id === routeId) ??
      response.routes[0]
    );
  }, [response, selectedRouteId]);

  const algorithmRouteStats = useMemo(() => {
    if (!response?.algorithm_comparison) return null;
    const summarize = (algorithm: "yen" | "mps1999") => {
      const routes = response.routes.filter((route) => route.algorithm === algorithm);
      const navigationRoutes = routes.filter((route) => route.navigation_eligible !== false);
      const distances = navigationRoutes
        .map((route) => route.distance_m)
        .filter((distance): distance is number => typeof distance === "number" && Number.isFinite(distance));
      return {
        candidateCount: routes.length,
        navigationCount: navigationRoutes.length,
        shortestNavigationDistanceM: distances.length ? Math.min(...distances) : null,
        repeatedWalkCount: routes.filter((route) => (route.algorithm_metrics?.repeated_node_count ?? 0) > 0).length,
      };
    };
    return { yen: summarize("yen"), mps1999: summarize("mps1999") };
  }, [response]);

  const journeyProgress = journey.route
    ? calculateJourneyProgress(journey.route, journey.progressM)
    : null;
  const journeyIsRunning = journey.status === "active" || journey.status === "paused";
  const journeyRouteForMap = journeyIsRunning && journey.route ? journey.route as Route : null;
  const journeyAssistanceCenter =
    journey.status === "active" &&
    journey.latestFix &&
    ["tracking", "progress_not_updated"].includes(journeyGpsStatus) &&
    Date.now() - journey.latestFix.timestamp <= 30_000
      ? {
          latitude: journey.latestFix.latitude,
          longitude: journey.latestFix.longitude,
        }
      : null;

  const startJourney = () => {
    if (!selectedRoute?.geometry) {
      setJourney((current) => ({ ...current, error: "Select a route with valid geometry before starting a journey." }));
      return;
    }
    try {
      setCompletedJourneySummary(null);
      const journeyDestination = response?.destination.resolved ?? {
        latitude: destination?.latitude ?? selectedRoute.geometry.coordinates[selectedRoute.geometry.coordinates.length - 1][1],
        longitude: destination?.longitude ?? selectedRoute.geometry.coordinates[selectedRoute.geometry.coordinates.length - 1][0],
      };
      setJourney(transitionJourney(journeyRef.current, "start", {
        ...selectedRoute,
        geometry: selectedRoute.geometry,
        destination: {
          ...journeyDestination,
          ...(destination?.place_name ? { place_name: destination.place_name } : {}),
        },
      }));
      routeDeviationRef.current = createRouteDeviationState();
      setRouteDeviation(routeDeviationRef.current);
      setJourneyGpsStatus("acquiring");
    } catch (startError) {
      setJourney((current) => ({ ...current, error: (startError as Error).message }));
    }
  };
  const pauseJourney = () => {
    journeyWatchGenerationRef.current += 1;
    journeyWatchStopRef.current?.();
    journeyWatchStopRef.current = null;
    routeDeviationRef.current = createRouteDeviationState();
    setRouteDeviation(routeDeviationRef.current);
    try { setJourney((current) => transitionJourney(current, "pause")); }
    catch (transitionError) { setJourney((current) => ({ ...current, error: (transitionError as Error).message })); }
  };
  const resumeJourney = () => {
    try {
      setJourney((current) => transitionJourney(current, "resume"));
      routeDeviationRef.current = createRouteDeviationState();
      setRouteDeviation(routeDeviationRef.current);
      setJourneyRestored(false);
      setJourneyGpsStatus("acquiring");
    } catch (transitionError) { setJourney((current) => ({ ...current, error: (transitionError as Error).message })); }
  };
  const endJourney = () => {
    journeyWatchStopRef.current?.();
    journeyWatchStopRef.current = null;
    journeyWatchGenerationRef.current += 1;
    clearJourneySnapshot();
    setJourneyRestored(false);
    routeDeviationRef.current = createRouteDeviationState();
    setRouteDeviation(routeDeviationRef.current);
    try {
      const endedAt = Date.now();
      const currentJourney = journeyRef.current;
      setCompletedJourneySummary(createJourneySummary(currentJourney, endedAt, journeyGpsStatus));
      setJourney((current) => transitionJourney(current, "end", null, endedAt));
      setJourneyGpsStatus("stopped");
    } catch (transitionError) { setJourney((current) => ({ ...current, error: (transitionError as Error).message })); }
  };

  useEffect(() => {
    if (journey.status !== "active" || !journey.route) return;
    const watcherGeneration = ++journeyWatchGenerationRef.current;
    const isCurrentWatcher = () => journeyWatchGenerationRef.current === watcherGeneration;
    if (!navigator.geolocation) {
      setJourneyGpsStatus("unavailable");
      setJourney((current) => current.status === "active"
        ? transitionJourney(current, "gps_error", { message: "This browser does not provide location tracking." })
        : current);
      return;
    }
    setJourneyGpsStatus("acquiring");
    try {
      journeyWatchStopRef.current?.();
      journeyWatchStopRef.current = null;
      const stopWatching = watchGeolocation(
        navigator.geolocation,
        (position) => {
          if (!isCurrentWatcher()) return;
          const current = journeyRef.current;
          if (current.status !== "active" || !current.route) return;
          const validation = normalizeGpsFix(position);
          if (!validation.ok) {
            setJourneyGpsStatus(validation.status);
            setJourney((state) => state.status === "active" ? { ...state, error: validation.reason } : state);
            return;
          }
          const fix = validation.fix;
          if (!isPlausibleGpsUpdate(current.latestFix, fix)) {
            setJourneyGpsStatus("jump_ignored");
            setJourney((state) => state.status === "active" ? { ...state, error: "A location jump was ignored; waiting for a plausible GPS update." } : state);
            return;
          }
          const projection = projectLocationOntoRoute(current.route.geometry, fix, current.progressM);
          const deviationUpdate = updateRouteDeviation(routeDeviationRef.current, current.route.geometry, fix);
          if (!deviationUpdate.ignored) {
            routeDeviationRef.current = deviationUpdate.state;
            setRouteDeviation(deviationUpdate.state);
          }
          setUserLocation({ latitude: fix.latitude, longitude: fix.longitude, accuracy: fix.accuracy, timestamp: fix.timestamp });
          setJourneyGpsStatus(validation.status === "low_accuracy"
            ? "low_accuracy"
            : hasProgressAccuracy(fix) && projection.accepted ? "tracking" : "progress_not_updated");
          setJourney((state) => {
            if (state.status !== "active" || state.route?.route_id !== current.route?.route_id) return state;
            return {
              ...state,
              latestFix: fix,
              lastKnownFix: fix,
              progressM: hasProgressAccuracy(fix) && projection.accepted
                ? Math.max(state.progressM, projection.progressM)
                : state.progressM,
              error: validation.status === "low_accuracy"
                ? `GPS accuracy is about ${Math.round(fix.accuracy)} m; this fix is shown approximately and not used to advance route progress.`
                : null,
            };
          });
        },
        (error) => {
          if (!isCurrentWatcher()) return;
          if (error.code === 1) {
            journeyWatchGenerationRef.current += 1;
            journeyWatchStopRef.current?.();
            journeyWatchStopRef.current = null;
            setJourneyGpsStatus("permission_denied");
            setJourney((current) => current.status === "active"
              ? transitionJourney(current, "gps_error", { message: "Location permission was denied. Enable it in browser settings, then resume the journey." })
              : current);
          } else {
            setJourneyGpsStatus(error.code === 2 ? "unavailable" : "stale");
            setJourney((current) => current.status === "active"
              ? { ...current, error: error.code === 2 ? "The device location is temporarily unavailable." : "GPS timed out; waiting for another location update." }
              : current);
          }
        },
        { enableHighAccuracy: true, timeout: 15000, maximumAge: 3000 },
      );
      journeyWatchStopRef.current = stopWatching;
      const staleCheck = window.setInterval(() => {
        if (!isCurrentWatcher()) return;
        const latest = journeyRef.current.latestFix;
        if (journeyRef.current.status === "active" && latest && Date.now() - latest.timestamp > 30_000) {
          setJourneyGpsStatus("stale");
          setJourney((current) => current.status === "active"
            ? { ...current, error: "The last GPS fix is stale; waiting for a fresh location." }
            : current);
        }
      }, 5000);
      return () => {
        if (journeyWatchGenerationRef.current === watcherGeneration) journeyWatchGenerationRef.current += 1;
        stopWatching();
        if (journeyWatchStopRef.current === stopWatching) journeyWatchStopRef.current = null;
        window.clearInterval(staleCheck);
      };
    } catch (watchError) {
      setJourneyGpsStatus("unavailable");
      setJourney((current) => current.status === "active"
        ? transitionJourney(current, "gps_error", { message: (watchError as Error).message || "Could not start GPS tracking." })
        : current);
      return undefined;
    }
  }, [journey.status, journey.route?.route_id]);

  // Persist only active/paused journey metadata. GPS fixes are deliberately
  // excluded by the snapshot serializer.
  useEffect(() => {
    if (journey.status === "active" || journey.status === "paused") {
      saveJourneySnapshot(journey);
    } else if (journey.status === "ended") {
      clearJourneySnapshot();
    }
  }, [journey]);

  useEffect(() => {
    const saveBeforePageHide = () => {
      const current = journeyRef.current;
      if (current.status === "active" || current.status === "paused") {
        saveJourneySnapshot(current);
      }
    };
    window.addEventListener("pagehide", saveBeforePageHide);
    return () => window.removeEventListener("pagehide", saveBeforePageHide);
  }, []);

  const selectedRouteContextState = selectedRoute
    ? routeContextsById[selectedRoute.route_id]
    : undefined;
  const routeContext = selectedRouteContextState?.assessment ?? null;
  const routeContextLoading = selectedRouteContextState?.loading ?? false;
  const routeContextError = selectedRouteContextState?.error ?? "";
  const selectedRouteMonitoring = routeMonitoring?.route_id === selectedRoute?.route_id
    ? routeMonitoring
    : null;

  const requestRouteContext = async (route: Route) => {
    if (!route.geometry || route.geometry.coordinates.length < 2) {
      setRouteContextsById((current) => ({
        ...current,
        [route.route_id]: { assessment: null, loading: false, error: "This route has no usable geometry to assess." },
      }));
      return;
    }
    routeContextControllersRef.current.get(route.route_id)?.abort();
    const controller = new AbortController();
    routeContextControllersRef.current.set(route.route_id, controller);
    setRouteContextsById((current) => ({
      ...current,
      [route.route_id]: { assessment: current[route.route_id]?.assessment ?? null, loading: true, error: "" },
    }));
    const viewerToken = contextViewerToken.trim() || contextOperatorToken.trim();
    try {
      const response = await fetch(`/api/context/routes/${encodeURIComponent(route.route_id)}/assessment`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(viewerToken ? { Authorization: `Bearer ${viewerToken}` } : {}),
        },
        body: JSON.stringify({ route_geometry: route.geometry }),
        signal: controller.signal,
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        const detail = payload?.detail;
        throw new Error(typeof detail === "string" ? detail : detail?.message ?? `Context assessment failed (${response.status}).`);
      }
      const assessment = payload as RouteContextAssessment;
      if (assessment.route_id !== route.route_id) {
        throw new Error("The backend returned context for a different route. The result was not attached.");
      }
      if (routeContextControllersRef.current.get(route.route_id) === controller) {
        setRouteContextsById((current) => ({
          ...current,
          [route.route_id]: { assessment, loading: false, error: "" },
        }));
      }
    } catch (requestError) {
      if ((requestError as Error).name !== "AbortError" && routeContextControllersRef.current.get(route.route_id) === controller) {
        setRouteContextsById((current) => ({
          ...current,
          [route.route_id]: {
            assessment: current[route.route_id]?.assessment ?? null,
            loading: false,
            error: (requestError as Error).message || "Could not load contextual analysis.",
          },
        }));
      }
    } finally {
      if (routeContextControllersRef.current.get(route.route_id) === controller) {
        routeContextControllersRef.current.delete(route.route_id);
      }
    }
  };

  useEffect(() => () => {
    for (const controller of routeContextControllersRef.current.values()) controller.abort();
    routeContextControllersRef.current.clear();
  }, [response]);

  useEffect(() => {
    if (!selectedRoute?.geometry || !selectedRouteMonitoring || selectedRouteMonitoring.status !== "monitoring") return;
    const controller = new AbortController();
    const routeId = encodeURIComponent(selectedRoute.route_id);
    const body = JSON.stringify({ route_geometry: selectedRoute.geometry });
    const viewerToken = contextViewerToken.trim() || contextOperatorToken.trim();
    const readHeaders = {
      "Content-Type": "application/json",
      ...(viewerToken ? { Authorization: `Bearer ${viewerToken}` } : {}),
    };
    const timer = window.setInterval(async () => {
      try {
        const [assessmentResponse, sessionResponse] = await Promise.all([
          fetch(`/api/context/routes/${routeId}/assessment`, { method: "POST", headers: readHeaders, body, signal: controller.signal }),
          fetch(`/api/context/monitoring/${selectedRouteMonitoring.session_id}`, { headers: readHeaders, signal: controller.signal }),
        ]);
        const [assessmentPayload, sessionPayload] = await Promise.all([
          assessmentResponse.json().catch(() => ({})),
          sessionResponse.json().catch(() => ({})),
        ]);
        if (!assessmentResponse.ok || !sessionResponse.ok) {
          const detail = assessmentPayload?.detail ?? sessionPayload?.detail;
          throw new Error(typeof detail === "string" ? detail : detail?.message ?? "Monitoring updates are unavailable.");
        }
        if ((assessmentPayload as RouteContextAssessment).route_id !== selectedRoute.route_id) {
          throw new Error("The backend returned context for a different route.");
        }
        setRouteContextsById((current) => ({
          ...current,
          [selectedRoute.route_id]: { assessment: assessmentPayload as RouteContextAssessment, loading: false, error: "" },
        }));
        setRouteMonitoring(sessionPayload as RouteMonitoringSession);
      } catch (pollError) {
        if ((pollError as Error).name !== "AbortError") {
          setRouteContextsById((current) => ({
            ...current,
            [selectedRoute.route_id]: {
              assessment: current[selectedRoute.route_id]?.assessment ?? null,
              loading: false,
              error: "Monitoring updates were interrupted. Retry contextual analysis.",
            },
          }));
        }
      }
    }, 4000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [selectedRoute?.route_id, selectedRoute?.geometry, selectedRouteMonitoring?.status, selectedRouteMonitoring?.session_id, contextViewerToken, contextOperatorToken]);

  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/context/demo/config", { signal: controller.signal })
      .then(async (res) => {
        const data = await res.json();
        if (!res.ok) throw new Error(data?.detail?.message ?? "Local TEST/DEMO configuration is unavailable.");
        setDemoConfig(data as DemoConfig);
      })
      .catch((e) => { if ((e as Error).name !== "AbortError") setDemoError((e as Error).message); });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    const active = demoSnapshot?.session;
    if (!active || !["monitoring", "stopping"].includes(active.status)) return;
    const controller = new AbortController();
    const timer = window.setInterval(async () => {
      try {
        const res = await fetch(`/api/context/demo/monitoring/${active.session_id}`, { signal: controller.signal });
        const data = await res.json();
        if (!res.ok) throw new Error(data?.detail?.message ?? data?.detail ?? "TEST/DEMO status request failed.");
        setDemoSnapshot(data as DemoSnapshot);
        setDemoConfig((data as DemoSnapshot).demo);
      } catch (e) {
        if ((e as Error).name !== "AbortError") setDemoError((e as Error).message || "TEST/DEMO updates were interrupted.");
      }
    }, 1200);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [demoSnapshot?.session.status, demoSnapshot?.session.session_id]);

  const setSelectedRouteContextError = (message: string, assessment?: RouteContextAssessment) => {
    if (!selectedRoute) return;
    setRouteContextsById((current) => ({
      ...current,
      [selectedRoute.route_id]: {
        assessment: assessment ?? current[selectedRoute.route_id]?.assessment ?? null,
        loading: false,
        error: message,
      },
    }));
  };

  const startRouteMonitoring = async () => {
    if (!selectedRoute?.geometry) return;
    setRouteMonitoringSubmitting(true);
    setSelectedRouteContextError("");
    try {
      const res = await fetch(`/api/context/routes/${encodeURIComponent(selectedRoute.route_id)}/monitoring`, {
        method: "POST", headers: {
          "Content-Type": "application/json",
          ...(contextOperatorToken.trim() ? { Authorization: `Bearer ${contextOperatorToken.trim()}` } : {}),
        },
        body: JSON.stringify({ route_geometry: selectedRoute.geometry }),
      });
      const data = await res.json();
      if (!res.ok) {
        if (data?.detail?.assessment) setSelectedRouteContextError("Monitoring could not start for this route.", data.detail.assessment);
        throw new Error(typeof data?.detail === "string" ? data.detail : data?.detail?.message ?? "Unable to start route monitoring.");
      }
      setRouteMonitoring(data as RouteMonitoringSession);
    } catch (e) { setSelectedRouteContextError((e as Error).message || "Unable to start route monitoring."); }
    finally { setRouteMonitoringSubmitting(false); }
  };

  const stopRouteMonitoring = async () => {
    if (!selectedRouteMonitoring?.session_id) return;
    try {
      const res = await fetch(`/api/context/monitoring/${selectedRouteMonitoring.session_id}/stop`, { method: "POST", headers: {
        ...(contextOperatorToken.trim() ? { Authorization: `Bearer ${contextOperatorToken.trim()}` } : {}),
      } });
      const data = await res.json();
      if (!res.ok) throw new Error(typeof data?.detail === "string" ? data.detail : data?.detail?.message ?? "Unable to stop monitoring.");
      setRouteMonitoring(data as RouteMonitoringSession);
    } catch (e) { setSelectedRouteContextError((e as Error).message || "Unable to stop monitoring."); }
  };

  const startDemoMonitoring = async () => {
    setDemoSubmitting(true);
    setDemoError("");
    try {
      const res = await fetch("/api/context/demo/monitoring", { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data?.detail?.message ?? data?.detail ?? "Could not start the local TEST/DEMO source.");
      setDemoSnapshot(data as DemoSnapshot);
      setDemoConfig((data as DemoSnapshot).demo);
    } catch (e) { setDemoError((e as Error).message || "Could not start the local TEST/DEMO source."); }
    finally { setDemoSubmitting(false); }
  };

  const stopDemoMonitoring = async () => {
    const session = demoSnapshot?.session;
    if (!session) return;
    try {
      const res = await fetch(`/api/context/demo/monitoring/${session.session_id}/stop`, { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data?.detail?.message ?? data?.detail ?? "Could not stop TEST/DEMO processing.");
      setDemoSnapshot(data as DemoSnapshot);
    } catch (e) { setDemoError((e as Error).message || "Could not stop TEST/DEMO processing."); }
  };

  const selectedScore =
    selectedRoute?.osm_features?.safety_prediction?.safety_score
    ?? selectedRoute?.infrastructure_suitability?.score;

  const positiveReasons =
    selectedRoute?.osm_features?.explanation?.positive_reasons ?? [];

  const cautionReasons =
    selectedRoute?.osm_features?.explanation?.caution_reasons ?? [];

  /* The actual routing start: live GPS, or a manually searched place. */
  const selectedStart = useMemo<Coordinates | null>(() => {
    if (startMode === "manual" && manualStart) {
      return {
        latitude: manualStart.latitude,
        longitude: manualStart.longitude,
      };
    }

    return userLocation;
  }, [startMode, manualStart, userLocation]);

  const mapDestination = response
    ? response.destination.resolved ??
      (destination
        ? { latitude: destination.latitude, longitude: destination.longitude }
        : null)
    : destination
      ? { latitude: destination.latitude, longitude: destination.longitude }
      : null;

  const mapStart = response?.origin?.resolved ?? selectedStart;

  /* ---- FROM handlers ---- */

  function handleUseLiveLocation() {
    const chooseLiveOrigin = (coordinates: Coordinates) => {
      setUserLocation(coordinates);
      setLocationStatus("ready");
      setStartMode("live");
      setManualStart(null);
      setFromQuery("");
      setFromResults([]);
      setFromSearchError("");
      setFromShowResults(false);
      setFromSearchActive(false);
      setFromPanelOpen(false);
      setError("");
    };
    if (userLocation) {
      chooseLiveOrigin(userLocation);
      return;
    }
    if (locationStatus === "loading") return;
    if (!navigator.geolocation) {
      setLocationStatus("error");
      setError("Location services are unavailable in this browser. Search for a starting location instead.");
      return;
    }
    setLocationStatus("loading");
    setError("Requesting a one-time location fix for your route origin…");
    navigator.geolocation.getCurrentPosition(
      (position) => {
        const validation = normalizeGpsFix(position);
        if (!validation.ok) {
          setLocationStatus("error");
          setError(validation.reason);
          return;
        }
        chooseLiveOrigin(validation.fix);
      },
      (error) => {
        setLocationStatus("error");
        const message = error.code === 1
          ? "Location permission was denied. Search for a starting location or enable permission and try again."
          : error.code === 2
            ? "Your device could not determine a location. Search for a starting location instead."
            : "The location request timed out. Search for a starting location or try again.";
        setError(message);
      },
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 5000 },
    );
  }

  function handleOpenFromSearch() {
    setFromQuery(manualStart?.place_name ?? "");
    setFromResults([]);
    setFromSearchError("");
    setFromShowResults(false);
    setFromSearchActive(true);
    setFromPanelOpen(false);
  }

  function selectFromResult(place: SearchResult) {
    setManualStart(place);
    setStartMode("manual");
    setFromQuery(place.place_name);
    setFromSearchActive(false);
    setFromResults([]);
    setFromSearchError("");
    setFromShowResults(false);
    setFromActiveIndex(-1);
    setError("");
  }

  function clearManualStart() {
    setStartMode("live");
    setManualStart(null);
    setFromQuery("");
  }

  function handleFromSearchKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (!fromShowResults || fromResults.length === 0) {
      if (event.key === "Escape") {
        setFromSearchActive(false);
      }
      return;
    }

    if (event.key === "ArrowDown") {
      event.preventDefault();
      setFromActiveIndex((index) => (index + 1) % fromResults.length);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setFromActiveIndex(
        (index) => (index - 1 + fromResults.length) % fromResults.length,
      );
    } else if (event.key === "Enter") {
      if (fromActiveIndex >= 0 && fromActiveIndex < fromResults.length) {
        event.preventDefault();
        selectFromResult(fromResults[fromActiveIndex]);
      }
    } else if (event.key === "Escape") {
      setFromSearchActive(false);
    }
  }

  /* ---- TO (destination) handlers ---- */

  function selectDestination(place: SearchResult) {
    setDestination(place);
    setDestinationQuery(place.place_name);
    setSearchResults([]);
    setSearchError("");
    setShowResults(false);
    setActiveIndex(-1);
    setError("");

    const nextRecentDestinations = [
      place,
      ...recentDestinations.filter((item) =>
        item.place_name !== place.place_name
        || item.latitude !== place.latitude
        || item.longitude !== place.longitude
      ),
    ].slice(0, 5);
    setRecentDestinations(nextRecentDestinations);
    try {
      window.localStorage.setItem("safewalk.recent-destinations.v1", JSON.stringify(nextRecentDestinations));
    } catch {
      // Recent destinations are a convenience; storage may be unavailable.
    }
  }

  function startVoiceDestinationSearch() {
    const Recognition = getSpeechRecognitionConstructor(window as any);
    if (!Recognition) {
      setVoiceSearchMessage("Voice search is not supported in this browser. Use Chrome or type your destination.");
      return;
    }

    voiceRecognitionRef.current?.stop?.();
    const recognition = new Recognition();
    voiceRecognitionRef.current = recognition;
    recognition.lang = "en-IN";
    recognition.continuous = false;
    recognition.interimResults = false;
    recognition.maxAlternatives = 3;

    recognition.onstart = () => {
      setVoiceSearchListening(true);
      setVoiceSearchMessage("Listening… say a place name or address.");
      setSearchError("");
      setShowResults(false);
    };
    recognition.onresult = (event: any) => {
      const transcript = normalizeSpeechTranscript(event.results?.[0]?.[0]?.transcript);
      if (!transcript) {
        setVoiceSearchMessage("I couldn't hear a destination. Please try again or type it.");
        return;
      }
      setDestination(null);
      setResponse(null);
      setDestinationQuery(transcript);
      setShowResults(true);
      setVoiceSearchMessage(`Heard: “${transcript}” · choose the matching place below.`);
    };
    recognition.onerror = (event: any) => {
      const reason = event?.error === "not-allowed"
        ? "Microphone permission was blocked. Allow microphone access in your browser settings."
        : event?.error === "no-speech"
          ? "No speech detected. Try speaking a little closer to the microphone."
          : "Voice search couldn't start. You can still type or choose a point on the map.";
      setVoiceSearchMessage(reason);
      setVoiceSearchListening(false);
    };
    recognition.onend = () => {
      setVoiceSearchListening(false);
    };

    try {
      recognition.start();
    } catch {
      setVoiceSearchListening(false);
      setVoiceSearchMessage("Voice search is already active. Finish or cancel the current recording first.");
    }
  }

  function stopVoiceDestinationSearch() {
    voiceRecognitionRef.current?.stop?.();
    setVoiceSearchListening(false);
  }

  function openDestinationMapPicker() {
    setMapPickedDestination(
      destination
        ? { latitude: destination.latitude, longitude: destination.longitude }
        : null,
    );
    setShowResults(false);
    setSearchError("");
    setDestinationMapPickerOpen(true);
  }

  function closeDestinationMapPicker() {
    setDestinationMapPickerOpen(false);
    setMapPickedDestination(null);
  }

  function confirmMapPickedDestination() {
    if (!mapPickedDestination) return;
    const latitude = mapPickedDestination.latitude;
    const longitude = mapPickedDestination.longitude;
    selectDestination({
      place_name: `Map pin · ${latitude.toFixed(5)}, ${longitude.toFixed(5)}`,
      latitude,
      longitude,
      type: "map_pin",
      category: "Map selection",
    });
    closeDestinationMapPicker();
  }

  function clearDestination() {
    setDestination(null);
    setDestinationQuery("");
    setSearchResults([]);
    setSearchError("");
    setShowResults(false);
    setActiveIndex(-1);
    setResponse(null);
    setSelectedRouteId(null);
    setError("");
  }

  function handleSearchKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (!showResults || searchResults.length === 0) return;

    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActiveIndex((index) => (index + 1) % searchResults.length);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActiveIndex(
        (index) => (index - 1 + searchResults.length) % searchResults.length,
      );
    } else if (event.key === "Enter") {
      if (activeIndex >= 0 && activeIndex < searchResults.length) {
        event.preventDefault();
        selectDestination(searchResults[activeIndex]);
      }
    } else if (event.key === "Escape") {
      setShowResults(false);
    }
  }

  async function findSafeRoute(
    destinationOverride?: SearchResult,
    startOverride?: Coordinates,
    replaceActiveJourney = false,
  ) {
    if (routeRequestControllerRef.current && !routeRequestControllerRef.current.signal.aborted) return;
    setError("");

    const routeStart = startOverride ?? selectedStart;
    const routeDestination = destinationOverride ?? destination;

    if (!routeStart) {
      setError(
        "Choose a starting location, or allow location access, to find a walking route.",
      );
      return;
    }

    if (!routeDestination) {
      setError("Choose a destination from the search results.");
      return;
    }

    const samePoint =
      Math.abs(routeStart.latitude - routeDestination.latitude) < 0.0005 &&
      Math.abs(routeStart.longitude - routeDestination.longitude) < 0.0005;

    if (samePoint) {
      setError(
        "Start and destination resolve to the same coordinates. Choose a different destination; this offline search result may be an approximate road match, not the actual place.",
      );
      return;
    }

    routeRequestControllerRef.current?.abort();
    const controller = new AbortController();
    routeRequestControllerRef.current = controller;
    setLoading(true);

    try {
      const routeParams = new URLSearchParams({
        mode: routingMode,
        context_mode: contextMode,
      });
      if (routingMode === "offline") {
        routeParams.set("algorithm", "both");
        routeParams.set("k", "3");
      }
      const routeQuery = `?${routeParams.toString()}`;
      const result = await fetchWithDeadline(fetch, `/api/routes${routeQuery}`, {
        method: "POST",
        signal: controller.signal,
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          start: routeStart,
          start_name: startOverride ? null : startMode === "manual" ? manualStart?.place_name ?? null : null,
          destination: {
            latitude: routeDestination.latitude,
            longitude: routeDestination.longitude,
          },
          destination_name: routeDestination.place_name,
        }),
      }, 55_000);

      const data = await result.json();

      if (!result.ok) {
        const detail =
          typeof data?.detail === "string"
            ? data.detail
            : data?.detail?.message;

        throw new Error(
          detail || `Route request failed with status ${result.status}.`,
        );
      }

      if (routeRequestControllerRef.current === controller) {
        const routeCandidates = (data.routes ?? []) as Route[];
        const navigableRoutes = routeCandidates.filter(isNavigableRoute);
        const replacementRoute = replaceActiveJourney
          ? navigableRoutes.find((route) => route.route_id === data.recommended_route_id)
            ?? navigableRoutes[0]
            ?? null
          : null;

        setResponse(data);
        setSelectedRouteId(
          replacementRoute?.route_id
          ?? data.recommended_route_id
          ?? data.routes?.[0]?.route_id
          ?? null,
        );
        for (const pending of routeContextControllersRef.current.values()) pending.abort();
        routeContextControllersRef.current.clear();
        setRouteContextsById({});
        setRouteMonitoring(null);

        if (replaceActiveJourney) {
          if (!replacementRoute) {
            setError("The routing service did not return a navigation-eligible alternative route. Your current journey route remains unchanged.");
          } else {
            setJourney((current) => current.status === "active"
              ? transitionJourney(current, "reroute", replacementRoute)
              : current);
            routeDeviationRef.current = createRouteDeviationState();
            setRouteDeviation(routeDeviationRef.current);
          }
        }
      }
    } catch (requestError) {
      if (routeRequestControllerRef.current !== controller) return;
      if ((requestError as Error).name === "TimeoutError") {
        setError("Route request timed out after 55 seconds. Your previous route results are still available; you can try again.");
        return;
      }
      if ((requestError as Error).name === "AbortError") {
        setError("Route request cancelled. Your previous route results are still available.");
        return;
      }
      const isNetworkFailure = requestError instanceof TypeError;
      setError(
        routingMode === "offline" && !isOnline && isNetworkFailure
          ? "The local offline routing service could not be reached. Check that the backend and local graph are running."
          : requestError instanceof Error
            ? requestError.message
            : "Unable to calculate the walking route.",
      );
    } finally {
      if (routeRequestControllerRef.current === controller) {
        routeRequestControllerRef.current = null;
        setLoading(false);
      }
    }
  }

  function cancelRouteRequest() {
    routeRequestControllerRef.current?.abort();
  }

  function recalculateJourneyRoute() {
    const current = journeyRef.current;
    const fix = current.latestFix;
    if (current.status !== "active" || !current.route || !fix
      || Date.now() - fix.timestamp > 30_000
      || fix.accuracy > 30) {
      setError("A fresh GPS fix with accuracy of 30 m or better is required to recalculate this journey.");
      return;
    }

    const storedDestination = current.route.destination;
    const lastCoordinate = current.route.geometry.coordinates[current.route.geometry.coordinates.length - 1];
    const target: SearchResult = {
      place_name: storedDestination?.place_name ?? "Original journey destination",
      latitude: storedDestination?.latitude ?? lastCoordinate[1],
      longitude: storedDestination?.longitude ?? lastCoordinate[0],
      type: "journey_destination",
      category: "destination",
    };

    setDestination(target);
    setDestinationQuery(target.place_name);
    setSearchResults([]);
    setSearchError("");
    setShowResults(false);
    setActiveIndex(-1);
    void findSafeRoute(target, fix, true);
  }

  const journeyPanel = (
    <section aria-label="Pedestrian journey" className="rounded-3xl border border-violet-200 bg-violet-50/70 p-5">
      <div className="flex items-center justify-between gap-3">
        <div>
          <p className="text-xs font-bold uppercase tracking-[0.16em] text-violet-800">Journey</p>
          <h3 className="mt-1 text-lg font-bold text-slate-900">Pedestrian navigation</h3>
        </div>
        <span className="rounded-full bg-white px-3 py-1 text-xs font-semibold capitalize text-slate-700" role="status" aria-live="polite">{journey.status}</span>
      </div>
      <p className="mt-2 text-sm text-slate-700">
        {journey.route
          ? `Journey route: ${journey.route.rank ? `Route ${journey.route.rank}` : journey.route.route_id}`
          : "Start a foreground journey for the currently selected route."}
      </p>
      {journeyRestored && journey.status === "paused" && (
        <p className="mt-3 rounded-xl border border-violet-200 bg-white p-3 text-sm text-violet-950" role="status">
          Your previous journey was restored as paused after the page was refreshed. Resume to reacquire GPS.
        </p>
      )}
      {journeyIsRunning && selectedRoute && journey.route?.route_id !== selectedRoute.route_id && (
        <p className="mt-2 rounded-lg bg-amber-100 p-2 text-xs text-amber-900">You selected a different route. This journey remains on {journey.route?.route_id}; end it before starting another route.</p>
      )}
      {journeyProgress && journey.route && (
        <div className="mt-4 space-y-3">
          <div className="grid grid-cols-2 gap-2 text-sm">
            <div className="rounded-xl bg-white p-3"><span className="block text-xs text-muted-foreground">Distance remaining</span><strong>{formatDistance(journeyProgress.remainingDistanceM)}</strong></div>
            <div className="rounded-xl bg-white p-3"><span className="block text-xs text-muted-foreground">Est. time remaining</span><strong>{journeyProgress.remainingDurationS === null ? "Unavailable" : formatDuration(journeyProgress.remainingDurationS)}</strong></div>
          </div>
          <div>
            <div className="mb-1 flex justify-between text-xs text-slate-700"><span>Route progress</span><strong>{journeyProgress.percentComplete.toFixed(0)}%</strong></div>
            <div className="h-2 overflow-hidden rounded-full bg-white" role="progressbar" aria-label="Route progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(journeyProgress.percentComplete)}>
              <div className="h-full rounded-full bg-violet-700 transition-[width]" style={{ width: `${journeyProgress.percentComplete}%` }} />
            </div>
          </div>
          <p className="text-xs text-slate-600">Distance travelled along route: {formatDistance(journeyProgress.distanceTravelledM)}</p>
        </div>
      )}
      {journey.status === "active" && routeDeviation.status === "suspected" && (
        <div role="status" aria-live="polite" className="mt-4 rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950">
          GPS places you about {routeDeviation.distanceFromRouteM === null ? "—" : Math.round(routeDeviation.distanceFromRouteM)} m from the route. Checking another accurate location reading before flagging a deviation.
        </div>
      )}
      {journey.status === "active" && routeDeviation.status === "deviated" && (
        <div role="alert" className="mt-4 rounded-xl border border-red-300 bg-red-50 p-4 text-sm text-red-950">
          <p className="font-bold">You may have left the selected route.</p>
          <p className="mt-1">Latest GPS position is about {routeDeviation.distanceFromRouteM === null ? "—" : Math.round(routeDeviation.distanceFromRouteM)} m from the route. This is a GPS-based estimate, not proof of your exact position.</p>
          <button
            type="button"
            onClick={recalculateJourneyRoute}
            disabled={loading || !journey.latestFix || Date.now() - journey.latestFix.timestamp > 30_000 || journey.latestFix.accuracy > 30}
            className="mt-3 rounded-lg bg-red-800 px-3 py-2 text-xs font-bold text-white disabled:cursor-not-allowed disabled:opacity-50"
          >
            {loading ? "Recalculating…" : "Recalculate from my location"}
          </button>
        </div>
      )}
      <div className="mt-4 rounded-xl bg-white p-3 text-sm">
        <p><span className="font-semibold">GPS:</span> {journey.status === "paused" ? "Paused" : journeyGpsStatus.replaceAll("_", " ")}</p>
        {journey.latestFix && <p className="mt-1 text-xs text-slate-600">Accuracy ±{Math.round(journey.latestFix.accuracy)} m · fix {new Date(journey.latestFix.timestamp).toLocaleTimeString()}</p>}
        {journey.error && <p role="alert" className="mt-2 text-xs text-amber-900">{journey.error}</p>}
      </div>
      <div className="mt-3 flex flex-wrap gap-2">
        {(journey.status === "idle" || journey.status === "ended") && <button type="button" onClick={startJourney} disabled={!selectedRoute?.geometry || selectedRoute.geometry.coordinates.length < 2} className="inline-flex items-center gap-2 rounded-xl bg-violet-800 px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50"><Play className="h-4 w-4" />Start journey on selected route</button>}
        {journey.status === "active" && <>
          <button type="button" onClick={pauseJourney} className="inline-flex items-center gap-2 rounded-xl border border-violet-800 bg-white px-4 py-2.5 text-sm font-semibold text-violet-900"><Pause className="h-4 w-4" />Pause</button>
          <button type="button" onClick={endJourney} className="inline-flex items-center gap-2 rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-sm font-semibold text-slate-800"><Square className="h-4 w-4" />End journey</button>
        </>}
        {journey.status === "paused" && <>
          <button type="button" onClick={resumeJourney} className="inline-flex items-center gap-2 rounded-xl bg-violet-800 px-4 py-2.5 text-sm font-semibold text-white"><Play className="h-4 w-4" />Resume</button>
          <button type="button" onClick={endJourney} className="inline-flex items-center gap-2 rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-sm font-semibold text-slate-800"><Square className="h-4 w-4" />End journey</button>
        </>}
      </div>
      {journeyIsRunning && (
        <>
          <JourneySOSPanel
            active={journey.status === "active"}
            fix={journey.latestFix}
            destination={journey.route?.destination}
          />
          <JourneyCheckInPanel
            active={journey.status === "active"}
            onFindHelp={() => nearbyAssistanceRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })}
          />
        </>
      )}
      {journey.status === "active" && (
        <div ref={nearbyAssistanceRef} className="mt-4 scroll-mt-6">
          <NearbyAssistancePanel
            center={journeyAssistanceCenter}
            onSelectPlace={(place) => {
              if (!journeyAssistanceCenter) {
                setError("A fresh, accurate GPS fix is required before routing to an assistance location.");
                return;
              }

              const assistanceDestination: SearchResult = {
                place_name: place.place_name,
                latitude: place.latitude,
                longitude: place.longitude,
                type: place.type,
                category: "assistance",
              };
              setDestination(assistanceDestination);
              setDestinationQuery(place.place_name);
              setSearchResults([]);
              setSearchError("");
              setShowResults(false);
              setActiveIndex(-1);
              void findSafeRoute(assistanceDestination, journeyAssistanceCenter);
            }}
          />
        </div>
      )}
      {completedJourneySummary && (
        <JourneySummaryPanel
          summary={completedJourneySummary}
          onDismiss={() => setCompletedJourneySummary(null)}
        />
      )}
      <p className="mt-3 text-[11px] leading-4 text-slate-600">Foreground browser tracking only. The estimate scales the route’s original distance and duration; it does not use measured walking speed. Tracking may stop when the browser is closed or the device is locked. GPS stays in page memory and is not sent to the backend.</p>
    </section>
  );

  const showLanding = !response && !loading;

  const fromDisplayLabel =
    startMode === "manual" && manualStart
      ? manualStart.place_name
      : userLocation
        ? "Your location"
        : locationStatus === "error"
          ? "Location unavailable — tap to search"
          : locationStatus === "loading"
            ? "Locating you…"
            : "Choose starting location";

  return (
    <main className="min-h-[100dvh] bg-background text-foreground">
      <div className="fixed right-4 top-4 z-[1200]">
        <div className={`flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-semibold shadow-lg ${isOnline ? "border-emerald-200 bg-emerald-50 text-emerald-800" : "border-amber-300 bg-amber-50 text-amber-900"}`} role="status" aria-live="polite">
          <span className={`h-2 w-2 rounded-full ${isOnline ? "bg-emerald-600" : "bg-amber-600"}`} />
          {isOnline ? "Online" : "Offline mode"}
        </div>
      </div>
      {/* Marker styling for the Leaflet map */}
      <style>{`
        .safewalk-user-location-marker { position: relative; }
        .safewalk-user-dot {
          position: absolute; top: 4px; left: 4px;
          width: 14px; height: 14px; border-radius: 9999px;
          background: #2563eb; border: 3px solid #ffffff;
          box-shadow: 0 1px 4px rgba(0,0,0,0.35);
        }
        .safewalk-user-halo {
          position: absolute; top: -5px; left: -5px;
          width: 32px; height: 32px; border-radius: 9999px;
          background: rgba(37, 99, 235, 0.28);
          animation: safewalk-pulse 2s ease-out infinite;
        }
        @keyframes safewalk-pulse {
          0% { transform: scale(0.4); opacity: 0.8; }
          100% { transform: scale(1); opacity: 0; }
        }
        .safewalk-destination-marker,
        .safewalk-start-marker { position: relative; }
        .safewalk-pin {
          display: block; width: 26px; height: 26px;
          border-radius: 50% 50% 50% 0;
          background: #dc2626; border: 3px solid #ffffff;
          transform: rotate(-45deg);
          box-shadow: 0 2px 6px rgba(0,0,0,0.35);
        }
        .safewalk-start-pin {
          display: block; width: 22px; height: 22px;
          border-radius: 50% 50% 50% 0;
          background: #7c3aed; border: 3px solid #ffffff;
          transform: rotate(-45deg);
          box-shadow: 0 2px 6px rgba(0,0,0,0.35);
        }
      `}</style>

      <div className="mx-auto min-h-[100dvh] max-w-[1500px] px-4 py-5 sm:px-6 lg:px-8">
        {/* HEADER */}
        <header className="flex items-center justify-between gap-4 border-b border-border pb-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-primary text-primary-foreground sm:h-11 sm:w-11">
              <ShieldCheck className="h-5 w-5 sm:h-6 sm:w-6" />
            </div>

            <div>
              <h1 className="text-lg font-bold tracking-tight sm:text-xl">
                SafeWalk AI
              </h1>
              <p className="text-xs text-muted-foreground">
                Safer pedestrian routing
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 sm:gap-4">
            <Link
              href="/contextual-analysis"
              className="inline-flex items-center gap-2 rounded-full border border-border bg-card px-3 py-2 text-xs font-semibold text-foreground transition hover:bg-muted sm:px-4"
            >
              <Sparkles className="h-4 w-4 text-primary" />
              <span>Contextual analysis</span>
            </Link>
            <div className="hidden items-center gap-2 text-xs text-muted-foreground lg:flex">
              <Sparkles className="h-4 w-4" />
              <span>OpenStreetMap + Machine Learning</span>
            </div>
          </div>
        </header>

        {/* LANDING: HERO + FROM/TO */}
        {showLanding && (
          <>
            <section className="grid gap-8 pt-6 lg:grid-cols-[1.05fr_0.95fr] lg:items-center lg:gap-10 lg:pt-10">
              <div>
                <p className="text-xs font-bold uppercase tracking-[0.18em] text-primary">
                  Plan a safer walk
                </p>

                <h2 className="mt-3 text-4xl font-extrabold tracking-tight sm:text-5xl">
                  SafeWalk AI
                </h2>

                <p className="mt-2 text-xl font-semibold text-foreground/80 sm:text-2xl">
                  Find a safer way to walk.
                </p>

                <p className="mt-4 max-w-md text-sm leading-6 text-muted-foreground">
                  SafeWalk compares walking routes using real pedestrian
                  infrastructure from OpenStreetMap and a machine learning
                  infrastructure-suitability model — so you can compare
                  mapped pedestrian infrastructure instead of distance alone.
                </p>

                {/* FROM / TO */}
                <div className="mt-6 max-w-xl space-y-3">
                  <div>
                    <p className="mb-1.5 text-[11px] font-bold uppercase tracking-wide text-muted-foreground">
                      Routing mode
                    </p>
                    <div role="group" aria-label="Routing mode" className="grid grid-cols-2 gap-2">
                      <button
                        type="button"
                        aria-pressed={routingMode === "online"}
                        onClick={() => setRoutingMode("online")}
                        className={`rounded-xl border px-3 py-2.5 text-sm font-semibold transition ${routingMode === "online" ? "border-primary bg-primary/10 text-primary" : "border-border bg-card hover:bg-muted"}`}
                      >
                        Online · ORS
                      </button>
                      <button
                        type="button"
                        aria-pressed={routingMode === "offline"}
                        disabled={!offlineAvailable}
                        aria-disabled={!offlineAvailable}
                        onClick={() => offlineAvailable && setRoutingMode("offline")}
                        className={`rounded-xl border px-3 py-2.5 text-sm font-semibold transition ${routingMode === "offline" ? "border-primary bg-primary/10 text-primary" : "border-border bg-card"} ${!offlineAvailable ? "cursor-not-allowed opacity-60" : "hover:bg-muted"}`}
                      >
                        {offlineAvailable ? "Offline · Yen/MPS" : "Offline · graph unavailable"}
                      </button>
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">{offlineReason}</p>
                  </div>

                  <div>
                    <p className="mb-1.5 text-[11px] font-bold uppercase tracking-wide text-muted-foreground">
                      Route preference
                    </p>
                    <div role="group" aria-label="Route preference" className="grid grid-cols-2 gap-2">
                      <button
                        type="button"
                        aria-pressed={contextMode === "normal"}
                        onClick={() => setContextMode("normal")}
                        className={`rounded-xl border px-3 py-2.5 text-sm font-semibold transition ${contextMode === "normal" ? "border-primary bg-primary/10 text-primary" : "border-border bg-card hover:bg-muted"}`}
                      >
                        Normal · balanced
                      </button>
                      <button
                        type="button"
                        aria-pressed={contextMode === "night"}
                        onClick={() => setContextMode("night")}
                        className={`rounded-xl border px-3 py-2.5 text-sm font-semibold transition ${contextMode === "night" ? "border-primary bg-primary/10 text-primary" : "border-border bg-card hover:bg-muted"}`}
                      >
                        Night · lighting weighted
                      </button>
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {contextMode === "night"
                        ? "Night preference increases the weight of mapped lighting data. It cannot confirm that lights work or that a street is safe."
                        : "Normal preference balances mapped infrastructure suitability and route distance."}
                      {" "}Apply your selected preference when you calculate routes.
                    </p>
                  </div>
                  {/* FROM */}
                  <div ref={fromContainerRef} className="relative">
                    <p className="mb-1.5 text-[11px] font-bold uppercase tracking-wide text-muted-foreground">
                      From
                    </p>

                    {fromSearchActive ? (
                      <div className="flex items-center gap-3 rounded-2xl border border-border bg-card px-4 py-3.5 shadow-sm focus-within:ring-2 focus-within:ring-ring">
                        <Search className="h-5 w-5 shrink-0 text-muted-foreground" />

                        <input
                          type="text"
                          autoFocus
                          role="combobox"
                          aria-expanded={fromShowResults}
                          aria-controls="from-search-results"
                          aria-label="Search for a starting location"
                          value={fromQuery}
                          placeholder="Search starting location"
                          onChange={(event) => {
                            setFromQuery(event.target.value);
                          }}
                          onFocus={() => {
                            if (fromResults.length > 0 || fromSearchError) {
                              setFromShowResults(true);
                            }
                          }}
                          onKeyDown={handleFromSearchKeyDown}
                          className="min-w-0 flex-1 bg-transparent text-base outline-none placeholder:text-muted-foreground"
                        />

                        {userLocation && (                          <button
                            type="button"
                            onClick={handleUseLiveLocation}
                            title="Use my current location"
                            aria-label="Use my current location"
                            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-muted-foreground transition hover:bg-muted hover:text-foreground"
                          >
                            <Crosshair className="h-4 w-4" />
                          </button>
                        )}
                      </div>
                    ) : (
                      <button
                        type="button"
                        onClick={() => setFromPanelOpen((open) => !open)}
                        aria-haspopup="listbox"
                        aria-expanded={fromPanelOpen}
                        className="flex w-full items-center gap-3 rounded-2xl border border-border bg-card px-4 py-3.5 text-left shadow-sm transition hover:bg-muted/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        <span className="flex h-6 w-6 shrink-0 items-center justify-center">
                          {startMode === "manual" && manualStart ? (
                            <MapPin className="h-5 w-5 text-violet-600" />
                          ) : (
                            <span className="h-2.5 w-2.5 rounded-full bg-blue-600 ring-4 ring-blue-100" />
                          )}
                        </span>

                        <span className="min-w-0 flex-1 truncate text-sm font-semibold">
                          {fromDisplayLabel}
                        </span>

                        {startMode === "manual" && manualStart && (
                          <span
                            role="button"
                            tabIndex={0}
                            onClick={(event) => {
                              event.stopPropagation();
                              clearManualStart();
                            }}
                            onKeyDown={(event) => {
                              if (event.key === "Enter" || event.key === " ") {
                                event.preventDefault();
                                event.stopPropagation();
                                clearManualStart();
                              }
                            }}
                            aria-label="Clear starting location"
                            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-muted-foreground transition hover:bg-muted hover:text-foreground"
                          >
                            <X className="h-4 w-4" />
                          </span>
                        )}
                      </button>
                    )}

                    {/* FROM: choose live vs. manual */}
                    {fromPanelOpen && !fromSearchActive && (
                      <div
                        role="listbox"
                        className="absolute left-0 right-0 top-[64px] z-[1000] overflow-hidden rounded-2xl border border-border bg-card shadow-2xl"
                      >
                        <button
                          type="button"
                          role="option"
                          aria-selected={startMode === "live"}
                          onClick={handleUseLiveLocation}
                          className="flex w-full items-center gap-3 border-b border-border px-4 py-3.5 text-left hover:bg-muted"
                        >
                          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-blue-50">
                            <MapPin className="h-4 w-4 text-blue-600" />
                          </span>
                          <span>
                            <span className="block text-sm font-semibold">
                              Use my current location
                            </span>
                            <span className="mt-0.5 block text-xs text-muted-foreground">
                              One-time route origin; journey tracking starts only when you start a journey
                            </span>
                          </span>
                        </button>

                        <button
                          type="button"
                          role="option"
                          aria-selected={startMode === "manual"}
                          onClick={handleOpenFromSearch}
                          className="flex w-full items-center gap-3 px-4 py-3.5 text-left hover:bg-muted"
                        >
                          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-muted">
                            <Search className="h-4 w-4" />
                          </span>
                          <span className="text-sm font-semibold">
                            Search for a starting location
                          </span>
                        </button>
                      </div>
                    )}

                    {/* FROM: search results */}
                    {fromSearchActive && fromShowResults && (
                      <div
                        id="from-search-results"
                        role="listbox"
                        className="absolute left-0 right-0 top-[64px] z-[1000] max-h-80 overflow-y-auto rounded-2xl border border-border bg-card shadow-2xl"
                      >
                        {fromSearching && (
                          <div className="px-4 py-5 text-sm text-muted-foreground">
                            Searching nearby places...
                          </div>
                        )}

                        {!fromSearching && fromSearchError && (
                          <div className="px-4 py-5">
                            <p className="text-sm font-semibold text-destructive">
                              Search failed
                            </p>
                            <p className="mt-1 break-words text-xs text-muted-foreground">
                              {fromSearchError}
                            </p>
                          </div>
                        )}

                        {!fromSearching &&
                          !fromSearchError &&
                          fromResults.length === 0 && (
                            <div className="px-4 py-5">
                              <p className="text-sm font-semibold">
                                No places found
                              </p>
                              <p className="mt-1 text-xs text-muted-foreground">
                                No matching offline place is indexed. The local graph may contain roads but not this landmark yet.
                              </p>
                            </div>
                          )}

                        {!fromSearching &&
                          !fromSearchError &&
                          fromResults.map((place, index) => (
                            <button
                              type="button"
                              key={`${place.latitude}-${place.longitude}-${index}`}
                              role="option"
                              aria-selected={index === fromActiveIndex}
                              onClick={() => selectFromResult(place)}
                              onMouseEnter={() => setFromActiveIndex(index)}
                              className={`flex w-full items-start gap-3 border-b border-border px-4 py-3.5 text-left last:border-b-0 ${
                                index === fromActiveIndex
                                  ? "bg-muted"
                                  : "hover:bg-muted"
                              }`}
                            >
                              <div className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-muted">
                                <MapPin className="h-4 w-4" />
                              </div>
                              <div className="min-w-0">
                                <p className="truncate text-sm font-semibold">
                                  {place.place_name}
                                </p>
                                <p className="mt-1 truncate text-xs text-muted-foreground">
                                  {[place.category, place.city, place.state]
                                    .filter(Boolean)
                                    .join(" · ")}
                                </p>
                              </div>
                            </button>
                          ))}
                      </div>
                    )}
                  </div>

                  {/* TO */}
                  <div ref={toContainerRef} className="relative">
                    <p className="mb-1.5 text-[11px] font-bold uppercase tracking-wide text-muted-foreground">
                      To
                    </p>

                    <div className="flex items-center gap-3 rounded-2xl border border-border bg-card px-4 py-3.5 shadow-sm focus-within:ring-2 focus-within:ring-ring">
                      {destination ? (
                        <MapPin className="h-5 w-5 shrink-0 text-red-600" />
                      ) : (
                        <Search className="h-5 w-5 shrink-0 text-muted-foreground" />
                      )}

                      <input
                        type="text"
                        role="combobox"
                        aria-expanded={showResults}
                        aria-controls="destination-search-results"
                        aria-label="Search for a destination"
                        value={destinationQuery}
                        placeholder="Search a place, address or landmark"
                        autoComplete="off"
                        onChange={(event) => {
                          setDestinationQuery(event.target.value);
                          setDestination(null);
                          setResponse(null);
                          setError("");
                          setVoiceSearchMessage("");
                        }}
                        onFocus={() => {
                          if (searchResults.length > 0 || searchError) {
                            setShowResults(true);
                          }
                        }}
                        onKeyDown={handleSearchKeyDown}
                        className="min-w-0 flex-1 bg-transparent text-base outline-none placeholder:text-muted-foreground"
                      />

                      <button
                        type="button"
                        onClick={voiceSearchListening ? stopVoiceDestinationSearch : startVoiceDestinationSearch}
                        aria-label={voiceSearchListening ? "Stop voice search" : "Search destination by voice"}
                        title={voiceSearchListening ? "Stop listening" : "Search by voice"}
                        className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full transition ${voiceSearchListening ? "bg-red-100 text-red-700" : "text-muted-foreground hover:bg-muted hover:text-foreground"}`}
                      >
                        {voiceSearchListening ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
                      </button>

                      {destination && (
                        <button
                          type="button"
                          onClick={clearDestination}
                          aria-label="Clear selected destination"
                          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-muted-foreground transition hover:bg-muted hover:text-foreground"
                        >
                          <X className="h-4 w-4" />
                        </button>
                      )}
                    </div>

                    {voiceSearchMessage && (
                      <p className="mt-2 text-xs text-muted-foreground" role="status" aria-live="polite">
                        {voiceSearchMessage}
                      </p>
                    )}

                    <div className="mt-2 flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={openDestinationMapPicker}
                        className="inline-flex min-h-9 items-center gap-2 rounded-xl border border-border bg-card px-3 text-xs font-semibold text-foreground shadow-sm transition hover:bg-muted"
                      >
                        <Crosshair className="h-3.5 w-3.5" />
                        Choose on map
                      </button>
                      <span className="text-xs text-muted-foreground">or search by place name</span>
                    </div>

                    {!destination && !destinationQuery.trim() && (
                      <div className="mt-3 space-y-3">
                        <div>
                          <p className="mb-2 text-[11px] font-bold uppercase tracking-wide text-muted-foreground">
                            Explore nearby
                          </p>
                          <div className="flex flex-wrap gap-2">
                            {[
                              ["Hospitals", "hospitals near me"],
                              ["Pharmacies", "pharmacies near me"],
                              ["Cafes", "cafes near me"],
                              ["Bus stops", "bus stops near me"],
                            ].map(([label, query]) => (
                              <button
                                key={label}
                                type="button"
                                onClick={() => {
                                  if (!userLocation) {
                                    setVoiceSearchMessage("To find nearby options, choose “Use my current location” in the From field first. You can also type a specific place name.");
                                    setShowResults(false);
                                    return;
                                  }
                                  setVoiceSearchMessage("");
                                  setDestinationQuery(query);
                                  setDestination(null);
                                  setResponse(null);
                                  setShowResults(true);
                                }}
                                className="min-h-9 rounded-full border border-border bg-card px-3.5 text-xs font-semibold text-foreground transition hover:border-primary/50 hover:bg-muted"
                              >
                                {label}
                              </button>
                            ))}
                          </div>
                        </div>

                        {recentDestinations.length > 0 && (
                          <div>
                            <p className="mb-2 text-[11px] font-bold uppercase tracking-wide text-muted-foreground">
                              Recent destinations · saved on this device
                            </p>
                            <div className="flex flex-wrap gap-2">
                              {recentDestinations.slice(0, 4).map((place) => (
                                <button
                                  key={`${place.place_name}-${place.latitude}-${place.longitude}`}
                                  type="button"
                                  onClick={() => selectDestination(place)}
                                  className="inline-flex min-h-9 max-w-full items-center gap-2 rounded-full bg-muted/70 px-3.5 text-xs font-medium text-foreground transition hover:bg-muted"
                                >
                                  <Clock3 className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                                  <span className="truncate">{place.place_name}</span>
                                </button>
                              ))}
                            </div>
                          </div>
                        )}
                      </div>
                    )}

                    {showResults && (
                      <div
                        id="destination-search-results"
                        role="listbox"
                        className="absolute left-0 right-0 top-[64px] z-[1000] max-h-80 overflow-y-auto rounded-2xl border border-border bg-card shadow-2xl"
                      >
                        {searching && (
                          <div className="px-4 py-5 text-sm text-muted-foreground">
                            Searching nearby places...
                          </div>
                        )}

                        {!searching && searchError && (
                          <div className="border-b border-border bg-amber-50/70 px-4 py-3">
                            <p className="text-sm font-semibold text-amber-900">
                              Online search is unavailable
                            </p>
                            <p className="mt-1 break-words text-xs leading-5 text-amber-900/80">
                              {searchError}
                            </p>
                            <button
                              type="button"
                              onClick={openDestinationMapPicker}
                              className="mt-2 text-xs font-bold text-amber-950 underline underline-offset-2"
                            >
                              Choose the destination on the map instead
                            </button>
                          </div>
                        )}

                        {!searching &&
                          searchResults.length === 0 &&
                          !searchError && (
                            <div className="px-4 py-5">
                              <p className="text-sm font-semibold">
                                No places found
                              </p>
                              <p className="mt-1 text-xs text-muted-foreground">
                                No matching offline place is indexed. The local graph may contain roads but not this landmark yet.
                              </p>
                            </div>
                          )}

                        {!searching &&
                          searchResults.map((place, index) => (
                            <button
                              type="button"
                              key={`${place.latitude}-${place.longitude}-${index}`}
                              role="option"
                              aria-selected={index === activeIndex}
                              onClick={() => selectDestination(place)}
                              onMouseEnter={() => setActiveIndex(index)}
                              className={`flex w-full items-start gap-3 border-b border-border px-4 py-3.5 text-left last:border-b-0 ${
                                index === activeIndex
                                  ? "bg-muted"
                                  : "hover:bg-muted"
                              }`}
                            >
                              <div className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-muted">
                                <MapPin className="h-4 w-4" />
                              </div>
                              <div className="min-w-0">
                                <p className="truncate text-sm font-semibold">
                                  {place.place_name}
                                </p>
                                <p className="mt-1 truncate text-xs text-muted-foreground">
                                  {[place.category, place.city, place.state]
                                    .filter(Boolean)
                                    .join(" · ")}
                                </p>
                              </div>
                            </button>
                          ))}
                      </div>
                    )}
                  </div>
                </div>

                <button
                  type="button"
                  onClick={() => void findSafeRoute()}
                  disabled={loading || !destination || !selectedStart}
                  aria-label="Compare walking routes"
                  className="mt-4 flex min-h-12 w-full max-w-xl items-center justify-center gap-2 rounded-2xl bg-primary px-6 font-bold text-primary-foreground transition hover-elevate disabled:cursor-not-allowed disabled:opacity-50 sm:w-auto"
                >
                  {loading ? (
                    <>
                      <ShieldCheck className="h-4 w-4 animate-pulse" />
                      Analysing routes...
                    </>
                  ) : (
                    <>
                      Compare Walking Routes
                      <ArrowRight className="h-4 w-4" />
                    </>
                  )}
                </button>

                {loading && (
                  <button
                    type="button"
                    onClick={cancelRouteRequest}
                    className="mt-3 flex min-h-10 items-center justify-center gap-2 rounded-xl border border-border bg-card px-4 text-sm font-semibold text-foreground transition hover:bg-muted"
                  >
                    <X className="h-4 w-4" />
                    Cancel route request
                  </button>
                )}

                {error && (
                  <div className="mt-4 flex max-w-xl items-start gap-3 rounded-2xl border border-destructive/30 bg-destructive/10 p-4 text-sm text-destructive">
                    <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" />
                    <span>{error}</span>
                  </div>
                )}
              </div>

              {/* Preview map */}
              <div className="block">
                <AppMap
                  routes={[]}
                  selectedRouteId={null}
                  journeyRoute={journeyRouteForMap}
                  liveLocation={userLocation}
                  startPoint={mapStart}
                  startIsLive={startMode === "live"}
                  destination={
                    destination
                      ? {
                          latitude: destination.latitude,
                          longitude: destination.longitude,
                        }
                      : null
                  }
                  heightClassName="h-[300px] sm:h-[360px] lg:h-[420px]"
                />
              </div>
            </section>

            {journeyIsRunning && <div className="mt-6 max-w-xl">{journeyPanel}</div>}

            {/* FEATURE STRIP */}
            <section className="mt-8 grid gap-3 sm:grid-cols-3">
              <div className="rounded-2xl bg-muted/60 p-4">
                <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-card">
                  <Navigation className="h-4 w-4" />
                </div>
                <h3 className="mt-3 text-sm font-bold">
                  Start from anywhere
                </h3>
                <p className="mt-1 text-xs leading-5 text-muted-foreground">
                  Use your live location, or search a starting point — no
                  coordinates needed.
                </p>
              </div>

              <div className="rounded-2xl bg-muted/60 p-4">
                <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-card">
                  <RouteIcon className="h-4 w-4" />
                </div>
                <h3 className="mt-3 text-sm font-bold">
                  Compare walking routes
                </h3>
                <p className="mt-1 text-xs leading-5 text-muted-foreground">
                  Multiple routes are analysed instead of picking the
                  shortest path.
                </p>
              </div>

              <div className="rounded-2xl bg-muted/60 p-4">
                <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-card">
                  <ShieldCheck className="h-4 w-4" />
                </div>
                <h3 className="mt-3 text-sm font-bold">Compare infrastructure suitability</h3>
                <p className="mt-1 text-xs leading-5 text-muted-foreground">
                  OSM infrastructure and an ML model score each route's
                  pedestrian suitability.
                </p>
              </div>
            </section>
          </>
        )}

        {/* LOADING */}
        {loading && (
          <section className="mt-6 rounded-3xl border border-border bg-card p-10 text-center">
            <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-muted">
              <ShieldCheck className="h-7 w-7 animate-pulse" />
            </div>
            <h3 className="mt-4 text-xl font-bold">
              Comparing walking routes
            </h3>
            <p className="mt-2 text-sm text-muted-foreground">
              Comparing walking routes, mapped OpenStreetMap infrastructure and
              infrastructure-suitability estimates...
            </p>
            <button
              type="button"
              onClick={cancelRouteRequest}
              className="mt-5 inline-flex min-h-10 items-center justify-center gap-2 rounded-xl border border-border px-4 text-sm font-semibold hover:bg-muted"
            >
              <X className="h-4 w-4" /> Cancel route request
            </button>
          </section>
        )}

        {error && response && !loading && (
          <div className="mt-4 flex items-start gap-3 rounded-2xl border border-destructive/30 bg-destructive/10 p-4 text-sm text-destructive" role="alert">
            <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {/* RESULTS */}
        {response && selectedRoute && !loading && (
          <section className="mt-5 space-y-4">
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={clearDestination}
                aria-label="Search a different destination"
                className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full border border-border bg-card shadow-sm transition hover:bg-muted"
              >
                <ArrowLeft className="h-4 w-4" />
              </button>

              <div className="min-w-0 flex-1 rounded-2xl border border-border bg-card px-4 py-2.5 shadow-sm">
                <p className="truncate text-sm font-semibold">
                  <span className="text-muted-foreground">From </span>
                  {startMode === "manual" && manualStart
                    ? manualStart.place_name
                    : "Your location"}
                </p>
                <p className="mt-0.5 truncate text-sm font-semibold">
                  <span className="text-muted-foreground">To </span>
                  {destination?.place_name}
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="inline-flex items-center rounded-full border border-border bg-card px-3 py-1.5 text-xs font-semibold text-muted-foreground">
                Generated {response.routing_mode === "online" ? "online with ORS" : "offline with the local graph"}
              </div>
              <div className="inline-flex items-center rounded-full border border-border bg-card px-3 py-1.5 text-xs font-semibold text-muted-foreground">
                {response.context_mode === "night" ? "Night preference" : "Normal preference"}
              </div>
              {response.route_ranking && (
                <div className="inline-flex items-center rounded-full border border-border bg-card px-3 py-1.5 text-xs font-semibold text-muted-foreground">
                  {response.route_ranking.ranked_candidate_count > 0
                    ? `${response.route_ranking.ranked_candidate_count} scored · ${response.route_ranking.unranked_candidate_count} score unavailable`
                    : `${response.route_count} route alternatives · infrastructure scores unavailable`}
                </div>
              )}
            </div>
            {response.route_ranking && (
              <p className="text-xs text-muted-foreground">
                Comparison weights: {Math.round(response.route_ranking.weights.infrastructure * 100)}% infrastructure
                {response.route_ranking.weights.lighting > 0
                  ? ` · ${Math.round(response.route_ranking.weights.lighting * 100)}% lighting`
                  : ""}
                {" "}· {Math.round(response.route_ranking.weights.distance * 100)}% distance.
                {response.route_ranking.ranking_status !== "available"
                  ? " Scores withheld because required route evidence is incomplete."
                  : ""}
              </p>
            )}

            {response.algorithm_comparison && algorithmRouteStats && (
              <details className="rounded-2xl border border-primary/25 bg-card shadow-sm" aria-label="Researcher view: Yen and MPS 1999 comparison">
                <summary className="flex cursor-pointer list-none flex-wrap items-center justify-between gap-3 rounded-2xl px-5 py-4 transition hover:bg-muted/40">
                  <span>
                    <span className="block text-xs font-bold uppercase tracking-[0.16em] text-primary">Researcher / reviewer view</span>
                    <span className="mt-1 block text-lg font-bold">Yen vs MPS 1999 algorithm comparison</span>
                    <span className="mt-1 block text-xs text-muted-foreground">Runtime, candidate quality, route diversity and shared benchmark inputs</span>
                  </span>
                  <span className="rounded-full bg-muted px-3 py-1.5 text-xs font-semibold">
                    {response.algorithm_comparison.candidate_count} raw candidates · expand
                  </span>
                </summary>
                <div className="px-4 pb-4 sm:px-5">
                  <section className="rounded-2xl border-2 border-primary/30 bg-card p-5 shadow-sm" aria-label="Yen and MPS 1999 algorithm comparison">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <p className="text-xs font-bold uppercase tracking-[0.16em] text-primary">Objective 3 · primary algorithm comparison</p>
                    <h3 className="mt-1 text-2xl font-extrabold">Yen vs MPS 1999</h3>
                    <p className="mt-1 text-sm text-muted-foreground">Same pedestrian graph · same snapped endpoints · same edge-cost function · same K</p>
                  </div>
                  <span className="rounded-full bg-muted px-3 py-1.5 text-xs font-semibold">
                    {response.algorithm_comparison.candidate_count} raw candidates
                  </span>
                </div>

                <div className="mt-4 grid gap-3 md:grid-cols-2">
                  {(["yen", "mps1999"] as const).map((name) => {
                    const result = response.algorithm_comparison?.algorithms[name];
                    const stats = algorithmRouteStats[name];
                    if (!result) return null;
                    const isYen = name === "yen";
                    return (
                      <div key={name} className="rounded-xl border border-border p-4">
                        <div className="flex items-center gap-2">
                          <span className={`h-3 w-3 rounded-full ${isYen ? "bg-blue-600" : "bg-orange-600"}`} />
                          <p className="font-bold">{isYen ? "Yen’s K-shortest loopless paths" : "MPS 1999 unconstrained walks"}</p>
                        </div>
                        <p className="mt-2 text-sm font-semibold">{result.status === "ok" ? "Executed" : result.status.replaceAll("_", " ")}</p>
                        <div className="mt-3 grid grid-cols-2 gap-3 text-sm">
                          <div>
                            <p className="text-xs text-muted-foreground">Runtime · median</p>
                            <p className="text-lg font-bold tabular-nums">{result.execution_time_ms.toFixed(3)} ms</p>
                            <p className="text-xs text-muted-foreground">
                              {result.benchmark_run_count ?? 1} run(s)
                              {typeof result.execution_time_min_ms === "number" && typeof result.execution_time_max_ms === "number"
                                ? ` · ${result.execution_time_min_ms.toFixed(2)}–${result.execution_time_max_ms.toFixed(2)} ms`
                                : ""}
                            </p>
                          </div>
                          <div>
                            <p className="text-xs text-muted-foreground">Candidates returned</p>
                            <p className="text-lg font-bold tabular-nums">{result.returned_candidate_count}/{result.requested_candidate_count}</p>
                            <p className="text-xs text-muted-foreground">{stats.navigationCount} navigation eligible</p>
                          </div>
                          <div>
                            <p className="text-xs text-muted-foreground">Shortest navigable candidate</p>
                            <p className="font-bold tabular-nums">{stats.shortestNavigationDistanceM === null ? "N/A" : formatDistance(stats.shortestNavigationDistanceM)}</p>
                          </div>
                          <div>
                            <p className="text-xs text-muted-foreground">Repeated-node candidates</p>
                            <p className="font-bold tabular-nums">{stats.repeatedWalkCount}</p>
                            <p className="text-xs text-muted-foreground">Visible, dashed and not navigable</p>
                          </div>
                        </div>
                        {result.error && <p className="mt-2 text-xs text-destructive">{result.error}</p>}
                      </div>
                    );
                  })}
                </div>

                {response.algorithm_comparison.comparison_basis && (
                  <div className="mt-3 rounded-xl bg-muted/50 p-3 text-xs leading-5 text-muted-foreground">
                    <p className="font-semibold text-foreground">Shared benchmark inputs</p>
                    <p>
                      {response.algorithm_comparison.comparison_basis.graph_node_count.toLocaleString()} nodes · {response.algorithm_comparison.comparison_basis.graph_edge_count.toLocaleString()} directed edges ·
                      {" "}cost = {response.algorithm_comparison.comparison_basis.edge_weight} ({response.algorithm_comparison.comparison_basis.edge_weight_unit}) ·
                      {" "}K = {response.algorithm_comparison.comparison_basis.requested_k_per_algorithm} per algorithm ·
                      {" "}timing = {response.algorithm_comparison.comparison_basis.execution_time_statistic} of {response.algorithm_comparison.comparison_basis.benchmark_repetitions} runs
                    </p>
                  </div>
                )}

                <div className="mt-3 flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
                  <span className="inline-flex items-center gap-2"><span className="h-1 w-6 rounded bg-blue-600" />Yen paths</span>
                  <span className="inline-flex items-center gap-2"><span className="h-1 w-6 rounded bg-orange-600" />MPS 1999 paths</span>
                  <span className="inline-flex items-center gap-2"><span className="h-0 w-6 border-t-2 border-dashed border-muted-foreground" />Repeated-node raw walk · not navigable</span>
                  <span>Edge diversity: {(response.algorithm_comparison.route_diversity * 100).toFixed(1)}%</span>
                </div>
                <p className="mt-3 text-xs leading-5 text-muted-foreground">
                  Yen generates loopless alternatives. MPS 1999 ranks unconstrained walks and can revisit nodes. We retain every raw candidate for review; repeated-node candidates are excluded only from navigation, not hidden from the comparison. Runtime is algorithm execution time, not end-to-end request time.
                </p>
              </section>
                </div>
              </details>
            )}

            {response.origin?.warning && (
              <div className="rounded-2xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
                <div className="flex items-start gap-3">
                  <MapPin className="mt-0.5 h-4 w-4 shrink-0" />
                  <div>
                    <p className="font-bold">Starting point aligned to the walking network</p>
                    <p className="mt-1">{response.origin.warning}</p>
                  </div>
                </div>
              </div>
            )}

            <div className="grid gap-5 xl:grid-cols-[minmax(0,1.65fr)_390px]">
              <div className="order-1 space-y-5">
                {/* DESTINATION ADJUSTMENT */}
                {response.destination.adjusted && (
                  <div className="rounded-2xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
                    <div className="flex items-start gap-3">
                      <MapPin className="mt-0.5 h-4 w-4 shrink-0" />
                      <div>
                        <p className="font-bold">
                          Destination adjusted to a nearby walkable point
                        </p>
                        {response.destination.adjustment_reason && (
                          <p className="mt-1">
                            {response.destination.adjustment_reason}
                          </p>
                        )}
                      </div>
                    </div>
                  </div>
                )}

                {/* MAP */}
                <div className="overflow-hidden rounded-3xl border border-border bg-card shadow-sm">
                  <div className="flex items-center justify-between border-b border-border px-5 py-4">
                    <div>
                      <p className="text-xs font-bold uppercase tracking-[0.16em] text-muted-foreground">
                        Route overview
                      </p>
                      <h3 className="mt-1 font-bold">
                        {selectedRoute.route_id === response.recommended_route_id && selectedRoute.route_rank_status === "scored"
                      ? "Recommended route"
                      : "Selected walking route"}
                      </h3>
                    </div>

                    <span
                      className={`rounded-full border px-3 py-1 text-xs font-bold ${suitabilityBadge(
                        selectedScore,
                      )}`}
                    >
                      {typeof selectedScore === "number" && Number.isFinite(selectedScore)
                        ? `${Math.round(selectedScore)}/100`
                        : "N/A"}
                    </span>
                  </div>

                  <AppMap
                    routes={response.routes}
                    selectedRouteId={selectedRoute.route_id}
                    liveLocation={userLocation}
                    startPoint={mapStart}
                    startIsLive={startMode === "live"}
                    destination={mapDestination}
                    routeContext={routeContext}
                    journeyRoute={journeyRouteForMap}
                    liveLocationAccuracyM={journey.latestFix?.accuracy ?? userLocation?.accuracy ?? null}
                    heightClassName="h-[420px] sm:h-[520px]"
                  />
                </div>

                {/* ROUTE OPTIONS */}
                <div>
                  <div className="flex items-end justify-between">
                    <div>
                      <p className="text-xs font-bold uppercase tracking-[0.16em] text-muted-foreground">
                        Route options
                      </p>
                      <h3 className="mt-1 text-2xl font-bold">
                        Choose your walk
                      </h3>
                    </div>
                    <span className="text-sm text-muted-foreground">
                      {response.navigable_route_count ?? response.route_count} navigation-ready · {response.route_count} raw candidates
                    </span>
                  </div>

                  <div className="mt-4 space-y-3">
                    {response.routes.map((route, routeIndex) => {
                      const score =
                        route.osm_features?.safety_prediction?.safety_score
                        ?? route.infrastructure_suitability?.score;
                      const classification = route.osm_features?.safety_prediction?.safety_class;
                      const routeScore = route.route_score;
                      const lightingScore = route.lighting_score
                        ?? route.osm_features?.lighting_score
                        ?? route.osm_features?.ml_features?.lighting_score;
                      const establishments = route.establishment_distribution
                        ?? route.osm_features?.establishment_distribution;
                      const establishmentSummary = Object.entries(establishments?.by_category ?? {})
                        .flatMap(([, values]) => Object.entries(values).map(([kind, count]) => `${count} ${kind}`))
                        .slice(0, 4);
                      const selected =
                        route.route_id === selectedRoute.route_id;
                      const recommended =
                        route.route_id === response.recommended_route_id;

                      return (
                        <article
                          key={route.route_id}
                          className={`w-full rounded-2xl border p-4 transition ${
                            selected ? "border-primary bg-card shadow-sm" : "border-border bg-card"
                          }`}
                        >
                          <button
                            type="button"
                            aria-pressed={selected}
                            onClick={() => route.navigation_eligible !== false && setSelectedRouteId(route.route_id)}
                            disabled={route.navigation_eligible === false}
                            className="w-full text-left disabled:cursor-not-allowed disabled:opacity-70"
                          >
                            <div className="flex items-center justify-between gap-4">
                              <div className="flex items-center gap-3">
                                <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-muted">
                                  <RouteIcon className="h-5 w-5" />
                                </div>
                                <div>
                                  <p className="font-bold">
                                     {recommended
                                       ? route.route_rank_status === "scored"
                                         ? "Top-ranked by selected preference"
                                         : "Shortest available candidate · score unavailable"
                                       : route.algorithm
                                         ? `${route.algorithm === "mps1999" ? "MPS 1999" : "Yen"} · candidate ${route.algorithm_rank ?? "—"}`
                                         : `Walking alternative ${route.rank ?? routeIndex + 1}`}
                                  </p>
                                  <p className="mt-1 text-sm text-muted-foreground">{classification ?? suitabilityLabel(score)}</p>
                                </div>
                              </div>
                              <span className={`rounded-full border px-3 py-1 text-xs font-bold ${suitabilityBadge(score)}`}>
                                {typeof score === "number" && Number.isFinite(score) ? `${Math.round(score)}/100` : "N/A"}
                              </span>
                            </div>
                            <div className="mt-4 flex flex-wrap gap-4 text-sm text-muted-foreground">
                              <span className="inline-flex items-center gap-1.5"><RouteIcon className="h-4 w-4" />{formatDistance(route.distance_m)}</span>
                              <span className="inline-flex items-center gap-1.5"><Clock3 className="h-4 w-4" />{formatDuration(route.duration_s)}</span>
                              {typeof routeScore === "number" && Number.isFinite(routeScore) && <span className="inline-flex items-center gap-1.5"><Sparkles className="h-4 w-4" />Route score {routeScore.toFixed(1)}</span>}
                            </div>
                            <div className="mt-3 rounded-xl bg-slate-50 p-3 text-sm">
                              <p className="font-semibold text-slate-800">Infrastructure suitability index · {typeof score === "number" && Number.isFinite(score) ? `${Math.round(score)}/100` : "Score unavailable"}</p>
                              <p className="mt-1 text-xs text-slate-600">Classification: {suitabilityLabel(score, classification)}</p>
                              <p className="mt-1 text-xs text-slate-600">Heuristic ML infrastructure estimate; not a real-world safety probability.</p>
                              <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-600">
                                <span>
                                  Mapped lighting evidence: {typeof lightingScore === "number" && Number.isFinite(lightingScore)
                                    ? `${Math.round(lightingScore * 100)}/100`
                                    : "Unavailable"}
                                  {` · ${route.osm_features?.street_lamp_count ?? 0} mapped lamps, ${route.osm_features?.lit_feature_count ?? 0} explicitly lit features`}
                                </span>
                                <span>
                                  Named places in route corridor: {typeof establishments?.count === "number"
                                    ? establishments.count
                                    : "Unavailable"}
                                  {typeof establishments?.places_per_km === "number"
                                    ? ` · ${establishments.places_per_km.toFixed(2)}/km`
                                    : ""}
                                </span>
                              </div>
                              {route.score_breakdown && (
                                <p className="mt-1 text-xs text-slate-600">
                                  Score components: infrastructure {route.score_breakdown.infrastructure_score.toFixed(1)} × {Math.round(route.score_breakdown.weights.infrastructure * 100)}%
                                  {route.score_breakdown.weights.lighting > 0 && route.score_breakdown.lighting_score !== null
                                    ? ` · lighting ${route.score_breakdown.lighting_score.toFixed(1)} × ${Math.round(route.score_breakdown.weights.lighting * 100)}%`
                                    : ""}
                                  {` · distance ${route.score_breakdown.distance_score.toFixed(1)} × ${Math.round(route.score_breakdown.weights.distance * 100)}%`}
                                </p>
                              )}
                              {establishmentSummary.length > 0 && (
                                <p className="mt-1 text-xs text-slate-600">Mapped categories: {establishmentSummary.join(" · ")}</p>
                              )}
                              {establishments?.corridor_buffer_m && (
                                <p className="mt-1 text-xs text-slate-500">Counted within {establishments.corridor_buffer_m} m of route geometry.</p>
                              )}
                              <p className="mt-1 text-xs text-slate-500">
                                OSM place counts do not indicate opening hours, occupancy, foot traffic or safety.
                                {establishments?.status === "unavailable" && establishments.reason ? ` ${establishments.reason}` : ""}
                              </p>
                            </div>
                            {route.navigation_eligible === false && (
                              <p className="mt-3 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs leading-5 text-amber-900">
                                Not available for navigation: {route.rejection_reason ?? "This algorithm candidate does not satisfy navigation constraints."}
                              </p>
                            )}
                            {route.algorithm_metrics && (
                              <p className="mt-2 text-xs text-muted-foreground">
                                {route.algorithm === "mps1999" ? "MPS 1999" : "Yen"} · {route.algorithm_metrics.execution_time_ms?.toFixed(2) ?? "—"} ms · repeated nodes: {route.algorithm_metrics.repeated_node_count ?? 0}
                              </p>
                            )}
                          </button>

                        </article>
                      );
                    })}
                  </div>
                </div>
              </div>

              {/* RIGHT PANEL */}
              <aside className="order-2 space-y-4">
                {journeyPanel}
                <details className="rounded-2xl border border-teal-200 bg-teal-50/40" aria-label="Advanced route context and developer analysis">
                  <summary className="cursor-pointer list-none px-4 py-3 text-sm font-semibold text-teal-950 transition hover:bg-teal-50">
                    Advanced route context and experimental analysis
                    <span className="mt-1 block text-xs font-normal text-teal-900/75">
                      Optional camera-coverage checks, access controls and development diagnostics
                    </span>
                  </summary>
                  <div className="px-3 pb-3">
                    <div className="rounded-3xl border border-teal-200 bg-teal-50/70 p-5">
                  <div className="flex items-center justify-between gap-3">
                    <div>
                      <p className="text-xs font-bold uppercase tracking-[0.16em] text-teal-800">Route context</p>
                      <h3 className="mt-1 text-lg font-bold text-slate-900">Contextual Analysis</h3>
                    </div>
                    <span className="rounded-full bg-white px-3 py-1 text-xs font-semibold text-slate-700">
                      {routeContextLoading ? "Checking" : selectedRouteMonitoring?.status ?? routeContext?.status ?? "Not requested"}
                    </span>
                  </div>
                  <p className="mt-3 text-sm leading-5 text-slate-700">
                    Assessment for {selectedRoute?.route_id}. Contextual evidence is separate from the infrastructure-suitability index, is not a safety determination, and does not change route ranking.
                  </p>
                  <div className="mt-3 grid gap-2 rounded-xl bg-slate-100 p-3 text-xs">
                    <label className="grid gap-1 font-semibold text-slate-700">Viewer access token
                      <input type="password" autoComplete="off" value={contextViewerToken} onChange={(event) => setContextViewerToken(event.target.value)} className="rounded-lg border border-slate-300 bg-white px-3 py-2 font-normal" placeholder="Required to request analysis" />
                    </label>
                    <label className="grid gap-1 font-semibold text-slate-700">Operator access token
                      <input type="password" autoComplete="off" value={contextOperatorToken} onChange={(event) => setContextOperatorToken(event.target.value)} className="rounded-lg border border-slate-300 bg-white px-3 py-2 font-normal" placeholder="Required to start or stop monitoring" />
                    </label>
                    <p className="text-slate-600">Development shared tokens are held only in this page’s memory and are cleared on refresh. Do not use this token workflow as a production login.</p>
                  </div>
                  {routeContextError && <p role="alert" className="mt-3 rounded-xl bg-red-50 p-3 text-sm text-red-800">{routeContextError}</p>}
                  {routeContext ? <>
                    <div className="mt-4 grid grid-cols-2 gap-2 text-sm">
                      <div className="rounded-xl bg-white p-3"><span className="block text-xs text-muted-foreground">Route coverage</span><strong>{routeContext.camera_coverage.status}</strong></div>
                      <div className="rounded-xl bg-white p-3"><span className="block text-xs text-muted-foreground">Evidence freshness</span><strong>{routeContext.evidence_freshness}</strong></div>
                      <div className="rounded-xl bg-white p-3"><span className="block text-xs text-muted-foreground">Covered segments</span><strong>{routeContext.camera_coverage.covered_segment_count}/{routeContext.camera_coverage.total_segment_count}</strong></div>
                      <div className="rounded-xl bg-white p-3"><span className="block text-xs text-muted-foreground">Uncovered segments</span><strong>{routeContext.camera_coverage.uncovered_segments.length}</strong></div>
                    </div>
                    {routeContext.camera_coverage.camera_locations.length === 0 && <p className="mt-3 text-sm text-slate-700">{routeContext.data_sufficiency === "no_verified_camera_registry" ? "No verified production camera registry is configured, so camera observations are unavailable." : "No verified production camera coverage intersects this route."} Missing coverage does not establish that infrastructure is absent or indicate safety or danger.</p>}
                    <div className="mt-3 max-h-40 space-y-1 overflow-auto text-xs">
                      {routeContext.camera_coverage.segments.map((segment) => <div key={segment.segment_id} className="flex flex-wrap justify-between gap-x-2 rounded-lg bg-white px-3 py-2">
                        <span className="font-medium">{segment.segment_id}</span>
                        <span>{segment.coverage_status}{segment.camera_ids.length ? ` · ${segment.camera_ids.join(", ")}` : ""}</span>
                      </div>)}
                    </div>
                    {routeContext.camera_coverage.camera_locations.length > 0 ? <>
                      <p className="mt-3 text-xs text-slate-600">Teal route segments intersect verified coverage polygons; amber segments have no registered camera coverage. These are coverage records, not safety findings.</p>
                      <div className="mt-3 space-y-2">
                        {routeContext.camera_coverage.camera_locations.filter((camera) => !camera.is_demo).map((camera) => <div key={camera.camera_id} className="rounded-xl bg-white p-3 text-sm">
                          <p className="font-semibold">Verified camera {camera.camera_id}</p>
                          <p className="text-xs text-slate-600">Feed: {camera.feed_availability} · Processing: {camera.processing_status} · Evidence: {camera.evidence_freshness}</p>
                          <p className="text-xs text-slate-600">Last successful observation: {camera.last_successful_observation_at_utc ?? "none recorded"}</p>
                          <p className="text-xs text-slate-600">Associated segments: {camera.segment_ids.length ? camera.segment_ids.join(", ") : "none"}</p>
                        </div>)}
                      </div>
                      {routeContext.activity_by_camera.map((item) => <div key={item.camera_id} className="mt-3 rounded-xl bg-white p-3 text-sm">
                        <p className="font-semibold">Camera {item.camera_id} · {item.source_mode} source</p>
                        <p className="text-xs text-muted-foreground">Source: {routeContext.camera_coverage.camera_locations.find((camera) => camera.camera_id === item.camera_id)?.source_attribution ?? "unavailable"} · License: {routeContext.camera_coverage.camera_locations.find((camera) => camera.camera_id === item.camera_id)?.license ?? "unavailable"}</p>
                        <p className="mt-1">Pedestrian observations: {item.pedestrian_observation_count} · Vehicle observations: {item.vehicle_observation_count}</p>
                        <p className="text-xs text-muted-foreground">Window {item.observation_window_seconds}s · {item.observed_at_utc}</p>
                      </div>)}
                      <p className="mt-3 text-xs text-slate-700">Data sufficiency: {routeContext.data_sufficiency} · Route confidence: unavailable (not calibrated).</p>
                    </> : null}
                    {routeContext.monitoring.can_start && selectedRouteMonitoring?.status !== "monitoring" ? <button type="button" onClick={startRouteMonitoring} disabled={routeMonitoringSubmitting} className="mt-4 w-full rounded-xl bg-teal-800 px-4 py-3 text-sm font-semibold text-white disabled:opacity-50">{routeMonitoringSubmitting ? "Starting…" : "Start route monitoring"}</button> : null}
                    {selectedRouteMonitoring?.status === "monitoring" && <button type="button" onClick={stopRouteMonitoring} className="mt-4 w-full rounded-xl border border-teal-800 px-4 py-3 text-sm font-semibold text-teal-900">Stop monitoring</button>}
                    {!routeContext.monitoring.can_start && <p className="mt-3 text-xs text-slate-600">{routeContext.monitoring.reason ?? "Monitoring is not available."}</p>}
                    {routeContext.warnings.length > 0 && <p className="mt-3 text-xs text-amber-900">Data notes: {[...new Set(routeContext.warnings.flatMap((warning) => warning.codes))].join(", ")}</p>}
                  </> : !routeContextLoading && !routeContextError ? <div className="mt-3 rounded-xl bg-white p-3 text-sm text-slate-700">
                    <p>Context analysis has not been requested for this route yet. The request checks configured verified camera coverage and any route-associated observations.</p>
                    <button type="button" onClick={() => selectedRoute && void requestRouteContext(selectedRoute)} disabled={!selectedRoute?.geometry} className="mt-3 rounded-xl bg-teal-800 px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50">Request analysis for selected route</button>
                  </div> : routeContextLoading ? <p className="mt-3 text-sm text-slate-600">Loading route-specific contextual analysis…</p> : null}
                  <Link href="/contextual-analysis" className="mt-4 inline-flex text-sm font-semibold text-teal-900 underline">Analyze sample video (demo; not route-linked)</Link>

                  <details className="mt-5 rounded-2xl border border-border bg-muted/30 p-3">
                    <summary className="cursor-pointer list-none text-sm font-semibold text-muted-foreground">
                      Developer diagnostics · optional, not part of route scoring
                    </summary>
                    <div className="mt-3 rounded-2xl border-2 border-dashed border-orange-300 bg-orange-50 p-4">
                    <div className="flex items-center justify-between gap-2">
                      <div>
                        <p className="text-[11px] font-extrabold uppercase tracking-widest text-orange-800">TEST/DEMO SOURCE · DEVELOPMENT ONLY</p>
                        <h4 className="mt-1 font-bold text-slate-900">Real local YOLO + ByteTrack run</h4>
                      </div>
                      <span className="rounded-full bg-white px-2.5 py-1 text-xs font-bold text-orange-900">{demoSnapshot?.session.status ?? demoConfig?.status ?? "checking"}</span>
                    </div>
                    <p className="mt-2 text-xs leading-5 text-slate-700">
                      {demoConfig?.disclaimer ?? "Stock video is a test recording, not live or municipal CCTV."} Metrics attach only to the synthetic test route below, never to the selected route above.
                    </p>
                    {demoConfig && <div className="mt-3 text-xs text-slate-700">
                      <p><strong>{demoConfig.route_label}</strong> · {demoConfig.route_id}</p>
                      <p>Video: {demoConfig.sample_id} · {demoConfig.source_attribution} · <a className="underline" href={demoConfig.source_page} target="_blank" rel="noreferrer">source</a> · <a className="underline" href={demoConfig.license_url} target="_blank" rel="noreferrer">{demoConfig.license}</a></p>
                      <p>Sampling: every {demoConfig.frame_stride} source frames · {demoConfig.interval_seconds}s activity windows</p>
                    </div>}
                    {demoError && <p role="alert" className="mt-3 rounded-lg bg-red-100 p-2 text-xs text-red-900">{demoError}</p>}
                    {demoConfig?.available && (!demoSnapshot || !["monitoring", "stopping"].includes(demoSnapshot.session.status)) && <button type="button" onClick={startDemoMonitoring} disabled={demoSubmitting} className="mt-3 w-full rounded-xl bg-orange-700 px-3 py-2.5 text-sm font-bold text-white disabled:opacity-50">{demoSubmitting ? "Starting isolated CV worker…" : "Start TEST/DEMO video monitoring"}</button>}
                    {demoConfig && !demoConfig.available && <p className="mt-3 text-xs text-red-800">Unavailable: {demoConfig.unavailable_reason}</p>}
                    {demoSnapshot && (() => {
                      const activity = demoSnapshot.assessment.activity_by_camera.find((item) => item.is_demo);
                      const metrics = activity?.activity_metrics;
                      const sessionMetrics = activity?.session_summary;
                      return <div className="mt-3 space-y-3">
                        {(["monitoring", "stopping"].includes(demoSnapshot.session.status)) && <button type="button" onClick={stopDemoMonitoring} disabled={demoSnapshot.session.status === "stopping"} className="w-full rounded-xl border border-orange-800 bg-white px-3 py-2.5 text-sm font-bold text-orange-900 disabled:opacity-50">{demoSnapshot.session.status === "stopping" ? "Stopping worker…" : "Stop TEST/DEMO processing"}</button>}
                        <div className="grid grid-cols-2 gap-2 text-xs">
                          <div className="rounded-lg bg-white p-2.5"><span className="block text-muted-foreground">Demo route data</span><strong>{demoSnapshot.assessment.status}</strong></div>
                          <div className="rounded-lg bg-white p-2.5"><span className="block text-muted-foreground">Freshness</span><strong>{demoSnapshot.assessment.evidence_freshness}</strong></div>
                          <div className="rounded-lg bg-white p-2.5"><span className="block text-muted-foreground">Pedestrian observations (session)</span><strong>{sessionMetrics?.pedestrian_observation_count ?? 0}</strong></div>
                          <div className="rounded-lg bg-white p-2.5"><span className="block text-muted-foreground">Vehicle observations (session)</span><strong>{sessionMetrics?.vehicle_observation_count ?? 0}</strong></div>
                          <div className="rounded-lg bg-white p-2.5"><span className="block text-muted-foreground">Unique pedestrian tracks</span><strong>{sessionMetrics?.unique_pedestrian_track_count ?? 0}</strong></div>
                          <div className="rounded-lg bg-white p-2.5"><span className="block text-muted-foreground">Unique vehicle tracks</span><strong>{sessionMetrics?.unique_vehicle_track_count ?? 0}</strong></div>
                        </div>
                        {activity ? <>
                          <p className="text-xs text-slate-700">Assessment data: {demoSnapshot.assessment.data_sufficiency === "session_metrics_available_latest_window_partial" ? "Session totals are available; the final partial video window is separately marked insufficient." : demoSnapshot.assessment.data_sufficiency}</p>
                          <p className="text-xs text-slate-700">Last activity update: {activity.observed_at_utc} · Window {activity.observation_window_seconds}s · Tracking confidence mean: {activity.mean_detection_confidence?.toFixed(2) ?? "unavailable"}</p>
                          <p className="text-xs text-slate-700">Vehicle classes (session): {Object.entries(sessionMetrics?.vehicle_observation_count_by_class ?? {}).filter(([, count]) => count > 0).map(([label, count]) => `${label}: ${count}`).join(" · ") || "none observed"}</p>
                          <p className="text-xs text-slate-700">Frames processed: {sessionMetrics?.sampled_frame_count ?? 0} · YOLO detections: {sessionMetrics?.yolo_detection_count ?? 0} · ByteTrack observations: {sessionMetrics?.tracking_observation_count ?? 0} · Ratio: {sessionMetrics?.pedestrian_to_vehicle_observation_ratio?.toFixed(2) ?? "undefined (zero vehicles)"}</p>
                          {sessionMetrics && <p className="text-xs text-slate-700">Tracks observed in multiple frames: {sessionMetrics.tracks_observed_in_multiple_frames} of {sessionMetrics.track_summaries.length}. Track IDs are temporary labels within this one clip.</p>}
                          {(sessionMetrics?.track_summaries.length ?? 0) > 0 && <div className="rounded-lg bg-white p-3 text-xs"><p className="font-bold">Temporary clip-local tracks (not identities)</p><ul className="mt-1 space-y-1">{sessionMetrics?.track_summaries.map((track) => <li key={track.track_id}>Track {track.track_id} · {track.label} · {track.observation_count} observed frames · {track.observed_duration_seconds.toFixed(1)}s observed · sampled times {track.observed_timestamps_seconds.map((time) => time.toFixed(1)).join(", ")}s · mean confidence {track.confidence_values.length ? (track.confidence_values.reduce((sum, value) => sum + value, 0) / track.confidence_values.length).toFixed(2) : "n/a"}</li>)}</ul></div>}
                          {(demoSnapshot.assessment.camera_coverage.segments.length > 0) && <p className="text-xs text-slate-600">Synthetic camera coverage is test fixture geometry only. It is not drawn over the selected real route.</p>}
                        </> : <p className="text-xs text-slate-700">{demoSnapshot.session.status === "monitoring" ? "Processing video frames with the real model and tracker. The first 5-second activity window will appear after processing reaches its end." : "No activity window was produced; data is insufficient."}</p>}
                        {demoSnapshot.session.errors.length > 0 && <p role="alert" className="text-xs text-red-800">{demoSnapshot.session.errors.join(" · ")}</p>}
                        {sessionMetrics?.activity_over_time?.length ? <div className="rounded-lg bg-white p-3 text-xs"><p className="font-bold">Activity by video-time window</p>{sessionMetrics.activity_over_time.map((window) => <p key={window.interval_index} className="mt-1">{window.start_seconds.toFixed(0)}–{window.end_seconds.toFixed(0)}s: pedestrians {window.pedestrian_observation_count}, vehicles {window.vehicle_observation_count}</p>)}</div> : null}
                      </div>;
                    })()}
                    <p className="mt-3 text-[11px] leading-4 text-orange-900">DEMO FOOTAGE DISCLAIMER: Pexels stock recording, not CCTV; synthetic route coordinates; no relationship to this selected route. No safety score is calculated.</p>
                    </div>
                  </details>
                </div>
                
                  </div>
                </details>
                <div className="rounded-3xl border border-border bg-card p-5 shadow-sm">
                  <p className="text-xs font-bold uppercase tracking-[0.16em] text-muted-foreground">
                    SafeWalk recommendation
                  </p>
                  <h3 className="mt-2 text-xl font-bold">
                    {selectedRoute.route_id === response.recommended_route_id && selectedRoute.route_rank_status === "scored"
                      ? "Recommended route"
                      : "Selected route"}
                  </h3>

                  <div className="mt-5 flex items-center gap-4">
                    <div className="flex h-24 w-24 shrink-0 flex-col items-center justify-center rounded-3xl bg-muted">
                      <span className="text-3xl font-extrabold">
                        {typeof selectedScore === "number" && Number.isFinite(selectedScore)
                          ? Math.round(selectedScore)
                          : "--"}
                      </span>
                      <span className="text-xs font-semibold text-muted-foreground">
                        / 100
                      </span>
                    </div>

                    <div>
                      <p className="text-lg font-bold">
                        {suitabilityLabel(selectedScore)}
                      </p>
                      <p className="mt-1 text-sm text-muted-foreground">
                        {typeof selectedScore === "number" && Number.isFinite(selectedScore)
                          ? "Relative pedestrian infrastructure suitability"
                          : "An infrastructure score is not available for this route yet. Its distance and geometry are shown, but SafeWalk will not guess a suitability rating."}
                      </p>
                    </div>
                  </div>

                  <div className="mt-5 grid grid-cols-2 gap-3">
                    <div className="rounded-2xl border border-border p-3">
                      <p className="text-xs text-muted-foreground">
                        Distance
                      </p>
                      <p className="mt-1 text-lg font-bold">
                        {formatDistance(selectedRoute.distance_m)}
                      </p>
                    </div>

                    <div className="rounded-2xl border border-border p-3">
                      <p className="text-xs text-muted-foreground">
                        Walk time
                      </p>
                      <p className="mt-1 text-lg font-bold">
                        {formatDuration(selectedRoute.duration_s)}
                      </p>
                    </div>
                  </div>
                </div>

                <div className="rounded-3xl border border-border bg-card p-5">
                  <div className="flex items-center gap-2">
                    <ShieldCheck className="h-5 w-5" />
                    <h3 className="font-bold">Why this route?</h3>
                  </div>

                  <p className="mt-2 text-sm leading-6 text-muted-foreground">
                    {selectedRoute.route_score !== undefined
                      ? response.recommendation?.reason ?? "This route was ranked using its available infrastructure score and relative distance."
                      : "No infrastructure ranking was produced because the available route evidence or scoring coverage is incomplete."}
                  </p>

                  {positiveReasons.length > 0 && (
                    <div className="mt-4 space-y-2">
                      {positiveReasons.slice(0, 5).map((reason) => (
                        <div
                          key={reason}
                          className="flex gap-2 rounded-xl bg-emerald-50 p-3 text-sm text-emerald-900"
                        >
                          <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" />
                          <span>{reason}</span>
                        </div>
                      ))}
                    </div>
                  )}

                  {cautionReasons.length > 0 && (
                    <div className="mt-3 space-y-2">
                      {cautionReasons.slice(0, 4).map((reason) => (
                        <div
                          key={reason}
                          className="flex gap-2 rounded-xl bg-amber-50 p-3 text-sm text-amber-900"
                        >
                          <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" />
                          <span>{reason}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="rounded-3xl border border-border bg-card p-5">
                  <div className="flex items-center gap-2">
                    <Sparkles className="h-5 w-5" />
                    <h3 className="font-bold">How SafeWalk decides</h3>
                  </div>

                  {selectedRoute.score_breakdown ? (
                    <>
                      <div className="mt-4 space-y-3 text-sm">
                        <div className="flex justify-between gap-3">
                          <span>Mapped infrastructure</span>
                          <span className="font-semibold tabular-nums">
                            {selectedRoute.score_breakdown.infrastructure_score.toFixed(1)} × {Math.round(selectedRoute.score_breakdown.weights.infrastructure * 100)}%
                          </span>
                        </div>
                        {selectedRoute.score_breakdown.weights.lighting > 0 && selectedRoute.score_breakdown.lighting_score !== null && (
                          <div className="flex justify-between gap-3">
                            <span>Mapped lighting</span>
                            <span className="font-semibold tabular-nums">
                              {selectedRoute.score_breakdown.lighting_score.toFixed(1)} × {Math.round(selectedRoute.score_breakdown.weights.lighting * 100)}%
                            </span>
                          </div>
                        )}
                        <div className="flex justify-between gap-3">
                          <span>Relative distance</span>
                          <span className="font-semibold tabular-nums">
                            {selectedRoute.score_breakdown.distance_score.toFixed(1)} × {Math.round(selectedRoute.score_breakdown.weights.distance * 100)}%
                          </span>
                        </div>
                      </div>
                      <p className="mt-4 text-xs leading-5 text-muted-foreground">
                        This is a relative mapped-infrastructure suitability comparison, not a real-world safety or accident-probability prediction.
                      </p>
                    </>
                  ) : (
                    <div className="mt-4 space-y-2 text-sm leading-6 text-muted-foreground">
                      <p>
                        SafeWalk compares mapped pedestrian infrastructure and route distance. In Night preference, mapped lighting is also included.
                      </p>
                      <p>
                        No score is shown here because required route evidence or scoring coverage is incomplete. We keep the route visible rather than inventing a rating.
                      </p>
                    </div>
                  )}
                </div>
              </aside>
            </div>
          </section>
        )}

        {locationStatus === "error" && showLanding && (
          <p className="sr-only" role="status">
            Location access is unavailable. You can still search for a
            starting location and a destination to calculate a route.
          </p>
        )}
      </div>

      {destinationMapPickerOpen && (() => {
        const pickerCenter = mapPickedDestination
          ?? (destination
            ? { latitude: destination.latitude, longitude: destination.longitude }
            : null)
          ?? selectedStart
          ?? userLocation
          ?? { latitude: 12.9716, longitude: 77.5946 };

        return (
          <div className="fixed inset-0 z-[2000] flex items-center justify-center bg-black/60 p-3 backdrop-blur-sm sm:p-6">
            <section
              role="dialog"
              aria-modal="true"
              aria-labelledby="destination-map-picker-title"
              className="flex h-[min(92vh,900px)] w-full max-w-5xl flex-col overflow-hidden rounded-3xl border border-border bg-card shadow-2xl"
            >
              <header className="flex items-start justify-between gap-4 border-b border-border px-4 py-4 sm:px-6">
                <div>
                  <h2 id="destination-map-picker-title" className="text-lg font-bold">
                    Choose destination on map
                  </h2>
                  <p className="mt-1 text-sm text-muted-foreground">
                    Tap or click anywhere on the map to place your destination pin.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={closeDestinationMapPicker}
                  aria-label="Close map picker"
                  className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-border text-muted-foreground transition hover:bg-muted hover:text-foreground"
                >
                  <X className="h-4 w-4" />
                </button>
              </header>

              <div className="relative min-h-0 flex-1 bg-muted">
                <MapContainer
                  center={[pickerCenter.latitude, pickerCenter.longitude]}
                  zoom={14}
                  scrollWheelZoom
                  zoomControl
                  className="h-full w-full"
                  style={{ background: "hsl(var(--muted))" }}
                >
                  <TileLayer
                    attribution="&copy; OpenStreetMap contributors"
                    url={TILE_URL}
                  />
                  <DestinationMapClickHandler
                    selected={mapPickedDestination}
                    onSelect={setMapPickedDestination}
                  />
                </MapContainer>
                <div className="pointer-events-none absolute left-1/2 top-4 z-[500] -translate-x-1/2 rounded-full border border-border bg-card/95 px-4 py-2 text-xs font-semibold text-foreground shadow-lg">
                  <MapPin className="mr-1.5 inline h-3.5 w-3.5 text-red-600" />
                  {mapPickedDestination ? "Destination pin placed" : "Tap the map to drop a pin"}
                </div>
              </div>

              <footer className="flex flex-col gap-3 border-t border-border px-4 py-4 sm:flex-row sm:items-center sm:justify-between sm:px-6">
                <div className="min-w-0 text-sm">
                  {mapPickedDestination ? (
                    <>
                      <p className="font-semibold text-foreground">Selected coordinates</p>
                      <p className="mt-0.5 break-all text-xs text-muted-foreground tabular-nums">
                        {mapPickedDestination.latitude.toFixed(6)}, {mapPickedDestination.longitude.toFixed(6)}
                      </p>
                    </>
                  ) : (
                    <p className="text-sm text-muted-foreground">
                      No point selected. Tap the map to choose a destination.
                    </p>
                  )}
                </div>
                <div className="flex shrink-0 gap-2">
                  <button
                    type="button"
                    onClick={closeDestinationMapPicker}
                    className="min-h-10 rounded-xl border border-border px-4 text-sm font-semibold transition hover:bg-muted"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    onClick={confirmMapPickedDestination}
                    disabled={!mapPickedDestination}
                    className="min-h-10 rounded-xl bg-primary px-4 text-sm font-bold text-primary-foreground transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    Use this destination
                  </button>
                </div>
              </footer>
            </section>
          </div>
        );
      })()}
    </main>
  );
}