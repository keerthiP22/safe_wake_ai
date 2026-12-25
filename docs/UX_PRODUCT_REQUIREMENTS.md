# SafeWalk AI — User Experience Requirements

> This document defines product and interface objectives. It does not replace or renumber the official academic objectives in the capstone presentation. The implementation order below is a user-experience priority, not a change to the project's approved research scope.

## Product promise

Help a pedestrian choose and follow a walking route with a clear understanding of the mapped evidence available for that route. SafeWalk must never present infrastructure suitability as a guarantee of safety, and must never invent a score when the required evidence is incomplete.

## Primary user journeys

### 1. Everyday pedestrian — find a destination

The user should be able to find a destination without knowing its exact formal name.

Required experience:
- Text search with debounced suggestions and keyboard navigation.
- Voice destination entry where the browser supports speech recognition; provide a clear typed-search fallback when unsupported or permission is denied.
- Map-based destination selection.
- Nearby category shortcuts (for example hospitals, pharmacies, cafes and bus stops) when a usable current location is available.
- Recent destinations saved locally on the device, with no account required.
- Search failure states that explain what the user can do next and retain any local matches. Do not show raw HTTP responses or stack traces.

Acceptance criteria:
- A user can select a destination from text results, voice-transcribed text, a recent place, a nearby category result or a map pin.
- Voice input never silently selects a result. The user reviews and confirms a matching place.
- The map picker displays the selected coordinates before confirmation.
- When the online provider fails, the user can still use any local match, recent destination, nearby alternative or map selection.

### 2. Everyday pedestrian — understand route options

The route screen must answer: how long is each option, how far is it, what evidence is available, and why can or cannot SafeWalk recommend it?

Required experience:
- Clearly numbered or named alternatives, with distance and estimated duration visible at a glance.
- A recommendation label only when a route has actually received a valid ranking score.
- An explicit score-unavailable explanation when the evidence or model coverage is insufficient.
- Map colours/legends that describe what is actually encoded. Do not label a route “safer” based solely on an unvalidated infrastructure score or use a safety colour when no score exists.
- Plain-language explanations of mapped infrastructure, lighting and place context, with missing data distinguished from a verified absence.
- Scoring weights and component values must come from the actual response for the selected mode; do not hard-code percentages in the UI.

Acceptance criteria:
- An unscored route is never labelled “Recommended”.
- The map never claims that a route is safer when no validated comparative score exists.
- Technical model/provider exceptions are translated into actionable, non-misleading explanations.
- The user can distinguish “not mapped”, “not available”, “not supported by the model” and “observed absent” wherever the underlying response can make that distinction.

### 3. Everyday pedestrian — follow a journey

Required experience:
- Explain GPS permission and provide clear acquiring, tracking, low-accuracy, stale and unavailable states.
- Keep route progress, distance remaining and estimated time remaining readable.
- Keep pause/end controls and emergency access easy to find.
- Make the page-session limitation explicit; do not imply reliable background tracking if it is not supported.
- Nearby assistance must be presented as mapped information, not a guarantee that a service is open or able to respond.

Acceptance criteria:
- A journey is not described as actively tracking until a valid location stream is being received.
- GPS errors include a useful next step.
- SOS wording accurately describes what the control does (for example opening the device dialler), not an automatic emergency dispatch.

### 4. Researcher/reviewer — inspect the methods

Provide an intentionally separate Research Lab / reviewer view rather than exposing algorithm and diagnostics terminology in the everyday pedestrian flow.

Required experience:
- Yen vs MPS 1999 comparison on the same graph, origin/destination, edge-cost definition and K.
- Runtime methodology and repeated-run statistics.
- Candidate counts, navigability, repeated-node behaviour, route overlap/diversity and path-cost comparisons.
- Clear distinction between algorithm execution time and end-to-end request time.
- Infrastructure feature definitions, scoring weights, data completeness, limitations and reproducibility information.
- Explicit indication of whether a result is synthetic, test data or real Bengaluru data.

Acceptance criteria:
- A reviewer can identify all shared benchmark inputs and reproduce the comparison.
- Synthetic and real-world results are never presented as interchangeable.
- The everyday pedestrian screen does not require users to understand graph nodes, route algorithms or experiment settings.

## Interface principles

1. Truthful before reassuring: avoid unsupported safety labels, guessed scores or false precision.
2. Progressive disclosure: show the next useful decision first; keep model detail and diagnostics expandable or in the Research Lab.
3. Recovery over dead ends: every empty, unavailable or failed state offers a useful next action.
4. Consistent map language: each colour or line style has one stable meaning and a visible legend.
5. Accessible interaction: keyboard selection, readable contrast, labelled controls, live status announcements and mobile-sized touch targets.
6. Privacy by default: recent destinations stay on the device; voice recognition is optional and browser-provided; explain location use before requesting permission.

## Delivery order

### Phase A — Frontend-first discovery and interaction
- Destination field with voice entry, map picker, local recent places and nearby shortcuts.
- Resilient search states and review-before-select behaviour.
- Honest route labels, unscored state and dynamic scoring explanations.
- Progressive disclosure for development-only diagnostics.
- Responsive layout and clear map legends.

### Phase B — Pedestrian results and journey usability
- Improve alternative-route cards and route-selection hierarchy.
- Clarify GPS acquisition/tracking state, progress and assistance access.
- Test the full user flow on desktop and mobile viewports.

### Phase C — Research Lab and reviewer experience
- Separate research navigation from the everyday pedestrian flow.
- Present the Yen vs MPS 1999 comparison with method, metrics and reproducibility.
- Show dataset provenance, coverage and scoring semantics.

### Phase D — Backend and data validity
- Resolve unsupported training road types and align training/inference contracts.
- Audit route-level feature coverage and score calibration.
- Validate scoring against independently reviewed evidence; pseudo-label agreement must not be described as ground-truth safety accuracy.
- Run Yen/MPS on the real Bengaluru pedestrian graph and capture reproducible benchmark results.
- Fix provider reliability, caching and offline/online search parity.

## Current frontend-first branch

Branch: `chatgpt/ux-discovery-refresh`

This branch contains the first implementation slice for Phase A:
- Destination voice input using the browser Speech Recognition API when available.
- Nearby category shortcuts and device-local recent destinations.
- Map-based destination picker.
- More useful search-provider failure messaging that can retain local suggestions.
- Neutral route-map legend and no recommendation badge for unscored routes.
- Score explanation driven by the response's actual breakdown rather than hard-coded percentages.
- Development-only video diagnostics collapsed by default.

This is an initial implementation, not a completed usability study. Manual testing with representative users and mobile devices is still required.
