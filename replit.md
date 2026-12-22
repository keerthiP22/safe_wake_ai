# SafeWalk AI — repository operating notes

SafeWalk AI is a pedestrian-route recommendation prototype. The current backend is Python/FastAPI and uses OpenRouteService for walking routes, OpenStreetMap/Nominatim for place search and reverse geocoding, Overpass for pedestrian-infrastructure features, and a Random Forest trained on infrastructure-derived pseudo-labels.

## Run locally

- Install Python dependencies: python -m pip install -r backend/requirements.txt
- Run the API from the repository root: uvicorn backend.main:app --reload --port 8000
- Run frontend dev server: pnpm --filter @workspace/safe-pedestrian-route run dev
- Run backend unit tests: python -m unittest discover -s backend/tests -v
- Build/typecheck frontend: pnpm run typecheck and pnpm --filter @workspace/safe-pedestrian-route run build

Create backend/.env locally with ORS_API_KEY=... . Never commit real credentials.

## Project structure

- backend/ — FastAPI endpoints, ORS/Nominatim services, OSM feature extraction, destination resolver, ML inference, and tests.
- ml/ — pseudo-labelled dataset builder and Random Forest training.
- data/ — cleaned Bengaluru OSM datasets and derived training tables.
- artifacts/safe-pedestrian-route/ — React/TypeScript frontend artifact.
- lib/api-spec/ — API contract sources.

## Product and evaluation constraints

- Random Forest labels are pseudo-labels based on infrastructure heuristics. Report agreement with those labels as pseudo-label validation, not as accident-risk accuracy or ground-truth safety accuracy.
- An OSM tag not being present is not proof that the infrastructure is absent. Distinguish unknown, unmapped, unavailable and explicitly tagged absence.
- Public Overpass/Nominatim/ORS services can rate-limit or fail. Keep requests bounded and expose provider-unavailable states to the user.
- Offline route availability is geographically limited. Never imply universal offline coverage.
- Do not claim live CCTV coverage unless an authorised, configured data source is connected.
- Browser geolocation can be interrupted when a page is backgrounded or closed. Monitoring must be opt-in and clearly describe its limitations.
- Check that the checked-in frontend is the same version used for demos/deployment. Local working copies can be newer than the repository artifact.

## Current automation

GitHub Actions runs backend unit tests, frontend typecheck/build, and GPS journey helper tests on pushes to main and safewalk-completion, and on pull requests targeting main.

The frontend declares Leaflet dependencies. Use `pnpm install` (not `--frozen-lockfile`) when refreshing the workspace lockfile after dependency changes. Online ORS is the only route mode currently configured; offline Yen/MPS and live camera monitoring are intentionally reported as unavailable until their local graph/source assets are restored.
