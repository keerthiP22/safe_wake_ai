# Offline Data Assets and Configuration

## Two independent assets

| Asset | Purpose | Default path |
|---|---|---|
| Bengaluru walking GraphML | Local graph routing for Yen/MPS | `data/offline/bengaluru_walk.graphml` |
| Bengaluru context SQLite index | Route-corridor infrastructure enrichment only | `data/offline/bengaluru_context_20261212.sqlite` |

The SQLite file is not a routing graph. Having the SQLite index does not enable offline route generation. Having GraphML does not provide the infrastructure observations used by the model.

## Configuration

Set either environment variable to use a non-default path:

```dotenv
SAFEWALK_GRAPH_PATH=/absolute/path/to/bengaluru_walk.graphml
SAFEWALK_CONTEXT_DB_PATH=/absolute/path/to/bengaluru_context_20261212.sqlite
```

Do not commit API keys, user tokens or sensitive configuration.

## Graph validation

Before enabling the graph for a demonstration, check:

- Directed NetworkX MultiDiGraph structure.
- WGS84 longitude/latitude coordinate system.
- Numeric node x/y coordinates and valid bounds.
- Required edge length values and usable geometry.
- Actual geographic coverage of the proposed demonstration endpoints.
- OSM collection provenance, collection date, query extent and a checksum.
- Conservative pedestrian-access filtering and the 500 m endpoint snap limit.

A previous audit found that an older graph's geographic bounds excluded GITAM University and Doddaballapura. Do not assume endpoint snapping fixes missing geographic coverage.

## SQLite validation

The provider expects feature records, a spatial R-tree, metadata and a source manifest. It validates schema and metadata at request time, opens the database read-only, uses the R-tree to fetch candidates, then performs exact intersection checks against a 400 m route corridor.

Complete coverage is required for roads, crossings, street lamps and lit features. Coverage that is absent or unknown is not treated as complete. The original geometry type and canonical tags must remain intact; Polygon geometries must not be converted into invented `area` tags.

## Current asset status

Neither binary asset is checked into this repository or present in the project files available during this integration pass. The provider and routing adapters are implemented and tested against synthetic fixtures, but Bengaluru offline routing and real SQLite enrichment remain blocked until the actual files are supplied and validated. Record their file hashes and source manifests when adding them to the runtime.
