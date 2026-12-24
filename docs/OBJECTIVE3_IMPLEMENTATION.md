# Objective 3 — Route Comparison Implementation

## Scope

Objective 3 compares walking-route alternatives using infrastructure suitability, distance, mapped lighting and mapped establishment distribution. It supports Normal and Night preference modes. Route scoring is a relative preference mechanism; it is not a prediction of personal safety, crime, accidents or pedestrian activity.

## Primary reviewer demonstration: Yen vs MPS 1999

This is the central Objective 3 comparison, not a secondary metric. Both algorithms run on the same loaded directed pedestrian MultiDiGraph, with the same snapped start and destination nodes, the same K and the same positive `length` edge-cost (metres). Each algorithm is executed three times; the API reports median, minimum and maximum algorithm runtime.

The results are displayed side by side, with Yen candidates in blue and MPS 1999 candidates in orange on the same map. Repeated-node MPS walks remain visible as dashed raw candidates but are not enabled for navigation. The summary compares execution time, candidates returned, shortest navigable candidate length, repeated-node candidates, and graph/input metadata.

Do not claim a universal winner: Yen produces loopless alternatives, while MPS 1999 ranks unconstrained walks. The result demonstrates their behavior and trade-offs for the same concrete route request.

## Implemented

### Online route comparison

- Online ORS alternatives are enriched with route-corridor OpenStreetMap features.
- The API returns a shared ranking summary and per-route score breakdown.
- Normal and Night preferences are selected through the frontend and passed as `context_mode` to `POST /api/routes`.
- Missing evidence is not converted to zero. A route that lacks the evidence required by the selected mode remains visible but is not assigned a composite score.

### Preference formulas

Normal mode:

`route_score = 0.80 × infrastructure_suitability + 0.20 × relative_distance`

Night mode:

`route_score = 0.65 × infrastructure_suitability + 0.20 × mapped_lighting + 0.15 × relative_distance`

All components are normalized to a 0–100 range. Relative distance is min-max normalized across the candidates that can be scored for the selected mode. When every scoreable alternative has the same distance, each receives a distance component of 100.

The Random Forest already receives a lighting feature. Night mode deliberately adds a direct lighting component to put greater emphasis on mapped lighting evidence; the two inputs overlap. This should be presented as a weighting preference, not as two independent measurements.

### Route-corridor lighting and places

The online Overpass query now includes named or classifiable features in these OSM tag families: `amenity`, `healthcare`, `shop`, `tourism` and `leisure`, in addition to roads, crossings and lighting features.

The response reports:
- Unique named OSM place count by tag family and subtype.
- Corridor buffer distance (40 m by default).
- Named mapped places per kilometre, to make route alternatives of different lengths more comparable.
- Mapped street-lamp count, explicitly lit-feature count and the route lighting feature score.

A unique OSM element is counted once, using a deterministic primary-tag order. Counts do not indicate opening hours, occupancy, foot traffic, service quality or safety. A zero count means no matching named element was returned by OSM in the queried corridor; it does not prove that no establishment exists.

### Offline capability handling

- The frontend asks `GET /api/routing/capabilities` whether the local GraphML route graph is available.
- Yen/MPS mode is enabled only when that capability is true; the UI no longer contains a stale hard-coded disabled flag.
- The existing Yen and MPS 1999 comparison output is preserved.
- When complete local road context is present, offline routes use the same Normal/Night ranking helper.
- Offline establishment counts are explicitly marked unavailable because the current SQLite coverage contract does not declare a verified establishment category.

## Remaining blockers and validation

1. The repository branch does not contain `data/offline/bengaluru_walk.graphml`. Without a validated Bengaluru pedestrian graph, a real Bengaluru offline Yen-vs-MPS route comparison cannot be demonstrated. The SQLite context index is not a routing graph.
2. The current offline local-context coverage contract does not include establishments. Offline establishment distribution remains unavailable until the data pipeline supplies and validates that category.
3. Real route spot-checks are still needed in Bengaluru to compare OSM tags, corridor counts, map geometry, and Normal/Night rank changes against observed conditions.
4. The Random Forest is trained on heuristic pseudo-labels and has no ground-truth safety validation. Do not describe its score as a safety probability or model accuracy as real-world safety accuracy.
5. The changes are isolated to `chatgpt/objective3-route-completion`; they have not been merged to `main` or deployed.

## Tests added or extended

- `backend/tests/test_route_comparison.py`: Normal formula, Night weighting, missing-lighting withholding, unscored candidate preservation, equal-distance behavior and mode validation.
- `backend/tests/test_osm_service.py`: unique named-place counting, category precedence, Overpass selectors, corridor metadata, and online route endpoint coverage for Normal and Night modes.

Do not mark Objective 3 fully validated until the backend and frontend checks run successfully in the project's actual build environment and the Bengaluru GraphML/offline data limitations above are resolved.
