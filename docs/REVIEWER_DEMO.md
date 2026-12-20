# SafeWalk AI — Reviewer Demonstration Script

## Opening

“Conventional navigation tools generally optimise journey distance or time. SafeWalk AI focuses on pedestrian route alternatives and the infrastructure characteristics mapped along those routes. It compares route candidates, explains the mapped evidence available, and reports missing evidence rather than assuming that an unmapped feature does not exist.”

## Online demonstration

1. Start the FastAPI backend and React dashboard with an ORS API key configured.
2. Search for a known Bengaluru start location and destination.
3. Select exact search results and verify the coordinates shown on the map.
4. Generate online walking alternatives.
5. Compare route geometry, distance, estimated duration and mapped OSM features.
6. Open the infrastructure explanation and show that the model score is based on pseudo-labelled per-road features aggregated by route length.
7. Explicitly state that the score is not accident or crime probability and is not ground-truth validated.

## Offline algorithm demonstration — only after local assets are supplied

1. Configure `SAFEWALK_GRAPH_PATH` to the validated Bengaluru GraphML graph.
2. Configure `SAFEWALK_CONTEXT_DB_PATH` to the validated local SQLite index.
3. Check `GET /api/routing/capabilities` and confirm the graph is available.
4. Select offline routing with Yen and MPS 1999 enabled.
5. Compare candidate count, execution time, length, route overlap and repeated-node count.
6. Show that Yen candidates are loopless and that MPS repeated-node walks are retained for algorithm review but disabled for navigation.
7. Show local context coverage and the per-road suitability aggregation only if all required corridor categories and route geometry are fully covered.

Do not perform this section with a substitute empty graph or a smaller undocumented graph. If assets are missing, show the explicit `offline_graph_unavailable` response and explain the blocker.

## Contextual monitoring

Show the contextual assessment state as unavailable until a verified, authorised camera registry and source adapter exist. Do not present synthetic CCTV locations, fabricated detections or mock activity as live monitoring.

## Likely reviewer questions

**Is the model predicting safety?**  
No. It predicts classes created by infrastructure heuristics and returns a pseudo-label-derived infrastructure suitability index.

**Why compare two algorithms?**  
They have different path constraints. Yen returns loopless paths; MPS 1999 ranks unconstrained walks. The project exposes that difference rather than pretending the outputs are identical.

**Why are some scores missing?**  
The route may not have complete local context coverage, complete road geometry matching or supported road classes. The system withholds a score when evidence is insufficient.

**Can offline mode silently use ORS?**  
No. Offline mode uses only local graph and SQLite assets. It does not make network requests.

**Does contextual monitoring use live CCTV?**  
Not currently. It remains disabled until authorised sources and adapters are configured.
