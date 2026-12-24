# Objective 1 — OSM Data Collection and Preprocessing

## Official objective

Collect and preprocess OpenStreetMap data for urban walking routes, including pedestrian paths, sidewalks, crossings, road characteristics, lighting-related attributes and relevant building information.

## Pipeline architecture

The maintained implementation is in `data_pipeline/`:

| Stage | Entry point | Output |
|---|---|---|
| Collection | `python -m data_pipeline.collect_osm` | Raw, tiled GeoJSON and per-query checkpoints |
| Preprocessing | `python -m data_pipeline.prepare_data` | Cleaned category CSVs and data-quality report |
| Spatial indexing | `python -m data_pipeline.build_spatial_index` | SQLite feature table, WKB geometries, R-tree and provenance metadata |

The pipeline uses the same Bengaluru study-area bounds already used by the project: west 77.38, south 12.78, east 77.90, north 13.38 (EPSG:4326). The default tile size is 20 km in UTM zone 43N. Every tile is clipped to the study polygon before querying.

## Categories and OSM query definitions

The collector queries six categories. Establishment collection includes offices and public-transport features in addition to amenities, shops, tourism and leisure; crossing collection also includes `footway=crossing`:

| Category | OSM tag query | Purpose |
|---|---|---|
| Pedestrian roads | `highway=*` | Highway ways that pass pedestrian-access filtering; road attributes |
| Crossings | `highway=crossing` OR `crossing=*` OR `footway=crossing` | Crossing locations and mapped crossing attributes |
| Lit features | `lit=*` | Lighting-related mapped features |
| Street lamps | `man_made=street_lamp` OR `highway=street_lamp` | Mapped street lamp locations |
| Buildings | `building=*` | Building footprints and available building-use tags |
| Establishments | `amenity=*`, `healthcare=*`, `shop=*`, `tourism=*`, `leisure=*`, `office=*`, `public_transport=*` | Named places and nearby urban context |

Overpass tag dictionaries have union semantics: a feature matching any query arm can be returned. Features are identified by OSM element type and OSM numeric ID. A node, way and relation with the same numeric ID are different OSM elements and are not merged.

## Preferred path when a local Bengaluru PBF already exists

A local OSM PBF extract is available in the validation worktree:

```text
../safe_walk_ai_validation/data/offline_builder/bengaluru_walk_extract.osm.pbf
```

Its declared PBF header bounds and the XML extract's `<bounds>` both match the complete SafeWalk study rectangle (77.38, 12.78, 77.90, 13.38). The PBF's reported data-object bounding box is wider because complete OSM objects/referenced geometry can extend beyond the declared extract rectangle. The local collector uses the declared header bounds as the coverage contract and OSMnx's polygon filter to retain features intersecting the SafeWalk study polygon. Do not treat the wider object bounds as proof of extra study-area coverage.

Use the local collector first; it makes **zero Overpass/network requests** and writes the same collection manifest and raw GeoJSON checkpoint contract used by preprocessing and the SQLite builder:

```bash
python -m data_pipeline.collect_local_osm \
  --input ../safe_walk_ai_validation/data/offline_builder/bengaluru_walk_extract.osm.pbf \
  --run-id bengaluru-local-pbf-v1
```

The command requires the `osmium` CLI and the project's OSMnx installation. It runs `osmium tags-filter` once per category, retaining referenced nodes/ways/relations, converts each filtered PBF to temporary OSM XML, then calls `osmnx.features.features_from_xml` with the category tag union and the study-area polygon. Osmium's filter expressions are ORed and referenced objects are retained unless `-R` is passed; this pipeline deliberately does not use `-R`. OSMnx's XML reader filters an already-downloaded local file and makes no Overpass request.

The manifest records the original PBF SHA-256, byte size, source path, declared header bounds, actual data-object bounds, Osmium/OSMnx versions, and first/last object timestamps when available. The last individual object timestamp (currently 2026-12-01T14:56:23Z) is **not** the extract snapshot timestamp. The source PBF header did not provide an extract replication timestamp, so `osm_snapshot_timestamp` remains null. A local file modification date is not substituted for source provenance.

The local run has one full-study-area tile and six category outcomes. Its query hashes include the original PBF checksum, category filters, study polygon and tool versions. The same `--run-id` resumes only a matching PBF/checkpoint; use a new run ID for a different extract. If the category extraction fails, the failure is recorded and the run remains incomplete.

