# Yen and MPS 1999 — Route Algorithm Notes

## Shared input

Both algorithms operate on the same directed NetworkX MultiDiGraph, after the same pedestrian-access filter, with the same origin node, destination node, edge keys and positive `length` edge cost. This avoids comparing algorithms on different graph snapshots or cost functions.

## Yen's algorithm

Yen's K-shortest loopless path algorithm returns up to K distinct paths ranked by total edge cost. A path is loopless: it does not repeat an internal node. This is the natural candidate set for turn-by-turn route navigation.

SafeWalk preserves edge keys in every returned path so parallel edges between the same nodes are not accidentally replaced with another edge's geometry or length.

## Martins–Pascoal–Santos (MPS 1999)

The MPS 1999 implementation ranks unconstrained walks. Its search space is not the same as Yen's loopless path search. A returned walk may revisit an internal node and therefore may not be a useful navigation route.

SafeWalk keeps raw MPS candidates in the response for algorithm review. It does not silently remove repeated nodes and then claim that the modified result is the original MPS ranking. Instead, each result reports repeated-node count, loopless status and navigation eligibility. Repeated-node candidates remain visible but are disabled for navigation.

## Response metrics

The offline route response reports:

- Algorithm name and per-algorithm execution time.
- Number of returned candidates versus requested K.
- Rank and total length.
- Estimated duration using a documented fixed walking-speed assumption of 1.2 m/s. This is not a live ETA.
- Repeated-node count and loopless status.
- Route overlap against the first candidate from the other algorithm.
- A candidate-set edge-diversity indicator.
- Navigation eligibility and rejection reason.
- Infrastructure suitability status when complete local data exists.

## Interpretation

Do not compare Yen and MPS by treating their path constraints as identical. Compare their output semantics, execution time and candidate sets transparently. The offline recommendation is currently the shortest navigation-eligible returned candidate; the infrastructure suitability score is an additional descriptive estimate, not a proof of safety or the sole selection rule.
