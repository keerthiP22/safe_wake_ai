# SafeWalk AI — Pedestrian Route Recommendation

SafeWalk AI is a prototype for comparing walking routes using pedestrian-infrastructure information from OpenStreetMap (OSM). The backend uses OpenRouteService (ORS) for walking-route generation and enriches candidate routes with OSM features before producing an infrastructure-suitability assessment.

> **Important limitation:** this is a pedestrian-infrastructure suitability prototype, not a validated accident-risk predictor and not a guarantee that a route is safe. The Random Forest currently uses pseudo-labels derived from infrastructure heuristics. Its validation accuracy measures agreement with those generated labels; it is not real-world safety accuracy.

## Repository layout

- `backend/` — FastAPI API, ORS/Nominatim integration, Overpass feature extraction, model inference, destination resolution, and unit tests.
- `ml/` — dataset construction and Random Forest training scripts.
- `data/` — processed Bengaluru OSM inputs and training datasets.
- `data_pipeline/` — resumable tiled OSM collection, normalization, quality audit and SQLite spatial-index builders.
- `artifacts/safe-pedestrian-route/` — React + TypeScript frontend artifact.
- `lib/api-spec/` — generated/API contract material.
- `.github/workflows/backend-tests.yml` — backend unit-test workflow.


## K-shortest algorithm reference module

`backend/k_shortest_paths.py` provides Yen's loopless-path algorithm and the Martins–Pascoal–Santos (1999) sorted-forward-star algorithm for unconstrained walks. Both preserve directed MultiDiGraph edge keys and rank by the requested edge weight (the offline route contract uses `length`). MPS may return walks with repeated internal nodes and requires strictly positive weights to avoid zero-cost cycles.

The algorithms are connected to `POST /api/routes?mode=offline`. Use `algorithm=yen`, `algorithm=mps1999`, or `algorithm=both`, with `k=1..6`. Yen returns loopless paths. MPS 1999 ranks unconstrained walks and may repeat nodes; repeated-node candidates remain visible for comparison but are marked non-navigable. The API enforces a 500 m endpoint snap limit and never falls back to ORS in offline mode.

The route-generation code is operational against a valid local directed GraphML MultiDiGraph. **The Bengaluru graph asset is not present in this repository**, so Bengaluru offline routes are currently blocked until `data/offline/bengaluru_walk.graphml` is supplied or `SAFEWALK_GRAPH_PATH` points to a validated graph. The route API and capability endpoint report that state explicitly.

## Objective 1 — reproducible OSM data pipeline

The Objective 1 pipeline collects the Bengaluru study area in resumable tiles, preserves raw OSM GeoJSON and OSM element identifiers, normalizes pedestrian infrastructure, and records query coverage, checksums and data-quality summaries.

Install the backend requirements first. Then run:

```bash
# Collect the four core categories plus buildings and named establishments.
python -m data_pipeline.collect_osm --run-id bengaluru-expanded-v2

# Normalize into a run-specific directory; legacy Objective 2 CSVs are untouched.
python -m data_pipeline.prepare_data --run-id bengaluru-expanded-v2

# Build a read-only-compatible WKB/R-tree index for route-context queries.
python -m data_pipeline.build_spatial_index \
  --data-directory data/processed/bengaluru-expanded-v2/cleaned \
  --collection-manifest data/raw/osm/bengaluru-expanded-v2/collection_metadata.json \
  --quality-report data/processed/bengaluru-expanded-v2/objective1_data_quality_report.json \
  --output data/offline/bengaluru_context_bengaluru-expanded-v2.sqlite
```

The collector saves a checkpoint for every tile/category pair and resumes only when the query definition and file checksum match. Preprocessing writes to `data/processed/<run-id>/cleaned` by default, avoiding the legacy `data/cleaned_bengaluru_*.csv` files used by Objective 2. A successfully completed query returning zero features is recorded as an empty result; a timeout or provider error remains unresolved and does not count as coverage. The data-quality report records geometry types, bounds, duplicate IDs, invalid rows, missing tag counts and output SHA-256 values.

The OSM feature query timestamp is the time the collection was performed. OSMnx's feature query does not expose an exact Overpass database snapshot timestamp, so the pipeline does not claim one. Missing OSM tags remain missing; the pipeline does not infer sidewalk presence, lamp operation or traffic conditions.

Large raw extracts, checkpoints and local SQLite files are intentionally excluded from Git. Keep the collection manifest, cleaned outputs, quality report and database provenance sidecar with the submitted project artifacts.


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
| Route infrastructure assessment | Online and local-offline pipelines use the training-semantics per-road feature contract; scores are withheld when route geometry coverage or local context is incomplete. Scores are pseudo-label-derived, not ground-truth safety probabilities |
| Map dashboard | Available; default OSM tile source requires internet unless a local tile server is configured |
| Browser journey tracking | Opt-in while the page is active; GPS fixes are not persisted in journey snapshots |
| Offline place search | Bundled known-place index plus optional `public/data/offline_places.json`; this is not full offline routing |
| Offline route generation | Code integrated; Bengaluru GraphML asset missing, so real Bengaluru offline routes are blocked |
| Yen / MPS route comparison | Integrated into offline route API and dashboard; requires the missing local GraphML asset |
| Camera coverage / live contextual monitoring | **Unavailable**; no verified authorised camera registry or live source adapter is configured |
| Local video TEST/DEMO | **Unavailable**; no allowlisted clip and compatible detector assets are configured |

