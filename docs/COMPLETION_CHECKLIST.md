# Capstone Completion Checklist

| Workstream | State | Evidence / blocker |
|---|---|---|
| Online ORS routes | Implemented | Existing route endpoint and mocked provider tests; live smoke test still required |
| Exact place search | Implemented | Search endpoint and dashboard |
| Nearby category search | Implemented | Bounded Overpass/fallback/cache |
| Dashboard map | Implemented | React + Leaflet production build |
| Search lifecycle and natural nearby queries | Implemented | Query normalisation, cache, timeout and request lifecycle tests |
| Browser journey GPS | Implemented with limits | Foreground/page-session only; no background guarantee |
| Yen graph algorithm | Implemented | Directed keyed graph tests |
| MPS 1999 walk ranking | Implemented | Directed keyed graph tests; distinct unconstrained walk semantics |
| Offline route API integration | Implemented, asset-blocked | Requires actual validated Bengaluru GraphML |
| Offline GraphML builder and integrity check | Implemented, source-extract blocked | Local OSM XML builder requires a provenance-tracked extract and explicit coverage points; sidecar checksum and size are verified at load time |
| Offline 500 m endpoint snapping | Implemented | Synthetic graph tests |
| Pedestrian-access filtering | Implemented | Directed MultiDiGraph tests |
| SQLite spatial provider | Implemented, asset-blocked | Read-only/R-tree/exact geometry/coverage synthetic tests; actual DB absent |
| Online local-context preference | Implemented | Uses local DB only with complete corridor coverage; otherwise Overpass |
| Offline local-context enrichment | Implemented, asset-blocked | Local-only; missing/incomplete context withholds scores |
| 13-feature per-road ML contract | Implemented | Versioned feature validation and per-road feature tests |
| Route-length weighted prediction | Implemented | Unit tests and online/offline API integrations |
| Ground-truth safety validation | Blocked / outside current data | Existing targets are pseudo labels; independent observations required |
| Live authorised camera coverage | Blocked | No registry/feed supplied |
| Licensed local video demo | Blocked | No allowlisted clip/model assets supplied |
| Real Bengaluru offline route demo | Blocked | GraphML and SQLite binary assets absent; no raw OSM XML/PBF extract is present |
| Live ORS / Overpass manual smoke test | Not yet performed | Requires runtime credentials and network test |
| Latest GitHub Actions | Verified at `7b0b972` | Backend: 71 tests; frontend: TypeScript typecheck, 10 journey tests, 10 search tests and Vite build all passed (December 20, 2026) |

The project must not be marked fully complete while required real data assets, authorised camera sources or final live smoke tests remain unavailable.

| Bounded route work execution | Implemented | Two-worker bounded executor, explicit capacity rejection, online enrichment deadline and offline work timeout |
| Request-level observability | Implemented | X-Request-ID correlation, per-stage JSON logs; exact coordinates and secrets stripped |


## Latest branch-head verification — December 20, 2026

Current branch head: `7b0b97214ab72c3b2cd4f801111ce32cf9f25be1`.

- [Backend run 50614265712](https://github.com/keerthiP22/safe_wake_ai/actions/runs/50614265712): success; 71 unit tests passed.
- [Frontend run 50614265713](https://github.com/keerthiP22/safe_wake_ai/actions/runs/50614265713): success; typecheck, journey tests (10), search tests (10), and production build passed.
- Historical failures belong to earlier commits and are not current-head failures.
- Real Bengaluru offline routing and local-context enrichment remain blocked until the actual GraphML and SQLite assets or a provenance-tracked OSM source extract are supplied and validated.
