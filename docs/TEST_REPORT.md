# Automated Test and Validation Report

## Scope

The repository workflow runs:

- Python module compilation.
- OpenAPI YAML parsing.
- FastAPI import and model-load smoke test.
- Backend unit tests covering online OSM/ORS service behaviour, route feature extraction, ML input validation, Yen/MPS graph behaviour, offline graph filtering/snapping, SQLite schema/coverage/geometry logic and per-road route feature construction/aggregation.
- Frontend TypeScript workspace checking.
- Journey lifecycle/GPS helper tests.
- Search cache, cancellation, timeout and nearby-category normalisation tests.
- Vite production build.

## External service limits

CI uses mocked ORS and Overpass provider calls. It does not establish that live provider credentials, public endpoint rate limits or current Bengaluru OSM coverage are operational. A manual live smoke test remains required.

## Data fixture limits

Offline graph tests use a synthetic directed keyed graph. SQLite tests use synthetic databases implementing the documented schema. Those tests verify code contracts, not the actual geographic coverage, source provenance or index integrity of the missing Bengaluru binary assets.

## Latest run

The current branch-head backend and frontend CI results must be checked in GitHub Actions before using this report as a final pass certificate. Earlier backend run after integration reached 55 tests and had one test-only tolerance failure; that assertion was corrected to account for measured route-length weighting. The rerun after that correction is the authoritative result.

## Interpretation

A green automated test suite confirms code behaviour on controlled fixtures. It does not make the real GraphML or SQLite assets available, validate live camera sources, or establish ground-truth pedestrian safety performance.


## Bounded-worker and observability coverage

The backend suite also tests:
- Synchronous graph/geometry/model work is submitted to a bounded two-worker executor.
- A timed-out task does not release capacity until the underlying thread exits.
- Requests that exceed worker capacity fail explicitly instead of creating an unbounded task queue.
- Structured route log events are JSON and omit coordinate fields and credential-like values.
- Online/offline route API responses include a correlation ID header and body value.
