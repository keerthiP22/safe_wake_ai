# Automated Test and Validation Report

## Scope

The repository workflow runs:

- Python module compilation.
- OpenAPI YAML parsing.
- FastAPI import and model-load smoke test.
- Backend unit tests covering online OSM/ORS service behaviour, route feature extraction, ML input validation, Yen/MPS graph behaviour, offline graph filtering/snapping/build validation, SQLite schema/coverage/geometry logic and per-road route feature construction/aggregation.
- Frontend TypeScript workspace checking.
- Journey lifecycle/GPS helper tests.
- Search cache, cancellation, timeout and nearby-category normalisation tests.
- Vite production build.

## Latest verified branch-head run

**Commit:** `7b0b97214ab72c3b2cd4f801111ce32cf9f25be1` (December 20, 2026)

| Check | Result |
|---|---|
| Backend GitHub Actions | Success — compileall, OpenAPI YAML validation, FastAPI/model-load smoke test, and **71 Python unit tests passed in 2.133 seconds** |
| Frontend GitHub Actions | Success — workspace TypeScript typecheck, 10 journey GPS/persistence tests, 10 search/request-lifecycle tests, and Vite production build |
| Graph builder | Covered by six unit tests for coordinate parsing, CRS, graph topology, edge weights, pedestrian filtering and required coverage checkpoints |
| Graph provenance | Covered by five unit tests for verified checksum/size sidecar, mismatch rejection, invalid source hash and legacy unverified graphs |

GitHub Actions run IDs: backend `50614265712`; frontend `50614265713`.

## External service limits

CI uses mocked ORS and Overpass provider calls. It does not establish that live provider credentials, public endpoint rate limits or current Bengaluru OSM coverage are operational. A manual live smoke test remains required.

## Data fixture limits

Offline graph tests use a synthetic directed keyed graph. SQLite tests use synthetic databases implementing the documented schema. Graph-builder tests validate graph structure and coverage checkpoints but do not create a city graph from a real extract. Those tests verify code contracts, not the actual geographic coverage, source provenance or index integrity of the missing Bengaluru binary assets.

## Interpretation

A green automated test suite confirms code behaviour on controlled fixtures. It does not make the real GraphML or SQLite assets available, validate live camera sources, or establish ground-truth pedestrian safety performance.

## Bounded-worker and observability coverage

The backend suite also tests:
- Synchronous graph/geometry/model work is submitted to a bounded two-worker executor.
- A timed-out task does not release capacity until the underlying thread exits.
- Requests that exceed worker capacity fail explicitly instead of creating an unbounded task queue.
- Structured route log events are JSON and omit coordinate fields and credential-like values.
- Online/offline route API responses include a correlation ID header and body value.


## Branch-head verification update — December 20, 2026

The `safewalk-completion` branch head `7b0b97214ab72c3b2cd4f801111ce32cf9f25be1` was revalidated. Backend run [50614265712](https://github.com/keerthiP22/safe_wake_ai/actions/runs/50614265712) completed successfully with 71 unit tests passing. Frontend run [50614265713](https://github.com/keerthiP22/safe_wake_ai/actions/runs/50614265713) completed successfully with workspace TypeScript checks, 10 journey tests, 10 search-runtime tests and a Vite production build. The frontend build emitted non-fatal sourcemap/chunk-size warnings.

The earlier backend run [50611472226](https://github.com/keerthiP22/safe_wake_ai/actions/runs/50611472226) failed on an exact-value assertion in `test_route_endpoint_completes_feature_scoring_and_explanation` (`0.5` expected vs `0.5030807394184852` actual). That run targeted an older commit, not the current head. The branch-head runs above are green. CI is fixture-based: it does not validate the missing real Bengaluru GraphML/SQLite assets or live ORS/Overpass credentials.
