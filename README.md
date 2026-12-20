# SafeWalk AI — Pedestrian Route Recommendation

SafeWalk AI is a prototype for comparing walking routes using pedestrian-infrastructure information from OpenStreetMap (OSM). The backend uses OpenRouteService (ORS) for walking-route generation and enriches candidate routes with OSM features before producing an infrastructure-suitability assessment.

> **Important limitation:** this is a pedestrian-infrastructure suitability prototype, not a validated accident-risk predictor and not a guarantee that a route is safe. The Random Forest currently uses pseudo-labels derived from infrastructure heuristics. Its validation accuracy measures agreement with those generated labels; it is not real-world safety accuracy.

## Repository layout

- `backend/` — FastAPI API, ORS/Nominatim integration, Overpass feature extraction, model inference, destination resolution, and unit tests.
- `ml/` — dataset construction and Random Forest training scripts.
- `data/` — processed Bengaluru OSM inputs and training datasets.
- `artifacts/safe-pedestrian-route/` — React + TypeScript frontend artifact.
- `lib/api-spec/` — generated/API contract material.
- `.github/workflows/backend-tests.yml` — backend unit-test workflow.


## K-shortest algorithm reference module

`backend/k_shortest_paths.py` provides Yen's loopless-path algorithm and the Martins–Pascoal–Santos (1999) sorted-forward-star algorithm for unconstrained walks. Both preserve directed MultiDiGraph edge keys and rank by the requested edge weight (the offline route contract uses `length`). MPS may return walks with repeated internal nodes and requires strictly positive weights to avoid zero-cost cycles.

The algorithm helpers are independently unit-tested but are **not yet connected to `POST /api/routes`**. Offline routing remains unavailable until the Bengaluru GraphML graph, pedestrian-access filter, and offline OSM/geometry adapters are restored and validated. Their presence must not be described as an operational offline-routing feature.

## Backend setup

Use Python 3.13 or later.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements.txt
```

Copy the environment template and add your key:

```bash
cp backend/.env.example backend/.env
```

Then edit `backend/.env`:

```dotenv
ORS_API_KEY=replace_with_your_openrouteservice_key
```

Do not commit real API keys. Keep local secrets in `backend/.env`; only publish a placeholder in `backend/.env.example`.

Start the API from the repository root:

```bash
uvicorn backend.main:app --reload --port 8000
```

Health check: `GET http://127.0.0.1:8000/api/health`

## Frontend setup

The React workspace is managed by pnpm:

```bash
pnpm install
pnpm --filter @workspace/safe-pedestrian-route run dev
```

The checked-in `artifacts/safe-pedestrian-route/src/pages/home.tsx` is the dashboard synced from the December 20 local working copy. It uses Leaflet for map display, OpenStreetMap search, route alternatives, infrastructure explanations, and opt-in browser GPS journey progress. Browser GPS is foreground/page-session tracking; it is not guaranteed to continue when the browser is closed or the device is locked.

## Actual capability status

| Capability | Current repository status |
|---|---|
| Online walking routes | Available through ORS; requires `ORS_API_KEY` |
| Exact place search | Available through OSM Nominatim |
| Nearby category search | Available through bounded Overpass query, fallback and cache |
| Route infrastructure assessment | Available where Overpass data can be retrieved; the model score is a pseudo-label-derived infrastructure suitability index |
| Map dashboard | Available; default OSM tile source requires internet unless a local tile server is configured |
| Browser journey tracking | Opt-in while the page is active; GPS fixes are not persisted in journey snapshots |
| Offline place search | Bundled known-place index plus optional `public/data/offline_places.json`; this is not full offline routing |
| Offline route generation | **Not configured in this repository branch**; missing local graph asset and offline service modules |
| Yen / MPS route comparison | **Not available in the current backend branch**; offline graph and algorithm implementation must be restored and tested |
| Camera coverage / live contextual monitoring | **Unavailable**; no verified authorised camera registry or live source adapter is configured |
| Local video TEST/DEMO | **Unavailable**; no allowlisted clip and compatible detector assets are configured |

The dashboard displays offline routing as not configured and disables that route option. The backend also returns HTTP 409 with `offline_routing_not_configured` instead of silently substituting online ORS routes. Likewise, contextual endpoints return explicit empty/unavailable evidence; they do not fabricate camera coverage or activity.

## API endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/health` | Backend health |
| GET | `/api/search?q=...` | Place-name search |
| GET | `/api/nearby?latitude=...&longitude=...&radius_m=1500&limit=100` | Named nearby OSM POIs |
| GET | `/api/reverse?latitude=...&longitude=...` | Reverse geocoding |
| POST | `/api/routes` | Walking-route alternatives and infrastructure assessment |

Nearby search currently queries public Overpass instances. It uses a bounded request timeout, a fallback endpoint, a short-lived in-process cache, and returns an explicit provider error when both providers fail. Public OSM services can still rate-limit or be temporarily unavailable; production use needs a properly operated cache/provider strategy.

## Tests

Run the backend unit tests:

```bash
python -m unittest discover -s backend/tests -v
```

The GitHub Actions workflow runs these tests on pushes to `main` and `safewalk-completion`, and on pull requests targeting `main`.

## ML dataset and model

Build the current pseudo-labelled dataset:

```bash
python ml/build_dataset.py
```

Train the Random Forest:

```bash
python ml/train_model.py
```

The target labels are generated from infrastructure heuristics. Do not describe them as accident, crime, or observed safety outcomes. Real-world validation requires independently labelled pedestrian safety observations and an evaluation design that avoids spatial leakage between nearby roads.

## Feature scoring notes

The training script and route-time inference now share scalar encoders for road type, surface, foot access, explicit lighting and width. Route-time inputs are aggregated from OSM distributions, so the aggregated values are still approximations of per-road training rows. Missing or incomplete OSM coverage must remain visible and the model output must not be interpreted as observed safety risk.

## Known work still required

- Reconcile the checked-in frontend with the newer local prototype so the deployed app and repository contain the same implementation.
- Align route-time feature aggregation with the exact training feature semantics; route-level aggregates are not automatically equivalent to per-road training rows.
- Integrate and test the offline spatial database/graph with route enrichment and expose geographic coverage limitations.
- Verify Yen and MPS are both reachable from the frontend and compare them with identical route inputs and data snapshots.
- Treat unavailable/missing OSM attributes as unknown, not as observed absence or neutral evidence without a data-quality flag.
- Add integration tests using mocked ORS/Overpass responses and run a manual live smoke test with configured credentials.
- Only implement camera-assisted monitoring where an authorised camera data source is actually available. Browser GPS monitoring should be opt-in and should not be represented as continuous background tracking.
