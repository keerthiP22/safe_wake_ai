import { useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import {
  CircleMarker,
  MapContainer,
  Popup,
  TileLayer,
  useMap,
} from "react-leaflet";
import "leaflet/dist/leaflet.css";

import {
  buildNearbyAssistanceUrl,
  normalizeNearbyAssistanceResponse,
  type AssistanceCategory,
  type NearbyAssistancePlace,
} from "@/lib/nearby-assistance.mjs";

type Coordinates = {
  latitude: number;
  longitude: number;
};

type NearbyAssistancePanelProps = {
  /** Current or most recently observed GPS location. */
  center: Coordinates | null;
  /** Called when the user chooses a location to use as a destination. */
  onSelectPlace?: (place: NearbyAssistancePlace) => void;
  initialCategory?: AssistanceCategory;
  className?: string;
};

const CATEGORY_OPTIONS: {
  id: AssistanceCategory;
  label: string;
  description: string;
}[] = [
  { id: "police", label: "Police", description: "Police stations" },
  { id: "hospital", label: "Hospitals", description: "Hospitals and clinics" },
  { id: "pharmacy", label: "Pharmacies", description: "Nearby pharmacies" },
  { id: "transport", label: "Transport", description: "Bus and rail stops" },
];

const RADIUS_OPTIONS = [
  { value: 1500, label: "1.5 km" },
  { value: 3000, label: "3 km" },
  { value: 5000, label: "5 km" },
];

function formatDistance(distanceM: number): string {
  return distanceM < 1000
    ? `${Math.round(distanceM)} m`
    : `${(distanceM / 1000).toFixed(1)} km`;
}

function placeIdentity(place: NearbyAssistancePlace): string {
  return `${place.osm_type}:${place.osm_id ?? `${place.latitude},${place.longitude}`}`;
}

function FitAssistanceMap({ points }: { points: [number, number][] }) {
  const map = useMap();

  useEffect(() => {
    if (points.length === 0) return;
    if (points.length === 1) {
      map.setView(points[0], 15);
      return;
    }

    const bounds = L.latLngBounds(
      points.map(([latitude, longitude]) => L.latLng(latitude, longitude)),
    );
    map.fitBounds(bounds.pad(0.18), { maxZoom: 15 });
  }, [map, points]);

  return null;
}

export function NearbyAssistancePanel({
  center,
  onSelectPlace,
  initialCategory = "police",
  className = "",
}: NearbyAssistancePanelProps) {
  const [category, setCategory] = useState<AssistanceCategory>(initialCategory);
  const [radiusM, setRadiusM] = useState(3000);
  const [places, setPlaces] = useState<NearbyAssistancePlace[]>([]);
  const [searchedCenter, setSearchedCenter] = useState<Coordinates | null>(null);
  const [searchedCategory, setSearchedCategory] = useState<AssistanceCategory | null>(null);
  const [selectedPlaceId, setSelectedPlaceId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [hasSearched, setHasSearched] = useState(false);
  const controllerRef = useRef<AbortController | null>(null);
  const requestIdRef = useRef(0);

  useEffect(() => () => {
    requestIdRef.current += 1;
    controllerRef.current?.abort();
  }, []);

  const mapPoints = useMemo<[number, number][]>(
    () => [
      ...(searchedCenter ? [[searchedCenter.latitude, searchedCenter.longitude] as [number, number]] : []),
      ...places.map((place) => [place.latitude, place.longitude] as [number, number]),
    ],
    [places, searchedCenter],
  );

  const searchNearby = async () => {
    if (!center || !Number.isFinite(center.latitude) || !Number.isFinite(center.longitude)) {
      setError("Your current location is unavailable. Enable location access or choose a starting point first.");
      return;
    }

    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    const requestId = ++requestIdRef.current;
    const location = { latitude: center.latitude, longitude: center.longitude };

    setLoading(true);
    setError("");
    setSelectedPlaceId(null);

    try {
      const url = buildNearbyAssistanceUrl({
        ...location,
        category,
        radiusM,
        limit: 100,
      });
      const response = await fetch(url, {
        method: "GET",
        headers: { Accept: "application/json" },
        signal: controller.signal,
      });
      const payload: unknown = await response.json().catch(() => null);

      if (!response.ok) {
        const detail = (payload as { detail?: unknown } | null)?.detail;
        throw new Error(
          typeof detail === "string"
            ? detail
            : `Nearby assistance search failed (HTTP ${response.status}).`,
        );
      }

      const normalized = normalizeNearbyAssistanceResponse(payload, category);
      if (requestId !== requestIdRef.current) return;

      setPlaces(normalized);
      setSearchedCenter(location);
      setSearchedCategory(category);
      setHasSearched(true);
    } catch (searchError) {
      if ((searchError as Error).name !== "AbortError" && requestId === requestIdRef.current) {
        setError((searchError as Error).message || "Nearby assistance is temporarily unavailable.");
      }
    } finally {
      if (requestId === requestIdRef.current) setLoading(false);
    }
  };

  const selectPlace = (place: NearbyAssistancePlace) => {
    setSelectedPlaceId(placeIdentity(place));
    onSelectPlace?.(place);
  };

  const mapKey = searchedCenter
    ? `${searchedCenter.latitude.toFixed(5)}:${searchedCenter.longitude.toFixed(5)}`
    : "no-search";

  return (
    <section className={[`rounded-3xl border border-border bg-card p-4 shadow-sm sm:p-5`, className].filter(Boolean).join(" ")}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-xs font-bold uppercase tracking-[0.16em] text-muted-foreground">
            Journey assistance
          </p>
          <h2 className="mt-1 text-xl font-bold text-foreground">Nearby assistance</h2>
          <p className="mt-1 max-w-xl text-sm text-muted-foreground">
            Find mapped support locations around your current position.
          </p>
        </div>
        <span className="rounded-full bg-muted px-3 py-1 text-xs font-semibold text-muted-foreground">
          OpenStreetMap
        </span>
      </div>

      <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
        {CATEGORY_OPTIONS.map((option) => {
          const active = category === option.id;
          return (
            <button
              key={option.id}
              type="button"
              aria-pressed={active}
              onClick={() => setCategory(option.id)}
              className={`min-h-16 rounded-xl border p-3 text-left transition ${active
                ? "border-primary bg-primary/5 text-foreground ring-1 ring-primary/20"
                : "border-border bg-background text-muted-foreground hover:bg-muted"}`}
            >
              <span className="block text-sm font-bold">{option.label}</span>
              <span className="mt-1 block text-[11px] leading-4">{option.description}</span>
            </button>
          );
        })}
      </div>

      <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-end">
        <label className="grid flex-1 gap-1 text-xs font-semibold text-muted-foreground">
          Search radius
          <select
            value={radiusM}
            onChange={(event) => setRadiusM(Number(event.target.value))}
            className="h-10 rounded-xl border border-border bg-background px-3 text-sm font-medium text-foreground"
          >
            {RADIUS_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>{option.label}</option>
            ))}
          </select>
        </label>
        <button
          type="button"
          onClick={() => void searchNearby()}
          disabled={loading || !center}
          className="inline-flex h-10 items-center justify-center gap-2 rounded-xl bg-primary px-4 text-sm font-semibold text-primary-foreground transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {loading ? "Searching…" : hasSearched ? "Refresh locations" : "Find nearby help"}
        </button>
      </div>

      {error && (
        <div role="alert" className="mt-3 rounded-xl border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">
          {error}
        </div>
      )}

      {!center && (
        <p className="mt-3 rounded-xl bg-muted p-3 text-sm text-muted-foreground">
          Location access is needed to search around you. The app will not search until a location is supplied.
        </p>
      )}

      {hasSearched && searchedCategory && (
        <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
          <div>
            <p className="text-sm font-semibold text-foreground">
              {CATEGORY_OPTIONS.find((option) => option.id === searchedCategory)?.label} nearby
            </p>
            <p className="text-xs text-muted-foreground">
              {places.length} mapped result{places.length === 1 ? "" : "s"} within {formatDistance(radiusM)}
            </p>
          </div>
          {places.length > 0 && (
            <span className="text-xs text-muted-foreground">Sorted by straight-line distance</span>
          )}
        </div>
      )}

      {hasSearched && places.length === 0 && !loading && !error && (
        <div className="mt-3 rounded-xl bg-muted p-4 text-sm text-muted-foreground">
          No matching named places were returned for this search. This does not prove that no assistance services exist nearby; OpenStreetMap coverage may be incomplete.
        </div>
      )}

      {hasSearched && places.length > 0 && searchedCenter && (
        <div className="mt-4 grid gap-4 lg:grid-cols-[1.1fr_0.9fr]">
          <div className="order-2 min-w-0 lg:order-1">
            <div className="mb-2 flex items-center justify-between">
              <h3 className="text-sm font-bold text-foreground">Locations</h3>
              <span className="text-xs text-muted-foreground">{places.length} found</span>
            </div>
            <div className="max-h-[380px] space-y-2 overflow-y-auto pr-1">
              {places.map((place) => {
                const id = placeIdentity(place);
                const selected = selectedPlaceId === id;
                return (
                  <article
                    key={id}
                    className={`rounded-xl border p-3 transition ${selected ? "border-primary bg-primary/5" : "border-border bg-background"}`}
                  >
                    <button
                      type="button"
                      onClick={() => setSelectedPlaceId(id)}
                      aria-pressed={selected}
                      className="flex w-full items-start justify-between gap-3 text-left"
                    >
                      <span className="min-w-0">
                        <span className="block truncate text-sm font-semibold text-foreground">{place.place_name}</span>
                        <span className="mt-1 block text-xs text-muted-foreground">
                          {place.type.replaceAll("_", " ")} · {place.source}
                        </span>
                      </span>
                      <span className="shrink-0 rounded-full bg-muted px-2.5 py-1 text-xs font-semibold text-foreground">
                        {formatDistance(place.distance_m)}
                      </span>
                    </button>
                    {onSelectPlace && (
                      <button
                        type="button"
                        onClick={() => selectPlace(place)}
                        className="mt-3 rounded-lg border border-primary/40 px-3 py-1.5 text-xs font-semibold text-primary hover:bg-primary/5"
                      >
                        Use as destination
                      </button>
                    )}
                  </article>
                );
              })}
            </div>
          </div>

          <div className="order-1 min-w-0 lg:order-2">
            <h3 className="mb-2 text-sm font-bold text-foreground">Map view</h3>
            <div className="h-[280px] overflow-hidden rounded-2xl border border-border">
              <MapContainer
                key={mapKey}
                center={[searchedCenter.latitude, searchedCenter.longitude]}
                zoom={13}
                scrollWheelZoom={false}
                className="h-full w-full"
              >
                <TileLayer
                  attribution="&copy; OpenStreetMap contributors"
                  url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
                />
                <FitAssistanceMap points={mapPoints} />
                <CircleMarker
                  center={[searchedCenter.latitude, searchedCenter.longitude]}
                  radius={9}
                  pathOptions={{
                    color: "#1d4ed8",
                    fillColor: "#3b82f6",
                    fillOpacity: 1,
                    weight: 3,
                  }}
                >
                  <Popup>
                    <p className="font-semibold">Searched GPS location</p>
                  </Popup>
                </CircleMarker>
                {places.map((place) => {
                  const id = placeIdentity(place);
                  return (
                    <CircleMarker
                      key={id}
                      center={[place.latitude, place.longitude]}
                      radius={selectedPlaceId === id ? 10 : 7}
                      pathOptions={{
                        color: selectedPlaceId === id ? "#0f766e" : "#2563eb",
                        fillColor: selectedPlaceId === id ? "#14b8a6" : "#60a5fa",
                        fillOpacity: 0.9,
                        weight: 2,
                      }}
                      eventHandlers={{ click: () => setSelectedPlaceId(id) }}
                    >
                      <Popup>
                        <div className="min-w-32">
                          <p className="font-semibold">{place.place_name}</p>
                          <p className="text-xs">{formatDistance(place.distance_m)} away</p>
                          {onSelectPlace && (
                            <button
                              type="button"
                              className="mt-2 text-xs font-semibold underline"
                              onClick={() => selectPlace(place)}
                            >
                              Use as destination
                            </button>
                          )}
                        </div>
                      </Popup>
                    </CircleMarker>
                  );
                })}
              </MapContainer>
            </div>
            <p className="mt-2 text-[11px] leading-4 text-muted-foreground">
              Distances are straight-line estimates from the searched GPS position, not walking distances. Verify the location before relying on it.
            </p>
          </div>
        </div>
      )}

      <p className="mt-4 text-[11px] leading-4 text-muted-foreground">
        OpenStreetMap data can be incomplete or outdated. This finder displays mapped locations only and does not verify opening hours, service availability or emergency response capability.
      </p>
    </section>
  );
}

export default NearbyAssistancePanel;
