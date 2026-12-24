# Offline Data Assets and Configuration

## Two independent assets

| Asset | Purpose | Default path |
|---|---|---|
| Bengaluru walking GraphML | Local graph routing for Yen/MPS | `data/offline/bengaluru_walk.graphml` |
| Bengaluru context SQLite index | Route-corridor infrastructure enrichment only | `data/offline/bengaluru_context_20261212.sqlite` |

The SQLite file is not a routing graph. Having the SQLite index does not enable offline route generation. Having GraphML does not provide the infrastructure observations used by the model. **The Yen-vs-MPS algorithm comparison requires the GraphML asset; it does not require SQLite.**

## Configuration

Set either environment variable to use a non-default path:

```dotenv
SAFEWALK_GRAPH_PATH=/absolute/path/to/bengaluru_walk.graphml
SAFEWALK_CONTEXT_DB_PATH=/absolute/path/to/bengaluru_context_20261212.sqlite
```

Do not commit API keys, user tokens or sensitive configuration.

## Build GraphML from the available local OSM PBF

The project logs from December 22, 2026 record a local source PBF at `data/offline/bengaluru_region_261201.osm.pbf` and a smaller bounding-box extract at `data/offline_builder/bengaluru_bbox_test.osm.pbf`. The latter's recorded data bounds are approximately west 77.380001, south 12.78, east 77.8999997, north 13.3799995. That bounding box includes the documented GITAM and central Bengaluru coverage checkpoints, but bounds alone do not prove that routable pedestrian ways connect the endpoints. The raw PBF binaries are local assets and are not committed to this repository.

A maintained PBF entry point is now available:

```bash
# Run from the repository root.
python -m backend.build_offline_graph_from_pbf \
  --input data/offline_builder/bengaluru_bbox_test.osm.pbf \
  --output data/offline/bengaluru_walk_candidate.graphml \
  --require-point 13.287571,77.596896 \
  --require-point 12.971600,77.594600
```

The command requires the `osmium` CLI on PATH (the earlier local logs show Osmium 1.19.1). It:

1. Reads the extract's replication timestamp from the PBF header, when present.
2. Uses `osmium tags-filter w/highway` to retain highway ways and their referenced nodes. It deliberately does not use `-R`, which would omit the nodes needed to construct the graph.
3. Converts that reduced PBF to OSM XML using `osmium cat -f osm`.
4. Passes the temporary XML to the shared SafeWalk GraphML builder, which applies the current conservative pedestrian-access policy, validates directed keyed graph structure, EPSG:4326 coordinates, positive edge lengths and every required point's snap distance (maximum 500 m).
5. Writes a candidate GraphML file and provenance sidecar. The sidecar records the **original PBF SHA-256**, source filename, extract date, Osmium version and conversion steps; temporary conversion files are removed.

The local PBF logs show the latest individual OSM object timestamp as `2026-12-01T14:56:23Z`, but that is not necessarily the extract snapshot timestamp. The bbox-test PBF header shown in those logs did not list an `osmosis_replication_timestamp`. Therefore, if the command reports that the PBF header has no replication timestamp, supply `--collection-date YYYY-MM-DD` using the actual source extract date from the original download/source metadata. **Do not use the latest object edit timestamp or infer the date from the filename.** The `--source-url` argument is optional; include it only if the original download URL is known.

Before using the resulting graph, add the exact reviewer start and destination as required points. Repeat `--require-point LAT,LON` for each point. Each point must snap to a retained pedestrian edge within 500 m. The builder checks coverage and edge validity; the live route request must still confirm that a directed path exists between the chosen start and destination.

If the smaller bbox file is absent locally, first verify the source file and bounds:

```bash
osmium fileinfo --extended data/offline_builder/bengaluru_bbox_test.osm.pbf
osmium fileinfo --get=header.option.osmosis_replication_timestamp data/offline_builder/bengaluru_bbox_test.osm.pbf
```

Do not build from `bengaluru_walk_extract.osm.pbf` solely because its header advertises a desired bbox: the earlier log reports a much broader actual data bounding box for that file. Use the bbox-test extract whose reported actual data bounds match the intended Bengaluru extent, then validate required points with the builder.

## Activate and test the candidate graph

After the build succeeds, point the backend at the candidate graph:

```bash
export SAFEWALK_GRAPH_PATH="$(pwd)/data/offline/bengaluru_walk_candidate.graphml"
uvicorn backend.main:app --reload --port 8000
```

Check readiness:

```bash
curl -sS http://127.0.0.1:8000/api/routing/capabilities | python -m json.tool
```

Confirm `offline.available` is `true`, note graph node/edge counts and the source PBF checksum/provenance, then run the same actual start/destination pair through offline `algorithm=both`, `k=3`. The dashboard uses the same parameters. Record the real route output; do not invent benchmark timings or claim that a graph build alone proves route connectivity.

## Existing XML-only builder

For an OSM `.osm` or `.xml` input, the lower-level `backend.build_offline_graph` command remains available:

```bash
python -m backend.build_offline_graph \
  --input /absolute/path/to/bengaluru.osm \
  --collection-date YYYY-MM-DD \
  --require-point 13.287571,77.596896 \
  --require-point 12.971600,77.594600
```

It writes to `data/offline/bengaluru_walk_candidate.graphml` by default. It does not download data.

## Graph validation

Before enabling the graph for a demonstration, check:

- Directed NetworkX MultiDiGraph structure.
- WGS84 longitude/latitude coordinate system.
- Numeric node x/y coordinates and valid bounds.
- Required edge length values and usable geometry.
- Actual geographic coverage of the proposed demonstration endpoints.
- OSM collection provenance, collection date, query extent and a checksum.
- Conservative pedestrian-access filtering and the 500 m endpoint snap limit.
- A successful directed route between the exact reviewer start and destination.

A previous audit found that an older graph's geographic bounds excluded GITAM University and Doddaballapura. Do not assume endpoint snapping fixes missing geographic coverage.

## SQLite validation

The provider expects feature records, a spatial R-tree, metadata and a source manifest. It validates schema and metadata at request time, opens the database read-only, uses the R-tree to fetch candidates, then performs exact intersection checks against a 400 m route corridor.

Complete coverage is required for roads, crossings, street lamps and lit features. Coverage that is absent or unknown is not treated as complete. The original geometry type and canonical tags must remain intact; Polygon geometries must not be converted into invented `area` tags.

## Current asset status

The project logs establish that local PBF extracts were generated, but the binary PBFs and a validated GraphML candidate are not present in this repository. The PBF conversion/build entry point and routing adapter are implemented; the local PBF-to-GraphML command still needs to be run against the user's actual file, then its generated graph must be validated and smoke-tested with the real reviewer route. The actual SQLite index is also not checked into the repository and remains separate from the Yen/MPS comparison.
