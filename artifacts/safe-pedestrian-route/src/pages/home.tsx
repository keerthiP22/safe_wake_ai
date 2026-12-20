import { useState } from 'react';

type Coordinates = {
  latitude: number;
  longitude: number;
};

type RouteExplanation = {
  positive_reasons?: string[];
  caution_reasons?: string[];
};

type SafetyPrediction = {
  safety_score?: number;
  safety_class?: string;
  confidence?: number;
  probabilities?: Record<string, number>;
  score_label?: string;
  score_semantics?: string;
  ground_truth_validated?: boolean;
};

type RouteFeatures = {
  safety_prediction?: SafetyPrediction;
  explanation?: RouteExplanation;
  ml_features?: Record<string, number>;
};

type RouteAlternative = {
  route_id: string;
  distance_m?: number | null;
  duration_s?: number | null;
  route_score?: number;
  distance_efficiency?: number;
  rank?: number;
  osm_status: 'ok' | 'unavailable';
  osm_error?: string;
  osm_features?: RouteFeatures | null;
};

type RouteRecommendation = {
  title: string;
  route_id: string;
  safety_score?: number | null;
  score_label?: string;
  score_semantics?: string;
  ground_truth_validated?: boolean;
  route_score?: number;
  distance_m?: number;
  reason?: string;
  explanation?: RouteExplanation;
};

type RouteResponse = {
  status: string;
  profile: string;
  route_count: number;
  destination: {
    requested: Coordinates;
    resolved?: Coordinates | null;
    adjusted: boolean;
    adjustment_reason?: string | null;
  };
  recommended_route_id?: string | null;
  recommendation?: RouteRecommendation | null;
  routes: RouteAlternative[];
};

function formatDistance(distanceM?: number | null) {
  if (distanceM == null || !Number.isFinite(distanceM)) return 'Distance unavailable';
  return distanceM >= 1000
    ? `${(distanceM / 1000).toFixed(2)} km`
    : `${Math.round(distanceM)} m`;
}

function formatDuration(durationS?: number | null) {
  if (durationS == null || !Number.isFinite(durationS)) return 'Time unavailable';
  const minutes = Math.max(1, Math.round(durationS / 60));
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  const remainingMinutes = minutes % 60;
  return remainingMinutes > 0
    ? `${hours} hr ${remainingMinutes} min`
    : `${hours} hr`;
}