After the local collector reports `6/6` complete, run the existing preprocessing and index commands below with `--run-id bengaluru-local-pbf-v1`. Keep the earlier partial Overpass run (`bengaluru-expanded-v2`) as a separate run; do not mix its checkpoints or manifest with the PBF collection.

## Overpass collection fallback

Use Overpass only when no suitable local extract exists or when a quality audit identifies a specific missing coverage area/category. The live collector remains available:

From the repository root:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements.txt

python -m data_pipeline.collect_osm \
  --run-id bengaluru-expanded-v2
```

The Overpass collector writes:

```text
data/raw/osm/bengaluru-expanded-v2/
  collection_metadata.json
  raw/
    pedestrian_roads/
      r000_c000.geojson
      r000_c000.checkpoint.json
      ...
    crossings/
    lit_features/
    street_lamps/
    buildings/
    establishments/
```

Each tile/category pair has a deterministic query hash. On a rerun, the collector reuses an existing checkpoint only when the query hash matches and the stored feature file's SHA-256 is unchanged. A changed query, OSMnx version, Overpass endpoint or altered raw file is fetched again. Preprocessing also verifies each raw feature file's recorded SHA-256 before reading it, and stops if a checkpoint has been changed after collection.

Transient errors are retried with exponential backoff. A provider response that OSMnx identifies as “no matching features” is recorded as a successfully completed empty result. A timeout, server error, malformed response or exhausted retry budget is recorded as unresolved. Empty is not treated as a failure, and a failure is never treated as evidence that a category was absent in that tile.

The collection manifest records the study-area polygon, tile bounds, query definitions, query hashes (including OSMnx version and Overpass endpoint), per-tile/category outcomes, feature counts, attempt records, timestamps, software version and unresolved queries. It includes © OpenStreetMap contributors attribution and the Open Database License (ODbL-1.0). OSMnx 2.x is configured through `ox.settings.overpass_url`; the CLI accepts a base API URL such as `https://overpass-api.de/api` (not the `/interpreter` path, which OSMnx appends itself). HTTP response cache files are stored inside that run's ignored raw-data folder. The query timestamp is when collection occurred. OSMnx feature queries do not expose the exact Overpass database snapshot timestamp; no snapshot timestamp is fabricated.

Optional collection controls:

```bash
# Run one category while developing/debugging.
python -m data_pipeline.collect_osm \
  --run-id bengaluru-roads-only \
  --category pedestrian_roads

# Adjust tile size, retries, delay, timeout or Overpass endpoint.
python -m data_pipeline.collect_osm \
  --run-id bengaluru-expanded-v2 \
  --tile-size-km 15 \
  --attempts 4 \
  --retry-delay 3 \
  --timeout 240
```

A partial-category run is useful for debugging but is not a complete Objective 1 collection. The SQLite index builder requires all six Objective 1 categories to be defined and every tile/category pair to have exactly one successful or completed-empty result before it will mark the full Objective 1 collection complete. Its route-context coverage verdict is a separate, narrower check over the four core infrastructure categories (roads, crossings, lamps and lit features).

## Preprocessing and cleaning

After either collection path, preprocess the matching run:

```bash
python -m data_pipeline.prepare_data \
  --run-id bengaluru-local-pbf-v1
```

For the PBF-backed run, this reads the six local raw GeoJSON checkpoints. To preprocess the separate Overpass run instead, substitute `bengaluru-expanded-v2`. Never combine the two run IDs.

By default, outputs are isolated under `data/processed/<run-id>/cleaned/`:

- `data/processed/bengaluru-expanded-v2/cleaned/cleaned_bengaluru_pedestrian_roads.csv`
- `data/processed/bengaluru-expanded-v2/cleaned/cleaned_bengaluru_crossings.csv`
- `data/processed/bengaluru-expanded-v2/cleaned/cleaned_bengaluru_lit_features.csv`
- `data/processed/bengaluru-expanded-v2/cleaned/cleaned_bengaluru_street_lamps.csv`
- `data/processed/bengaluru-expanded-v2/cleaned/cleaned_bengaluru_buildings.csv`
- `data/processed/bengaluru-expanded-v2/cleaned/cleaned_bengaluru_establishments.csv`
- `data/processed/bengaluru-expanded-v2/objective1_data_quality_report.json`

This default is intentional: it does **not** overwrite the legacy `data/cleaned_bengaluru_*.csv` files that the current Objective 2 training pipeline reads. Supply `--output-directory` and `--report` only when you intentionally choose a different destination.

