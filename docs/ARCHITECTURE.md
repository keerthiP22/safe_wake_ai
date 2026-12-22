# SafeWalk AI — System Architecture

## System boundary

SafeWalk AI is a pedestrian route comparison and mapped-infrastructure suitability prototype. It does not provide crime prediction, accident probability or verified real-world safety guarantees.

```mermaid
flowchart TD
    UI[React + TypeScript + Leaflet dashboard]
    API[FastAPI application]
    SEARCH[Place search and nearby POI]
    ORS[OpenRouteService online walking routes]
    GRAPH[Local GraphML pedestrian graph]
    ALG[Yen / MPS 1999 candidate generation]
    SQLITE[Read-only SQLite OSM context index]
    OVERPASS[OpenStreetMap Overpass]
    FEATURES[Per-road feature builder]
    MODEL[Random Forest model]
    AGG[Route-length weighted aggregation]
    CONTEXT[Contextual camera API]
    UI --> API
    API --> SEARCH
    API --> ORS
    API --> GRAPH
    GRAPH --> ALG
    API --> SQLITE
    API --> OVERPASS
    SQLITE --> FEATURES
    OVERPASS --> FEATURES
    FEATURES --> MODEL
    MODEL --> AGG
    AGG --> API
    API --> UI
    API --> CONTEXT
```

The GraphML graph and SQLite database are separate inputs. GraphML generates local routes; SQLite enriches route geometry with mapped infrastructure. The SQLite database is not a routing graph.

## Online flow

1. The frontend submits origin and destination coordinates to `POST /api/routes?mode=online`.
2. ORS returns walking-route alternatives.
3. For each route, the API checks whether the local SQLite index fully covers the 400 m route corridor across roads, crossings, street lamps and lit features.
4. When local coverage is complete, local records are used. Otherwise the API uses Overpass. Partial local records are not merged with live results.
5. The API constructs per-road feature vectors from full road geometries and mapped infrastructure.
6. The Random Forest predicts each road's infrastructure suitability class.
7. Per-road probabilities are aggregated by the length each road contributes to the route.
8. The frontend shows route geometry, route metrics, data status and explanations.

## Offline flow

1. The user explicitly selects offline mode.
2. The API loads the configured directed keyed GraphML graph from `SAFEWALK_GRAPH_PATH`.
3. Pedestrian-access filtering removes explicitly prohibited road edges while preserving direction and parallel edge keys.
4. Origin and destination are snapped to graph nodes, with a 500 m maximum.
5. Yen, MPS 1999, or both generate candidates on the same filtered graph.
6. Route geometry is built from the exact keyed edges.
7. Each route is enriched from the local SQLite index only. No ORS or Overpass network request is made.
8. Infrastructure scoring is performed only when every required data category covers the route corridor and route-to-road feature matching is complete. Otherwise the score is withheld.

## Capability endpoint

`GET /api/routing/capabilities` reports the current graph path and availability, algorithm implementation semantics, SQLite asset presence and contextual-monitoring availability. Asset presence is not proof of valid geographic coverage; the route request performs the actual validation.

## Explicitly unavailable

Live camera monitoring and TEST/DEMO video processing remain unavailable until authorised camera registry/feed information or licensed demo video/model assets are configured. Current endpoints return explicit unavailable states instead of invented camera coverage or activity.


## Request execution and observability

Graph loading, graph candidate generation, SQLite spatial lookups, route-to-road feature construction and model prediction run in a bounded two-worker executor. Work is admitted only when a worker slot is available; timed-out work retains its slot until the thread actually finishes, preventing an unbounded executor queue from building up.

Online route enrichment and per-route scoring share a 12-second budget. Offline route generation has a separate 15-second limit and uses only local files. A route scoring timeout or worker-capacity limit does not erase already generated route geometry; the response marks the score unavailable or returns an explicit service-capacity error where route generation itself could not complete.

Each route request receives an opaque request ID in the response body and `X-Request-ID` header. Structured stage events report stage duration, outcome, counts, route ID and remaining deadline. Exact coordinates and credential-like fields are stripped before logs are emitted.
