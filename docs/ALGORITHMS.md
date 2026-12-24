# Yen and MPS 1999 — Route Algorithm Notes

## Shared input

Both algorithms operate on the same directed NetworkX MultiDiGraph, after the same pedestrian-access filter, with the same origin node, destination node, edge keys and positive `length` edge cost. This avoids comparing algorithms on different graph snapshots or cost functions.

## Yen's algorithm

Yen's K-shortest loopless path algorithm returns up to K distinct paths ranked by total edge cost. A path is loopless: it does not repeat an internal node. This is the natural candidate set for turn-by-turn route navigation.

SafeWalk preserves edge keys in every returned path so parallel edges between the same nodes are not accidentally replaced with another edge's geometry or length.

## Martins–Pascoal–Santos (MPS 1999)

The MPS 1999 implementation ranks unconstrained walks. Its search space is not the same as Yen's loopless path search. A returned walk may revisit an internal node and therefore may not be a useful navigation route.

SafeWalk keeps raw MPS candidates in the response for algorithm review. It does not silently remove repeated nodes and then claim that the modified result is the original MPS ranking. Instead, each result reports repeated-node count, loopless status and navigation eligibility. Repeated-node candidates remain visible but are disabled for navigation.

## Reviewer-facing Yen vs MPS comparison

The primary Objective 3 demonstration runs both algorithms against the exact same loaded directed pedestrian MultiDiGraph. Both receive the same snapped origin node, snapped destination node, K value and positive `length` edge-cost attribute (metres). No algorithm receives a different graph, endpoint pair or cost function.

Each algorithm is executed three times on that shared input. The comparison reports the median execution time and the observed minimum/maximum. This reduces the influence of a single noisy timing sample, but it is still a small in-process benchmark, not a statistically conclusive performance study. The algorithm outputs are deterministic for a fixed graph and request; the final repeated run's candidates are retained for display.

The frontend presents Yen candidates in blue and MPS 1999 candidates in orange on the same map. MPS candidates that revisit nodes remain visible as dashed raw walks, but are explicitly marked ineligible for navigation. The comparison panel reports runtime, returned K candidates, shortest navigable candidate length, repeated-node candidates and shared benchmark inputs.

The demonstration should not claim that one algorithm is universally better. Yen optimizes for loopless route alternatives; MPS ranks unconstrained walks. Reviewers should compare the trade-off between route diversity, path validity, candidate count and runtime for the same origin/destination pair.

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

## Normal and Night route preferences

Route ranking is shared by online ORS alternatives and offline graph candidates when the required route evidence is available.

- **Normal:** 80% mapped infrastructure-suitability model score + 20% relative distance score.
- **Night:** 65% mapped infrastructure-suitability model score + 20% mapped lighting-evidence score + 15% relative distance score.

Distance is min-max normalized across candidates that have all evidence required by the selected mode. If evidence is missing, the candidate remains visible but is not assigned a fabricated score. In Night mode, candidates without a valid lighting feature score are not ranked.

The Random Forest already receives lighting as one of its input features. Night mode deliberately gives mapped lighting an additional direct weight to express a stronger preference; this is a preference heuristic with overlapping evidence, not an independent safety measurement. Lighting evidence comes from mapped street lamps and explicit OSM lighting tags. It cannot confirm that a lamp works, that lighting is switched on, or that a street is safe after dark.

## Establishment distribution

Route feature enrichment also counts unique named OSM elements tagged as amenity, healthcare, shop, tourism or leisure within the configured route corridor. Each OSM element is counted once using a deterministic primary-tag precedence. These counts are descriptive context only: OSM tags do not establish opening hours, occupancy, actual pedestrian activity or safety. A zero count means no named matching features were mapped in the returned corridor data, not that no businesses or services exist.

The online corridor query reports its buffer distance. The current offline SQLite coverage contract does not include a verified establishments category, so offline establishment counts are explicitly marked unavailable rather than treated as zero.

## Interpretation

Do not compare Yen and MPS by treating their path constraints as identical. Compare their output semantics, execution time and candidate sets transparently. When route scores are available, both modes rank only navigation-eligible candidates with complete evidence for the selected preference. When scores are unavailable, the system reports that limitation and retains the raw candidates; it must not imply that shortest distance alone is the safest route.

All composite scores describe relative mapped infrastructure preferences. The Random Forest was trained against heuristic pseudo-labels and has not been validated against ground-truth pedestrian safety outcomes. SafeWalk does not infer crime risk, street activity, working lamps or real-world safety from these scores.