Cleaning preserves OSM identity, element type, original tag JSON, geometry and geometry type. Geometry remains in EPSG:4326. Points, lines and polygons are retained as their original geometry types; building footprints, crossing ways and lit polygons are not collapsed into centroids. Crossing and lamp point coordinates are additionally provided for compatibility with the current training pipeline.

Road features are passed through the shared `pedestrian_edge_decision` access policy. Explicit pedestrian restrictions and excluded road classes are recorded with rejection reasons. Missing attributes stay null. No default sidewalk, width, surface, lighting or crossing value is generated. Road rows are restricted to OSM ways before access filtering, so tagged nodes such as crossings and street lamps cannot enter the road-segment dataset. Duplicate tile results are removed by `(element_type, OSM ID)`.

The quality report records row counts, geometry type counts, invalid rows, feature bounds, missing-tag counts, duplicate removal counts, access-filter decisions, source run ID, collection time and output checksums.

## SQLite spatial index

Build the SQLite index after preprocessing:

```bash
python -m data_pipeline.build_spatial_index \
  --data-directory data/processed/bengaluru-local-pbf-v1/cleaned \
  --collection-manifest data/raw/osm/bengaluru-local-pbf-v1/collection_metadata.json \
  --quality-report data/processed/bengaluru-local-pbf-v1/objective1_data_quality_report.json \
  --output data/offline/bengaluru_context_bengaluru-local-pbf-v1.sqlite
```

The index is created atomically and contains:

- `feature_records`: OSM category, element type, OSM ID, geometry type, WKB geometry, canonical tags, source attributes and bounds.
- `feature_rtree`: R-tree bounding boxes keyed by feature ID.
- `source_manifest`: per-category input/output counts, invalid row count, checksum, bounds and tag/geometry summaries.
- `metadata`: schema version, CRS, collection manifest, source checksums and build environment.

The index is validated with `PRAGMA integrity_check` and bidirectional feature-table/R-tree consistency checks. It preserves geometry types and full geometry. The existing route-context provider opens the index read-only and performs exact geometry filtering after R-tree candidate lookup.

The full Objective 1 index release gate requires all six source categories: pedestrian roads, crossings, lit features, street lamps, buildings and establishments. The default builder refuses missing or duplicate tile/category outcomes, unresolved queries, missing cleaned files, and invalid rows in any of those six datasets. It records both the full Objective 1 collection verdict and a separate route-context verdict. The route-context completeness contract remains the four core categories: roads, crossings, street lamps and lit features. Missing buildings/establishments make Objective 1 incomplete but do not, by themselves, invalidate otherwise complete route-infrastructure coverage. Missing/invalid data in one of the four core categories makes route-context coverage incomplete. An explicitly incomplete build can be produced with `--allow-incomplete-coverage`; the database records those separate states, and the route provider withholds complete-context scoring whenever core context coverage is incomplete.

Once the new database is validated, configure it explicitly:

```bash
export SAFEWALK_CONTEXT_DB_PATH="$(pwd)/data/offline/bengaluru_context_bengaluru-expanded-v2.sqlite"
```

Do not overwrite the existing December database until the new file's source manifest, checksums, R-tree consistency, route-corridor coverage and downstream feature parity have been inspected.

## Known limitations and release gate

1. OpenStreetMap is volunteered and incomplete. An absent tag is unknown, not proof that an object or infrastructure feature is absent in the real world.
2. The OSM feature query time is recorded; the exact upstream database snapshot time is not available from the OSMnx response currently used.
3. Buildings and establishment tags are mapped context, not live occupancy, opening hours or foot traffic.
4. The data is not proof that a street lamp is operational or that a footpath is usable at the time of travel.
5. A successful collection requires every tile/category query to complete. Resolve failed queries and rerun before claiming a fully covered collection.
6. Validate the new database against multiple actual Bengaluru route corridors. An R-tree and schema test alone do not prove citywide coverage.
7. Rebuild the 13-feature training dataset from the approved cleaned outputs only after the new data is validated. Keep the existing `training_per_road_v1` feature contract unless a separate change proves training/inference parity.

Objective 1 should be marked complete only after a real run has completed every tile/category query across all six source categories, the quality report has no unexplained invalid or dropped rows, the SQLite index passes integrity and R-tree consistency checks, and its route-corridor coverage has been checked on real Bengaluru routes. The scripts and fixture tests establish a reproducible implementation; they do not mean that a fresh live Overpass collection has already been executed.