function ExplanationList({
  title,
  items,
  tone,
}: {
  title: string;
  items?: string[];
  tone: 'positive' | 'caution';
}) {
  if (!items?.length) return null;

  return (
    <div>
      <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
        {title}
      </p>
      <ul className="mt-2 space-y-1 text-sm">
        {items.map((item) => (
          <li key={item} className="flex gap-2">
            <span
              aria-hidden="true"
              className={tone === 'positive' ? 'text-emerald-600' : 'text-amber-600'}
            >
              {tone === 'positive' ? '✓' : '•'}
            </span>
            <span>{item}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export default function Home() {
  const [startLat, setStartLat] = useState('');
  const [startLon, setStartLon] = useState('');
  const [destinationLat, setDestinationLat] = useState('');
  const [destinationLon, setDestinationLon] = useState('');

  const [response, setResponse] = useState<RouteResponse | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  async function handleFindRoute() {
    setError('');
    setResponse(null);

    const startLatitude = Number(startLat);
    const startLongitude = Number(startLon);
    const destinationLatitude = Number(destinationLat);
    const destinationLongitude = Number(destinationLon);

    if (
      !Number.isFinite(startLatitude) ||
      !Number.isFinite(startLongitude) ||
      !Number.isFinite(destinationLatitude) ||
      !Number.isFinite(destinationLongitude)
    ) {
      setError('Please enter valid latitude and longitude values.');
      return;
    }

    if (
      startLatitude < -90 ||
      startLatitude > 90 ||
      destinationLatitude < -90 ||
      destinationLatitude > 90 ||
      startLongitude < -180 ||
      startLongitude > 180 ||
      destinationLongitude < -180 ||
      destinationLongitude > 180
    ) {
      setError('Latitude must be between -90 and 90; longitude must be between -180 and 180.');
      return;
    }

    if (
      startLatitude === destinationLatitude &&
      startLongitude === destinationLongitude
    ) {
      setError('Start and destination must be different locations.');
      return;
    }

    setLoading(true);

    try {
      const result = await fetch('/api/routes', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          start: {
            latitude: startLatitude,
            longitude: startLongitude,
          },
          destination: {
            latitude: destinationLatitude,
            longitude: destinationLongitude,
          },
        }),
      });

      const data = await result.json().catch(() => null);

      if (!result.ok) {
        const detail = data?.detail;
        const message =
          typeof detail === 'string'
            ? detail
            : detail?.message
              ? String(detail.message)
              : `Route request failed with status ${result.status}.`;
        throw new Error(message);
      }

      if (
        !data ||
        data.status !== 'ok' ||
        !Array.isArray(data.routes) ||
        !data.destination?.requested
      ) {
        throw new Error('The backend returned an unexpected route response.');
      }

      setResponse(data as RouteResponse);
    } catch (requestError) {
      setError(
        requestError instanceof Error
          ? requestError.message
          : 'Unable to connect to the backend.',
      );
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="min-h-[100dvh] bg-background px-5 py-10 text-foreground sm:px-8">
      <div className="mx-auto max-w-5xl">
        <header className="border-b border-border pb-6">
          <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted-foreground">
            Smart India Hackathon
          </p>

          <h1 className="mt-4 text-4xl font-bold sm:text-5xl">
            Safe Pedestrian Route
          </h1>

          <p className="mt-4 max-w-2xl text-muted-foreground">
            Compare walking alternatives using OpenRouteService and mapped
            pedestrian infrastructure from OpenStreetMap.
          </p>
        </header>

        <section className="mt-10 rounded-2xl border border-border bg-card p-6 shadow-sm">
          <h2 className="text-xl font-bold">Plan a walking route</h2>

          <p className="mt-2 text-sm text-muted-foreground">
            Enter the coordinates for your starting point and destination.
          </p>

          <div className="mt-6 grid gap-6 md:grid-cols-2">
            <div>
              <h3 className="font-semibold">Start location</h3>
              <div className="mt-3 grid gap-3">
                <label className="grid gap-1 text-sm">
                  <span className="text-muted-foreground">Latitude</span>
                  <input
                    type="number"
                    step="any"
                    placeholder="12.9716"
                    value={startLat}
                    onChange={(event) => setStartLat(event.target.value)}
                    className="rounded-lg border border-border bg-background px-4 py-3 outline-none focus:ring-2 focus:ring-ring"
                  />
                </label>
                <label className="grid gap-1 text-sm">
                  <span className="text-muted-foreground">Longitude</span>
                  <input
                    type="number"
                    step="any"
                    placeholder="77.5946"
                    value={startLon}
                    onChange={(event) => setStartLon(event.target.value)}
                    className="rounded-lg border border-border bg-background px-4 py-3 outline-none focus:ring-2 focus:ring-ring"
                  />
                </label>
              </div>
            </div>

            <div>
              <h3 className="font-semibold">Destination</h3>
              <div className="mt-3 grid gap-3">
                <label className="grid gap-1 text-sm">
                  <span className="text-muted-foreground">Latitude</span>
                  <input
                    type="number"
                    step="any"
                    placeholder="12.9352"
                    value={destinationLat}
                    onChange={(event) => setDestinationLat(event.target.value)}
                    className="rounded-lg border border-border bg-background px-4 py-3 outline-none focus:ring-2 focus:ring-ring"
                  />
                </label>
                <label className="grid gap-1 text-sm">
                  <span className="text-muted-foreground">Longitude</span>
                  <input
                    type="number"
                    step="any"
                    placeholder="77.6245"
                    value={destinationLon}
                    onChange={(event) => setDestinationLon(event.target.value)}
                    className="rounded-lg border border-border bg-background px-4 py-3 outline-none focus:ring-2 focus:ring-ring"
                  />
                </label>
              </div>
            </div>
          </div>

          <button
            type="button"
            onClick={handleFindRoute}
            disabled={loading}
            className="mt-6 rounded-lg bg-primary px-5 py-3 font-semibold text-primary-foreground disabled:cursor-not-allowed disabled:opacity-60"
          >
            {loading ? 'Generating routes...' : 'Find walking routes'}
          </button>

          {error && (
            <div
              role="alert"
              className="mt-6 rounded-lg border border-destructive/30 bg-destructive/10 p-4 text-sm text-destructive"
            >
              {error}
            </div>
          )}
        </section>

        {response && (
          <section className="mt-8 space-y-5" aria-live="polite">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <p className="text-xs font-bold uppercase tracking-wider text-muted-foreground">
                  Route results
                </p>
                <h2 className="mt-1 text-2xl font-bold">
                  {response.route_count} walking alternative{response.route_count === 1 ? '' : 's'}
                </h2>
              </div>
              <span className="rounded-full border border-border px-3 py-1 text-xs font-medium">
                {response.profile}
              </span>
            </div>

            {response.destination.adjusted && (
              <div className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-4 text-sm">
                <p className="font-semibold">Destination adjusted to a nearby walkable access point</p>
                <p className="mt-1 text-muted-foreground">
                  {response.destination.adjustment_reason || 'The selected point was not directly routable.'}
                </p>
              </div>
            )}

            {response.recommendation && (
              <div className="rounded-2xl border border-primary/30 bg-card p-5">
                <p className="text-xs font-bold uppercase tracking-wider text-muted-foreground">
                  Recommended by the current ranking
                </p>
                <h3 className="mt-2 text-xl font-bold">
                  {response.recommendation.title}
                </h3>
                <p className="mt-2 text-sm text-muted-foreground">
                  {response.recommendation.reason}
                </p>
                <div className="mt-4 flex flex-wrap gap-6">
                  <div>
                    <p className="text-xs text-muted-foreground">Route score</p>
                    <p className="text-2xl font-bold tabular-nums">
                      {response.recommendation.route_score?.toFixed(1) ?? '—'}
                    </p>
                  </div>
                  <div>
                    <p className="text-xs text-muted-foreground">
                      {response.recommendation.score_label || 'Infrastructure suitability index'}
                    </p>
                    <p className="text-2xl font-bold tabular-nums">
                      {response.recommendation.safety_score?.toFixed(1) ?? '—'}
                    </p>
                  </div>
                  <div>
                    <p className="text-xs text-muted-foreground">Distance</p>
                    <p className="text-2xl font-bold tabular-nums">
                      {formatDistance(response.recommendation.distance_m)}
                    </p>
                  </div>
                </div>
                <p className="mt-4 border-t border-border pt-3 text-xs text-muted-foreground">
                  The model uses infrastructure-derived pseudo-labels. This index
                  is not ground-truth safety or a prediction of accident risk.
                </p>
              </div>
            )}

            <div className="grid gap-4">
              {response.routes.map((route) => {
                const prediction = route.osm_features?.safety_prediction;
                const explanation = route.osm_features?.explanation;
                const isRecommended = route.route_id === response.recommended_route_id;

                return (
                  <article
                    key={route.route_id}
                    className="rounded-2xl border border-border bg-card p-5"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="text-lg font-bold">
                            {route.rank ? `Route ${route.rank}` : route.route_id}
                          </h3>
                          {isRecommended && (
                            <span className="rounded-full bg-primary/10 px-2.5 py-1 text-xs font-semibold text-primary">
                              Recommended
                            </span>
                          )}
                        </div>
                        <p className="mt-1 text-xs text-muted-foreground">
                          {route.route_id}
                        </p>
                      </div>
                      <span
                        className={
                          route.osm_status === 'ok'
                            ? 'rounded-full border border-emerald-600/30 px-2.5 py-1 text-xs text-emerald-700'
                            : 'rounded-full border border-amber-600/30 px-2.5 py-1 text-xs text-amber-700'
                        }
                      >
                        {route.osm_status === 'ok' ? 'OSM evidence available' : 'OSM evidence unavailable'}
                      </span>
                    </div>

                    <div className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-4">
                      <div>
                        <p className="text-xs text-muted-foreground">Distance</p>
                        <p className="mt-1 font-semibold">{formatDistance(route.distance_m)}</p>
                      </div>
                      <div>
                        <p className="text-xs text-muted-foreground">Estimated time</p>
                        <p className="mt-1 font-semibold">{formatDuration(route.duration_s)}</p>
                      </div>
                      <div>
                        <p className="text-xs text-muted-foreground">Route score</p>
                        <p className="mt-1 font-semibold tabular-nums">
                          {route.route_score?.toFixed(1) ?? '—'}
                        </p>
                      </div>
                      <div>
                        <p className="text-xs text-muted-foreground">
                          {prediction?.score_label || 'Infrastructure index'}
                        </p>
                        <p className="mt-1 font-semibold tabular-nums">
                          {prediction?.safety_score?.toFixed(1) ?? '—'}
                        </p>
                      </div>
                    </div>

                    {route.osm_status === 'unavailable' && (
                      <p className="mt-4 rounded-lg bg-amber-500/5 p-3 text-sm text-muted-foreground">
                        {route.osm_error || 'OpenStreetMap feature information could not be retrieved for this route.'}
                      </p>
                    )}

                    {route.osm_status === 'ok' && (
                      <div className="mt-5 grid gap-4 border-t border-border pt-4 sm:grid-cols-2">
                        <ExplanationList
                          title="Mapped positive indicators"
                          items={explanation?.positive_reasons}
                          tone="positive"
                        />
                        <ExplanationList
                          title="Cautions and missing information"
                          items={explanation?.caution_reasons}
                          tone="caution"
                        />
                      </div>
                    )}
                  </article>
                );
              })}
            </div>
          </section>
        )}
      </div>
    </main>
  );
}
