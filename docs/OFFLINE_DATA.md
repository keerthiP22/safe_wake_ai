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

## Rebuilding GraphML from a local OSM extract

The large binary GraphML and OSM extracts are kept out of Git; the local development copy has a December Bengaluru OSM XML extract. The cleaned road CSV is not a safe substitute: its geometry is largely polygonal and it does not retain the connected OSM node topology needed to build a directed routing graph. Do not connect polygon centroids or polygon vertices and call the result a street network.

A reproducible builder is available:

```bash
python -m backend.build_offline_graph \
  --input /absolute/path/to/bengaluru.osm \
  --collection-date YYYY-MM-DD \
  --require-point 13.287571,77.596896 \
  --require-point 12.971600,77.594600
```

The builder writes to `data/offline/bengaluru_walk_candidate.graphml` by default so the existing graph is not overwritten. Supply `--source-url` only when the original HTTP(S) download URL is known; otherwise omit it and the sidecar records that the original URL was not recorded. Never invent a source URL or infer the data date from the filename. `--collection-date` must be the actual extract date. When omitted, the builder reads an explicit extract-level timestamp from the OSM XML header if one is present; it never guesses from the filename or filesystem modification time. The example coverage points represent the GITAM Bengaluru campus and central Bengaluru; add Doddaballapura and the exact reviewer start/destination points using repeated `--require-point` arguments. Repeat `--require-point` for every required coverage checkpoint. Each point must snap to a retained pedestrian edge within 500 m or the build fails.

The builder reads only a local `.osm` or `.xml` file; it does not call Overpass or download data. It preserves directed graph edges, retains disconnected components, records the input SHA-256 and source metadata, applies the conservative pedestrian filter, validates positive edge lengths and WGS84 coordinates, then writes a candidate GraphML plus a JSON provenance sidecar atomically. If the source is PBF, convert it to OSM XML with an OSM data utility before invoking the script.

The graph builder intentionally does not infer reverse walking arcs from motor-vehicle one-way tags. Review `oneway:foot`, `foot:forward` and `foot:backward` tags for the selected study area before relying on one-way corridors. Keep the original extract and sidecar with the graph.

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

Neither binary asset is checked into this repository or present in the project files available during this integration pass. The builder, routing adapter and context provider are implemented and tested against synthetic fixtures, but Bengaluru offline routing and real SQLite enrichment remain blocked until the actual files are supplied and validated. Record their file hashes and source manifests when adding them to the runtime.
