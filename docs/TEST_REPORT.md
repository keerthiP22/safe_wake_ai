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

**Commit:** `dff1f97bae1926484fe38e8649cc2bd8619f6e5b` (December 20, 2026)

| Check | Result |
|---|---|
| Backend GitHub Actions | Success — 60 Python unit tests passed in 2.215 seconds |
| Python compilation | Success |
| OpenAPI YAML validation | Success |
| FastAPI import and model loading | Success |
| Frontend TypeScript workspace typecheck | Success |
| Journey helper tests | 10 passed |
| Search runtime tests | 10 passed |
| Vite production build | Success — 1,813 modules transformed |

GitHub Actions run IDs: backend `50613195840`; frontend `50613195837`.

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
