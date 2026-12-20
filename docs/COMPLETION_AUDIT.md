# SafeWalk AI — Technical Completion Audit

**Audit branch:** `safewalk-completion`  
**Audited commit:** `0e0661ee9ecf4cfb6aa5eb846f06e34161bb9438`  
**Status:** Code integration substantially complete; real Bengaluru data validation remains blocked by missing binary/source assets.

## 1. Executive finding

The repository now contains an integrated online route workflow, an offline GraphML route engine, Yen/MPS comparison, a read-only SQLite route-context provider, a training-compatible per-road ML pipeline, a React/Leaflet dashboard, journey GPS lifecycle handling, capability reporting and automated tests.

The important distinction is between **implemented code** and **operational Bengaluru coverage**. Offline route code and local SQLite enrichment are implemented, but the actual Bengaluru GraphML and SQLite files are not in this repository or the accessible project uploads. No replacement graph has been fabricated from the existing cleaned road CSV because that CSV contains Polygon geometries and does not preserve connected OSM node topology.

Accordingly, this is not yet a fully operational offline Bengaluru deployment. The API reports unavailable/incomplete states instead of silently routing online or inventing infrastructure evidence.

## 2. Implemented capabilities

| Area | Repository implementation | Current state |
|---|---|---|
| Online walking routes | FastAPI `POST /api/routes?mode=online`, ORS integration | Implemented; live credentials/provider smoke test not performed here |
| Exact and nearby search | Place search, nearby OSM POIs, natural category-query normalisation, cache and deadlines | Implemented; public Overpass availability remains external |
| Reverse geocoding | `/api/reverse` | Implemented |
| Offline route API | Directed keyed GraphML loader, graph validation, access filtering, snapping and edge geometry | Implemented; real Bengaluru graph absent |
| Yen | K-shortest loopless path generation retaining directed keyed edges | Implemented and tested |
| MPS 1999 | Sorted-forward-star unconstrained-walk ranking, positive weight validation | Implemented and tested; repeated-node candidates are not navigation eligible |
| Algorithm comparison | `algorithm=both`, per-algorithm runtime/candidate counts, distance, rank, overlap/diversity and repeated-node metrics | Implemented; requires graph asset to execute on Bengaluru data |
| Local SQLite context | Read-only DB, schema/R-tree checks, route-corridor candidate lookup, exact geometry filtering, deduplication and coverage status | Implemented; actual DB absent |
| Online enrichment selection | Complete local corridor coverage required before preferring SQLite; otherwise Overpass | Implemented |
| Offline enrichment | Local SQLite only; no network fallback; incomplete evidence withholds scoring | Implemented; actual DB absent |
| Per-road ML | Versioned 13-feature training/inference contract, route-to-road matching, unsupported-type and incomplete-coverage checks | Implemented and tested on fixtures |
| Route-level ML aggregation | Per-road probabilities weighted by matched route length | Implemented and tested |
| Frontend | React, TypeScript, Vite, Tailwind and Leaflet dashboard | Production build and typecheck pass |
| Journey tracking | Browser GPS accuracy/staleness and lifecycle helpers | Implemented with foreground/page-session limitations |
| Contextual camera API | Explicit unavailable state absent authorised registry/feed | Correctly unavailable |
| Local video TEST/DEMO | Explicit unavailable state absent licensed clip and compatible model assets | Correctly unavailable |
| Graph rebuild tooling | Local OSM XML-to-GraphML builder with required coverage points and provenance sidecar | Implemented; requires a real local source extract |

## 3. Main integrations and API surface

The route endpoint supports online ORS or offline local routing:

- `POST /api/routes?mode=online`
- `POST /api/routes?mode=offline&algorithm=yen|mps1999|both&k=1..6`

Offline mode loads `SAFEWALK_GRAPH_PATH` (default `data/offline/bengaluru_walk.graphml`), applies pedestrian-access filtering, snaps both requested endpoints within 500 m and generates routes from the same directed keyed graph for the selected algorithms. It does not invoke ORS or Overpass.

The capability endpoint `GET /api/routing/capabilities` reports whether the local graph can be loaded, algorithm semantics, configured SQLite path/asset presence and contextual-monitoring availability. Asset presence alone is not a claim of complete geographic corridor coverage.

The context provider reads `SAFEWALK_CONTEXT_DB_PATH` (default `data/offline/bengaluru_context_20261212.sqlite`). It checks route-corridor coverage for roads, crossings, street lamps and lit features. The route scorer uses the `training_per_road_v1` feature contract and withholds the score for unsupported road classes or incomplete route matching.

## 4. Data and asset audit

### Missing required files

The current repository tree has no `data/offline/` directory and does not contain:

1. `bengaluru_walk.graphml` — required for local route generation.
2. `bengaluru_context_20261212.sqlite` — required for offline mapped-infrastructure enrichment.

No raw Bengaluru `.osm` or `.pbf` source extract was found in the accessible project files either.

The existing cleaned road CSV contains polygon geometry examples and no connected OSM node/edge topology. Converting those polygons to centroids or linking polygon vertices would invent street connectivity and is not an acceptable graph-reconstruction method.

### Rebuild path