The dashboard exposes Yen vs MPS comparison in offline mode. The backend returns HTTP 409 with `offline_graph_unavailable` when the configured local graph is missing; it never substitutes online ORS routes. `GET /api/routing/capabilities` reports the detected readiness of each mode and algorithm. Contextual endpoints still return explicit empty/unavailable evidence; they do not fabricate camera coverage or activity.

A read-only SQLite context provider is implemented in `backend/local_osm_context.py`. It validates the expected index tables, queries the R-tree for candidate records, performs exact Shapely corridor filtering, deduplicates by category/type/OSM ID, preserves Polygon vs LineString metadata, and checks full 400 m route-buffer coverage for roads, crossings, street lamps and lit features. Online routing prefers this index only when all required categories are fully covered; otherwise it uses live Overpass without merging partial local rows. Offline routes never make network calls. The binary SQLite index is not present in this repository. The per-road training-feature contract is integrated: complete local corridor context is converted into the 13 training features per matched road, model probabilities are aggregated by route length, and incomplete or unsupported coverage withholds the score. The real SQLite schema and provenance still need verification against the actual database file before Bengaluru offline scoring can be called operational.

## API endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/health` | Backend health |
| GET | `/api/search?q=...` | Place-name search |
| GET | `/api/nearby?latitude=...&longitude=...&radius_m=1500&limit=100` | Named nearby OSM POIs |
| GET | `/api/reverse?latitude=...&longitude=...` | Reverse geocoding |
| POST | `/api/routes` | Online ORS routes or offline Yen/MPS candidates (local graph required) |
| GET | `/api/routing/capabilities` | Actual online/offline/algorithm/context readiness |

Nearby search currently queries public Overpass instances. It uses a bounded request timeout, a fallback endpoint, a short-lived in-process cache, and returns an explicit provider error when both providers fail. Public OSM services can still rate-limit or be temporarily unavailable; production use needs a properly operated cache/provider strategy.

## Tests

Run the backend unit tests:

```bash
python -m unittest discover -s backend/tests -v
```

The GitHub Actions workflows run on pushes to `main` and on pull requests targeting `main`. The current feature branch is verified through its open pull request.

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

The API now constructs a separate 13-feature input row for each matched road, using the training encoders and per-road infrastructure association rules. Route geometry is sampled every 2 m and matched to full road geometries within 30 m; incomplete route coverage or unsupported road classes withholds scoring. Per-road model probabilities are aggregated by each road's contribution to route length. These outputs remain heuristic pseudo-label-derived infrastructure suitability estimates, not observed safety risk.


## Offline asset configuration

The route graph and context index are separate assets. The GraphML file is required for offline route generation; the SQLite file is enrichment-only. Neither binary asset is currently checked into this repository.

```dotenv
SAFEWALK_GRAPH_PATH=/absolute/path/to/bengaluru_walk.graphml
SAFEWALK_CONTEXT_DB_PATH=/absolute/path/to/bengaluru_context_20261212.sqlite
```

Put the files under `data/offline/` if following the default paths. Keep large binary assets outside Git unless you deliberately set up an approved large-file delivery strategy. Verify the graph CRS, edge attributes and geographic bounds before using it. For the SQLite database, keep the original source manifest, metadata and checksum alongside the asset.

## Runtime reliability

Graph loading and candidate generation, local SQLite lookup, route-to-road feature construction and model inference are run in a bounded two-worker pool. Online OSM enrichment and scoring share a 12-second budget; offline graph generation has a separate 15-second limit. A timeout or full worker pool is reported explicitly. Route requests include an `X-Request-ID` correlation header and structured stage events that omit precise coordinates and credentials.

## Project documentation

- [System architecture](docs/ARCHITECTURE.md)
- [Yen vs MPS 1999 algorithms](docs/ALGORITHMS.md)
- [ML feature contract](docs/ML_FEATURE_CONTRACT.md)
- [Offline GraphML and SQLite data assets](docs/OFFLINE_DATA.md)
- [Reviewer demonstration script](docs/REVIEWER_DEMO.md)
- [Automated test report](docs/TEST_REPORT.md)
- [Completion checklist](docs/COMPLETION_CHECKLIST.md)

## Known work still required

- Supply and validate the actual Bengaluru GraphML graph. The previous audit found the older graph's bounds excluded GITAM and Doddaballapura; endpoint snapping does not fix missing geographic coverage.
- Supply the actual `bengaluru_context_20261212.sqlite` index and verify its real schema, metadata, source manifest, checksum and geographic coverage against the provider. Current SQLite tests use synthetic fixtures with the documented schema.
- Verify the full local per-road pipeline against the actual database and documented Bengaluru routes. Synthetic fixtures test contracts, not real OSM completeness.
- Run a manual online smoke test with configured ORS credentials and live OSM providers.
- Configure authorised camera sources and a licensed video/model demo only if those assets and rights are available. Until then contextual monitoring and TEST/DEMO processing remain unavailable.
- Obtain independently labelled pedestrian observations before making real-world predictive safety claims. The current model learns heuristic pseudo labels.
