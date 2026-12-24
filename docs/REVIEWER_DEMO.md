# SafeWalk AI — Reviewer Demonstration Script

## Primary Objective 3 demonstration: Yen vs MPS 1999

This is the main algorithm demonstration reviewers should see. Do not begin with the Normal/Night preference controls or online ORS alternatives; those are supporting route features.

### Preflight

1. Build and validate the actual Bengaluru pedestrian GraphML from the provenance-tracked OSM XML extract. Follow [Offline Data Assets and Configuration](OFFLINE_DATA.md). Do not substitute a synthetic graph or a graph that excludes the study-area endpoints.
2. Set `SAFEWALK_GRAPH_PATH` to the validated GraphML path and restart the backend.
3. Open `GET /api/routing/capabilities`. Confirm `offline.available` is `true`, and record the graph node/edge counts and provenance.
4. The SQLite context index is **not required to run Yen vs MPS**. It is a separate asset used for local infrastructure enrichment. Without a complete SQLite index, the algorithms can still be compared, but infrastructure scores must remain unavailable.
5. Start the React dashboard, select **Offline** routing, and choose the same Bengaluru start and destination for the entire comparison.

### What the reviewer should see

The dashboard submits `POST /api/routes?mode=offline&algorithm=both&k=3&context_mode=normal`. The two algorithms run against the same loaded directed pedestrian `MultiDiGraph`, the same snapped origin and destination nodes, the same `K=3`, and the same positive `length` edge weight in metres.

Show the **Objective 3 · primary algorithm comparison** panel first:

- Median runtime, plus the observed minimum and maximum from three runs for each algorithm.
- Number of candidates returned out of the requested K.
- Number of navigation-eligible candidates.
- Shortest navigation-eligible candidate length.
- Count of candidates with repeated nodes.
- Shared input evidence: graph node/edge counts, snapped endpoints, edge-weight name/unit, K and benchmark repetition count.

Then show the map and route cards:

- **Yen** candidates are blue. Yen returns loopless paths, so each result is eligible for navigation when it has a valid geometry.
- **MPS 1999** candidates are orange. MPS ranks unconstrained walks; a walk can revisit a node. Repeated-node candidates remain visible (dashed) for algorithm analysis but are disabled for turn-by-turn navigation.
- Compare route lengths, candidate counts, overlap/diversity and navigability. Do not compare the two result sets as though they had identical path constraints.

The UI currently requests K=3. The API accepts K from 1 to 6. For a fair live comparison, keep the same K and exact endpoints when rerunning. Record the actual graph provenance, endpoint snap distances and returned values in the review notes; do not prepare benchmark numbers in advance.

### Equivalent API request

Use this only after the validated GraphML is configured. Replace the example coordinates with the exact start and destination chosen for the live demonstration.

```bash
curl -sS -X POST \
  'http://127.0.0.1:8000/api/routes?mode=offline&algorithm=both&k=3&context_mode=normal' \
  -H 'Content-Type: application/json' \
  -d '{
    "start": {"latitude": 13.287571, "longitude": 77.596896},
    "start_name": "GITAM Bengaluru Campus",
    "destination": {"latitude": 12.971600, "longitude": 77.594600},
    "destination_name": "Central Bengaluru"
  }' | python -m json.tool
```

The coordinates above are example coverage points already documented for graph validation; confirm they are inside the supplied graph before using them as a route pair. A successful graph build alone is not enough: the chosen origin and destination must each snap to retained pedestrian edges within the 500 m limit.

### How to explain the result

Do not announce a universal winner. The algorithms solve related but different problems:

- Yen finds K shortest **loopless paths**.
- MPS 1999 ranks K shortest **unconstrained walks**, which may contain repeated nodes.

The comparison is about their behavior on the same real pedestrian graph and request: returned candidates, route length, runtime, diversity and navigation eligibility. Runtime is a small in-process benchmark (three repetitions), not a statistically conclusive performance study. Timing depends on the machine, graph and request.

If MPS returns fewer navigation-eligible routes, explain that the algorithm's unconstrained-walk semantics can produce repeated-node candidates; SafeWalk preserves those raw results for review instead of silently rewriting them.

## If the Bengaluru graph is still missing

Do not demonstrate the algorithm comparison using an empty, synthetic or undocumented graph and present it as Bengaluru performance. Show `GET /api/routing/capabilities` and the explicit `offline_graph_unavailable` response, then state that the code and controlled-fixture tests are implemented but the real Bengaluru routing asset is not yet available. Offline mode does not silently fall back to ORS.

## Supporting online route demonstration

1. Configure a valid ORS API key and start the FastAPI backend and React dashboard.
2. Search for a known Bengaluru start location and destination. Select the exact search results and verify the coordinates shown on the map.
3. Generate online walking alternatives.
4. Compare route geometry, distance, estimated duration and mapped OSM features.
5. Open the infrastructure explanation and state that the model score comes from pseudo-labelled per-road features aggregated by route length.
6. State explicitly that the score is not an accident or crime probability and is not ground-truth validated.

Normal/Night preferences and named-place distribution are supporting features for route preference, not substitutes for the Yen-vs-MPS algorithm comparison. Night mode adds weight to mapped lighting evidence; it cannot confirm that a lamp works or that a location is safe after dark.

## Contextual monitoring

Show contextual assessment as unavailable until a verified, authorised camera registry and source adapter exist. Do not present synthetic CCTV locations, fabricated detections or mock activity as live monitoring.

## Likely reviewer questions

**Which algorithm is better?**  
There is no universal winner from this comparison. Yen guarantees loopless path candidates; MPS ranks unconstrained walks. Compare the observed output semantics, navigability, candidate lengths, diversity and runtime on the same graph and request.

**Why does MPS show repeated nodes?**  
MPS 1999 ranks unconstrained walks, so revisiting a node is allowed by its search space. SafeWalk keeps those raw outputs visible for algorithm review and disables them for navigation.

**Are the runtime numbers definitive?**  
No. They are median values from three in-process runs on the current machine and graph. They are useful for a controlled prototype comparison, not a universal complexity or performance claim.

**Is the model predicting safety?**  
No. It predicts classes created from infrastructure heuristics and returns a pseudo-label-derived infrastructure suitability index. It is not trained or validated on observed accident, crime or pedestrian-safety outcomes.

**Why are some infrastructure scores missing?**  
The route may not have complete local context coverage, complete road-geometry matching or supported road classes. The system withholds a score when evidence is insufficient.

**Can offline mode silently use ORS?**  
No. Offline mode uses the local graph and, when configured, the local SQLite context index. It does not make network requests.

**Does contextual monitoring use live CCTV?**  
Not currently. It remains unavailable until authorised sources and adapters are configured.