`backend/build_offline_graph.py` now reads a locally supplied OSM `.osm`/`.xml` extract, requires a truthful source URL and collection date, and requires one or more explicit geographic coverage checkpoints. It validates directed graph structure, WGS84 coordinates, positive finite edge lengths, pedestrian filtering and the existing 500 m snap limit. It writes GraphML and a provenance sidecar containing input/output checksums, collection metadata, graph bounds and required-point snaps.

At graph-load time, a present provenance sidecar is checked against GraphML SHA-256 and file size. Invalid pairs are rejected. Legacy GraphML without a sidecar is explicitly labelled unverified.

The builder is not a graph-data source: it cannot run until the real OSM extract is supplied. Any graph used in the reviewer demo must prove actual coverage of the selected start/destination areas; prior audit notes identified an older graph whose bounds excluded GITAM University and Doddaballapura.

### Other missing evidence

- No authorised camera registry or live CCTV source adapter is configured.
- No allowlisted local demo clip and compatible detector/model assets are configured.
- No independent ground-truth pedestrian safety observations are available. The current model targets are heuristic pseudo labels.

## 5. Validation performed

Latest verified branch-head commit: `7b0b97214ab72c3b2cd4f801111ce32cf9f25be1`.

- Backend GitHub Actions run `50614265712`: passed — compile, OpenAPI YAML validation, FastAPI/model-load smoke test and 71 unit tests.
- Frontend GitHub Actions run `50614265713`: passed — workspace TypeScript typecheck, 10 journey helper tests, 10 search-runtime tests and Vite production build.
- The graph builder and provenance helper tests use synthetic graphs/files. They validate code contracts, not the missing real graph's geographic coverage.
- SQLite provider tests use synthetic databases following the documented schema. They do not prove that the actual missing database matches the schema or includes complete Bengaluru coverage.
- ORS and Overpass tests use controlled fixtures/mocks. A live provider smoke test was not performed.

See `TEST_REPORT.md`, `COMPLETION_CHECKLIST.md`, `OFFLINE_DATA.md`, `ALGORITHMS.md` and `ML_FEATURE_CONTRACT.md` for detail.

## 6. Remaining work in dependency order

1. Supply the actual `bengaluru_walk.graphml` with its source/provenance sidecar, or supply a real local OSM XML extract and invoke the builder with the actual source URL/date plus the exact coverage checkpoints required for the reviewer demo.
2. Validate graph bounds, edge topology, foot-access tags, one-way semantics and endpoint snapping for real Bengaluru start/destination pairs.
3. Supply `bengaluru_context_20261212.sqlite`; verify its schema, R-tree integrity, metadata, source manifest, checksum and coverage. Then test complete corridor enrichment against routes generated from the supplied graph.
4. Run at least three documented Bengaluru route scenarios end to end and inspect geometry, candidate validity, algorithm output, data coverage and per-road ML aggregation.
5. Perform live ORS/Overpass smoke tests with configured credentials.
6. Only if the capstone demonstration requires video monitoring, supply authorised camera metadata/live feeds or a licensed TEST/DEMO video and model weights. Keep that feature unavailable until then.
7. Obtain independently labelled pedestrian observations before making empirical safety-prediction claims.

## 7. Completion decision

The source code and automated fixture-based validation are materially integrated. **The overall project must remain “partially complete / data-blocked”** until the real Bengaluru GraphML and SQLite assets are supplied and validated, followed by real route-level and live-provider smoke tests. Contextual live camera/video and ground-truth safety validation remain separately blocked.


## 8. Branch-head re-verification and CI history — December 20, 2026

The branch was rechecked after the dashboard sync. The current `safewalk-completion` head is `7b0b97214ab72c3b2cd4f801111ce32cf9f25be1`; both pull-request workflows ran against that exact SHA and completed successfully:

- [Backend tests — run 50614265712](https://github.com/keerthiP22/safe_wake_ai/actions/runs/50614265712): 71 Python unit tests passed (`Ran 71 tests`; `OK`), in addition to compilation, OpenAPI validation and FastAPI/model-load smoke testing.
- [Frontend checks — run 50614265713](https://github.com/keerthiP22/safe_wake_ai/actions/runs/50614265713): workspace TypeScript checks passed, journey tests passed (10/10), search-runtime tests passed (10/10), and the Vite production build completed. The build emitted non-fatal sourcemap/chunk-size warnings.

The branch's earlier history contains 27 failed workflow runs across older commits. The most recent earlier backend failure inspected was run `50611472226` on commit `be96299312cdf854906169173fc783b13fc9b716`; `test_route_endpoint_completes_feature_scoring_and_explanation` asserted `0.5` while the route scorer returned `0.5030807394184852`. Subsequent branch commits passed, including the current head. These historical failures are not failures of the current branch head; rerunning those old commits would only re-execute obsolete snapshots.

A fresh repository-tree and Library inventory found the cleaned CSV datasets but no `bengaluru_walk.graphml`, `bengaluru_context_20261212.sqlite`, raw Bengaluru OSM XML/PBF extract, or `build_local_osm_spatial_index.py` among the files accessible in this session. The implementation therefore remains data-blocked for real Bengaluru offline route demonstrations and SQLite enrichment. Do not fabricate a graph from the cleaned road polygons or mark those capabilities operational until the source assets are supplied and validated.
