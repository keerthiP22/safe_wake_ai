"""FastAPI backend for the Safe Pedestrian Route project."""

from typing import Any, Literal
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
import threading
import time
import uuid
from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from backend.ml_service import predict_safety
from backend.route_ml_features import (
    aggregate_road_predictions,
    build_route_road_feature_vectors,
)
from ml.feature_contract import FeatureSemanticsError, FeatureValidationError
from ml.feature_scoring import (
    EXPLICIT_LIT_SCORES,
    FOOT_ACCESS_SCORES,
    ROAD_TYPE_SCORES,
    score_width_m,
    score_width_value,
    weighted_score_distribution,
    weighted_surface_score,
    weighted_tag_score,
)

from backend.ors_service import (
    ORSError,
    get_walking_routes,
    reverse_geocode,
    search_places,
)

from backend.osm_service import (
    OSMError,
    extract_route_features,
    query_route_features,
    search_nearby_places,
)
from backend.destination_resolver import (
    DestinationResolverError,
    find_destination_candidates,
)
from backend.k_shortest_paths import RouteAlgorithmError
from backend.local_osm_context import (
    LocalOSMContextError,
    configured_database_path,
    query_local_osm_context,
)
from backend.route_observability import emit_route_event
from backend.offline_osm_service import (
    EndpointOutsideGraph,
    OfflineGraphUnavailable,
    OfflineRoutingError,
    build_offline_route_response,
    configured_graph_path,
    load_offline_graph,
)


app = FastAPI(
    title="Safe Pedestrian Route API",
    version="0.5.0",
    description="Backend for real pedestrian route recommendations.",
)


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


ROUTE_ENRICHMENT_BUDGET_SECONDS = 12.0
ROUTE_SYNC_WORKERS = 2
_ROUTE_SYNC_EXECUTOR = ThreadPoolExecutor(
    max_workers=ROUTE_SYNC_WORKERS,
    thread_name_prefix="safewalk-route",
)
_ROUTE_SYNC_SLOTS = threading.BoundedSemaphore(ROUTE_SYNC_WORKERS)
_ROUTE_LOGGER = logging.getLogger("safewalk.routes")


class _RouteWorkerCapacityError(RuntimeError):
    pass


class _RouteWorkerTimeoutError(RuntimeError):
    pass


def _log_route_stage(
    request_id: str,
    stage: str,
    started_at: float,
    *,
    status: str = "ok",
    route_id: str | None = None,
    deadline: float | None = None,
    **fields: Any,
) -> None:
    """Record route processing stage without request coordinates or credentials."""
    duration_ms = round((time.perf_counter() - started_at) * 1000, 2)
    remaining_ms = (
        None if deadline is None
        else round((deadline - asyncio.get_running_loop().time()) * 1000, 2)
    )
    event = {
        "request_id": request_id,
        "route_id": route_id,
        "stage": stage,
        "duration_ms": duration_ms,
        "outcome": status,
        "deadline_remaining_ms": remaining_ms,
        **fields,
    }
    try:
        emit_route_event(event)
    except Exception:
        _ROUTE_LOGGER.debug("Route event emission failed", exc_info=True)


async def _run_bounded_route_work(
    function,
    *args,
    timeout_seconds: float | None = None,
    **kwargs,
):
    """Run synchronous graph/geometry/model work without an unbounded queue."""
    if not _ROUTE_SYNC_SLOTS.acquire(blocking=False):
        raise _RouteWorkerCapacityError("Route scoring worker capacity is full.")
    try:
        future = _ROUTE_SYNC_EXECUTOR.submit(function, *args, **kwargs)
    except BaseException:
        _ROUTE_SYNC_SLOTS.release()
        raise
    future.add_done_callback(lambda _future: _ROUTE_SYNC_SLOTS.release())
    try:
        if timeout_seconds is None:
            return await asyncio.wrap_future(future)
        async with asyncio.timeout(max(0.001, timeout_seconds)):
            return await asyncio.wrap_future(future)
    except TimeoutError as exc:
        # The worker retains its slot until the actual thread finishes.
        raise _RouteWorkerTimeoutError(
            f"{getattr(function, '__name__', 'route work')} exceeded its time budget."
        ) from exc


def _build_and_predict_route_roads(
    raw_osm: dict[str, Any],
    geometry: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    """Build per-road training vectors and aggregate predictions off the ASGI loop."""
    road_feature_data = build_route_road_feature_vectors(raw_osm, geometry)
    road_predictions = [
        predict_safety(
            road["features"],
            feature_semantics=road_feature_data["feature_semantics"],
        )
        for road in road_feature_data["roads"]
    ]
    aggregate_prediction = aggregate_road_predictions(road_feature_data, road_predictions)
    return road_feature_data, road_predictions, aggregate_prediction


def _generate_offline_route_response(
    start_latitude: float,
    start_longitude: float,
    destination_latitude: float,
    destination_longitude: float,
    algorithm: str,
    k: int,
) -> dict[str, Any]:
    graph = load_offline_graph()
    return build_offline_route_response(
        graph,
        origin_latitude=start_latitude,
        origin_longitude=start_longitude,
        destination_latitude=destination_latitude,
        destination_longitude=destination_longitude,
        algorithm=algorithm,
        k=k,
    )


class Coordinates(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class RouteRequest(BaseModel):
    start: Coordinates
    destination: Coordinates
    start_name: str | None = Field(default=None, max_length=200)
    destination_name: str | None = Field(default=None, max_length=200)


@app.get("/api/health", tags=["health"])
def health_check() -> dict[str, str]:
    return {
        "status": "ok",
        "service": "safe-walk-ai-backend",
    }


@app.get("/api/routing/capabilities", tags=["routes"])
def routing_capabilities() -> dict[str, Any]:
    """Report capabilities from configured local assets, without inventing readiness."""
    graph_path = configured_graph_path()
    offline = {
        "available": False,
        "graph_path": str(graph_path),
        "reason": "The configured offline GraphML graph is missing or invalid.",
        "node_count": None,
        "edge_count": None,
    }
    try:
        graph = load_offline_graph()
        offline.update({
            "available": True,
            "reason": None,
            "node_count": graph.number_of_nodes(),
            "edge_count": graph.number_of_edges(),
            "provenance": graph.graph.get("safewalk_graph_provenance"),
            "pedestrian_filter": graph.graph.get("safewalk_pedestrian_filter"),
        })
    except OfflineGraphUnavailable as exc:
        offline["reason"] = str(exc)

    return {
        "online": {"available": True, "provider": "OpenRouteService"},
        "offline": offline,
        "algorithms": {
            "yen": {"implemented": True, "requires_offline_graph": True, "path_semantics": "loopless_paths"},
            "mps1999": {"implemented": True, "requires_offline_graph": True, "path_semantics": "unconstrained_walks"},
        },
        "local_context_database": {
            "asset_present": configured_database_path().is_file(),
            "database_path": str(configured_database_path()),
            "validation": "not_checked_by_capability_probe; validated on route lookup",
            "role": "route enrichment only; not a routing graph",
        },
        "infrastructure_scoring": {
            "online": "configured_when_OSM_data_and_model_are_available",
            "offline": "per_road_length_weighted_scoring_when_full_local_context_and_route_geometry_coverage_are_validated",
        },
        "contextual_live_monitoring": {"available": False, "reason": "No verified authorised camera registry or live adapter is configured."},
    }


@app.get("/api/search", tags=["search"])
async def search_places_endpoint(
    q: str = Query(
        min_length=1,
        max_length=200,
        description="Place name or address to search for",
    ),
) -> dict[str, Any]:

    try:
        places = await search_places(q)

    except ORSError as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc),
        ) from exc

    return {
        "status": "ok",
        "query": q,
        "results": places,
    }




@app.get("/api/nearby", tags=["search"])
async def nearby_places_endpoint(
    latitude: float = Query(ge=-90, le=90),
    longitude: float = Query(ge=-180, le=180),
    radius_m: int = Query(default=1500, ge=250, le=5000),
    limit: int = Query(default=100, ge=1, le=200),
    category: str | None = Query(
        default=None,
        pattern="^(police|hospital|pharmacy|transport)$",
        description="Optional assistance category filter.",
    ),
) -> dict[str, Any]:
    """Search nearby OSM places, optionally filtered for pedestrian assistance."""
    try:
        places = await asyncio.wait_for(
            search_nearby_places(
                latitude=latitude,
                longitude=longitude,
                radius_m=radius_m,
                limit=limit,
                category=category,
            ),
            timeout=18.0,
        )
    except asyncio.TimeoutError as exc:
        raise HTTPException(
            status_code=504,
            detail="Nearby place search timed out. Try a smaller radius.",
        ) from exc
    except OSMError as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc),
        ) from exc

    return {
        "status": "ok",
        "results": places,
        "count": len(places),
        "radius_m": radius_m,
        "center": {"latitude": latitude, "longitude": longitude},
        "source": "openstreetmap_overpass",
    }

@app.get("/api/reverse", tags=["search"])
async def reverse_geocode_endpoint(
    latitude: float = Query(ge=-90, le=90),
    longitude: float = Query(ge=-180, le=180),
) -> dict[str, Any]:

    try:
        place = await reverse_geocode(
            latitude=latitude,
            longitude=longitude,
        )

    except ORSError as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc),
        ) from exc

    return {
        "status": "ok",
        "result": place,
    }


@app.post("/api/routes", tags=["routes"])
async def get_routes(
    request: RouteRequest,
    response: Response,
    mode: Literal["online", "offline"] = Query(default="online"),
    algorithm: Literal["yen", "mps1999", "both"] = Query(default="both"),
    k: int = Query(default=3, ge=1, le=6),
) -> dict[str, Any]:

    request_started = time.perf_counter()
    request_id = uuid.uuid4().hex
    response.headers["X-Request-ID"] = request_id
    _log_route_stage(request_id, "request_started", request_started, status="started")

    if (
        request.start.latitude == request.destination.latitude
        and request.start.longitude == request.destination.longitude
    ):
        raise HTTPException(
            status_code=400,
            detail="Start and destination cannot be the same.",
        )

    if mode == "offline":
        try:
            offline_started = time.perf_counter()
            offline_result = await _run_bounded_route_work(
                _generate_offline_route_response,
                request.start.latitude,
                request.start.longitude,
                request.destination.latitude,
                request.destination.longitude,
                algorithm,
                k,
                timeout_seconds=15.0,
            )
            _log_route_stage(
                request_id,
                "offline_graph_routing",
                offline_started,
                route_count=len(offline_result.get("routes", [])),
                algorithm=algorithm,
            )
            offline_deadline = asyncio.get_running_loop().time() + ROUTE_ENRICHMENT_BUDGET_SECONDS
            # Offline context lookup is strictly local. Missing or partial
            # coverage never triggers Overpass or silently assigns zero values.
            for offline_route in offline_result.get("routes", []):
                try:
                    context_started = time.perf_counter()
                    local_context = await _run_bounded_route_work(
                        query_local_osm_context,
                        offline_route["geometry"],
                        timeout_seconds=min(
                            5.0,
                            max(0.01, offline_deadline - asyncio.get_running_loop().time()),
                        ),
                    )
                    _log_route_stage(
                        request_id,
                        "offline_local_context",
                        context_started,
                        route_id=offline_route["route_id"],
                        coverage_status=local_context["coverage_status"],
                        element_count=local_context["returned_element_count"],
                        deadline=offline_deadline,
                    )
                    offline_route["osm_data_source"] = "local_sqlite"
                    offline_route["local_context"] = {
                        "status": local_context["status"],
                        "coverage_status": local_context["coverage_status"],
                        "complete_coverage": local_context["complete_coverage"],
                        "coverage_by_category": local_context["coverage_by_category"],
                        "returned_element_count": local_context["returned_element_count"],
                        "provenance": local_context["provenance"],
                    }
                    if not local_context["complete_coverage"]:
                        offline_route["osm_status"] = "incomplete"
                        offline_route["infrastructure_suitability"] = {
                            "status": "insufficient_data",
                            "reason": (
                                "Local context coverage is incomplete; scoring was withheld. "
                                "Offline mode does not request live OSM data."
                            ),
                            "score": None,
                        }
                    else:
                        try:
                            road_feature_data, road_predictions, aggregate_prediction = (
                                await _run_bounded_route_work(
                                    _build_and_predict_route_roads,
                                    local_context["overpass_data"],
                                    offline_route["geometry"],
                                    timeout_seconds=max(
                                        0.01,
                                        offline_deadline - asyncio.get_running_loop().time(),
                                    ),
                                )
                            )
                            per_road_predictions = [
                                {
                                    "osm_id": road["osm_id"],
                                    "road_type": road["road_type"],
                                    "matched_route_length_m": round(road["route_length_m"], 2),
                                    "safety_score": prediction["safety_score"],
                                    "safety_class": prediction["safety_class"],
                                    "confidence": prediction["confidence"],
                                }
                                for road, prediction in zip(
                                    road_feature_data["roads"],
                                    road_predictions,
                                )
                            ]
                            offline_route["osm_status"] = "ok"
                            offline_route["osm_features"] = {
                                "feature_semantics": road_feature_data["feature_semantics"],
                                "ml_features": road_feature_data["route_features"],
                                "safety_prediction": aggregate_prediction,
                                "feature_contract": {
                                    "route_length_m": round(road_feature_data["route_length_m"], 2),
                                    "matched_route_length_m": round(road_feature_data["matched_route_length_m"], 2),
                                    "coverage_fraction": road_feature_data["coverage_fraction"],
                                    "matched_road_count": len(road_feature_data["roads"]),
                                    "aggregation": "route_length_weighted_per_road_probabilities",
                                },
                                "per_road_predictions": per_road_predictions,
                                "explanation": {
                                    "positive_reasons": [
                                        f"{len(road_feature_data['roads'])} supported road segment(s) matched to full route geometry",
                                        "Model probabilities aggregated by matched route length",
                                    ],
                                    "caution_reasons": [
                                        "Model labels are heuristic pseudo labels, not ground-truth safety observations",
                                        "Local OSM snapshot freshness must be verified separately",
                                    ],
                                },
                            }
                            offline_route["infrastructure_suitability"] = {
                                "status": "available",
                                "label": aggregate_prediction["score_label"],
                                "score": aggregate_prediction["safety_score"],
                                "prediction": aggregate_prediction,
                                "feature_semantics": road_feature_data["feature_semantics"],
                            }
                        except (
                            FeatureSemanticsError,
                            FeatureValidationError,
                            ValueError,
                            _RouteWorkerTimeoutError,
                            _RouteWorkerCapacityError,
                        ) as score_error:
                            offline_route["osm_status"] = "insufficient_data"
                            offline_route["infrastructure_suitability"] = {
                                "status": "insufficient_data",
                                "reason": str(score_error),
                                "score": None,
                            }
                except (
                    LocalOSMContextError,
                    ValueError,
                    asyncio.TimeoutError,
                    _RouteWorkerTimeoutError,
                    _RouteWorkerCapacityError,
                ) as context_error:
                    offline_route["osm_data_source"] = "unavailable"
                    offline_route["local_context"] = {
                        "status": "unavailable",
                        "coverage_status": "unknown",
                        "complete_coverage": False,
                        "reason": str(context_error),
                    }
            offline_result["request_id"] = request_id
            _log_route_stage(
                request_id,
                "request_completed",
                request_started,
                status="ok",
                routing_mode="offline",
                route_count=len(offline_result.get("routes", [])),
            )
            return offline_result
        except OfflineGraphUnavailable as exc:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "offline_graph_unavailable",
                    "message": (
                        "Yen/MPS offline routing code is integrated, but a validated "
                        f"local GraphML walking graph is unavailable: {exc}"
                    ),
                    "routing_mode": "offline",
                    "requested_algorithm": algorithm,
                    "available_modes": ["online"],
                    "required_asset": "data/offline/bengaluru_walk.graphml",
                    "configuration": "SAFEWALK_GRAPH_PATH",
                },
            ) from exc
        except EndpointOutsideGraph as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "endpoint_outside_local_graph_coverage",
                    "message": str(exc),
                    "max_snap_distance_m": 500,
                },
            ) from exc
        except (ValueError, RouteAlgorithmError) as exc:
            raise HTTPException(
                status_code=400,
                detail={"code": "invalid_offline_route_request", "message": str(exc)},
            ) from exc
        except OfflineRoutingError as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": "offline_route_unavailable", "message": str(exc)},
            ) from exc
        except (_RouteWorkerTimeoutError, _RouteWorkerCapacityError) as exc:
            raise HTTPException(
                status_code=503,
                detail={"code": "offline_worker_unavailable", "message": str(exc)},
            ) from exc

    # ---------------------------------------------------------
    # GET ORS ROUTES
    # ---------------------------------------------------------

        # ---------------------------------------------------------
    # GET ORS ROUTES
    # ---------------------------------------------------------

    destination_latitude = request.destination.latitude
    destination_longitude = request.destination.longitude

    destination_adjusted = False
    resolved_destination = None

    try:
        # First try the exact destination selected by the user.
        ors_data = await get_walking_routes(
            start_latitude=request.start.latitude,
            start_longitude=request.start.longitude,
            destination_latitude=destination_latitude,
            destination_longitude=destination_longitude,
        )

    except ORSError as original_ors_error:

        # ---------------------------------------------------------
        # DESTINATION FALLBACK
        # ---------------------------------------------------------
        # If ORS cannot route directly to the selected destination,
        # search nearby OSM walkable ways/nodes and try them one by one.

        try:
            candidates = await find_destination_candidates(
                latitude=request.destination.latitude,
                longitude=request.destination.longitude,
            )

        except DestinationResolverError as resolver_error:
            raise HTTPException(
                status_code=502,
                detail={
                    "message": (
                        "The selected destination is not directly "
                        "walkable/routable, and nearby OSM access "
                        "points could not be found."
                    ),
                    "original_error": str(original_ors_error),
                    "resolver_error": str(resolver_error),
                },
            ) from resolver_error

        ors_data = None
        last_ors_error = original_ors_error

        # Try nearby candidates until ORS accepts one.
        for candidate in candidates:
            try:
                candidate_ors_data = await get_walking_routes(
                    start_latitude=request.start.latitude,
                    start_longitude=request.start.longitude,
                    destination_latitude=candidate["latitude"],
                    destination_longitude=candidate["longitude"],
                )

                # Successful candidate found.
                ors_data = candidate_ors_data
                destination_latitude = candidate["latitude"]
                destination_longitude = candidate["longitude"]
                destination_adjusted = True
                resolved_destination = candidate

                print("\n=== DESTINATION RESOLVED ===")
                print(
                    f"Requested: {request.destination.latitude}, "
                    f"{request.destination.longitude}"
                )
                print(
                    f"Resolved: {destination_latitude}, "
                    f"{destination_longitude}"
                )
                print(f"Source: {candidate.get('source')}")
                print(f"Distance: {candidate.get('distance')} m")
                break

            except ORSError as candidate_error:
                last_ors_error = candidate_error
                continue

        if ors_data is None:
            raise HTTPException(
                status_code=502,
                detail={
                    "message": (
                        "The selected destination is not directly "
                        "walkable/routable, and no nearby walkable "
                        "access point could be routed to."
                    ),
                    "original_error": str(original_ors_error),
                    "last_candidate_error": str(last_ors_error),
                    "candidate_count": len(candidates),
                },
            ) from last_ors_error

    features = ors_data.get("features", [])

    if not features:
        raise HTTPException(
            status_code=404,
            detail="ORS returned no walking route.",
        )

    routes = []
    enrichment_deadline = (
        asyncio.get_running_loop().time() + ROUTE_ENRICHMENT_BUDGET_SECONDS
    )

    # =========================================================
    # PROCESS EACH ROUTE
    # =========================================================

    for index, feature in enumerate(features):

        properties = feature.get("properties", {})
        summary = properties.get("summary", {})
        geometry = feature.get("geometry")

        if not geometry:
            raise HTTPException(
                status_code=502,
                detail=f"Route {index + 1} has no geometry.",
            )

        try:

            # -------------------------------------------------
            # OSM
            # -------------------------------------------------

            route_stage_started = time.perf_counter()
            local_context_metadata = None
            raw_osm = None
            # Prefer the local context index only when every required category
            # fully covers the route corridor. Never mix partial local rows
            # into live OSM results.
            database_path = configured_database_path()
            if database_path.is_file():
                try:
                    local_context = await _run_bounded_route_work(
                        query_local_osm_context,
                        geometry,
                        timeout_seconds=min(
                            5.0,
                            max(
                                0.01,
                                enrichment_deadline - asyncio.get_running_loop().time(),
                            ),
                        ),
                    )
                    _log_route_stage(
                        request_id,
                        "online_local_context",
                        route_stage_started,
                        route_id=f"route_{index + 1}",
                        coverage_status=local_context["coverage_status"],
                        complete_coverage=local_context["complete_coverage"],
                        element_count=local_context["returned_element_count"],
                        deadline=enrichment_deadline,
                    )
                    local_context_metadata = {
                        "status": local_context["coverage_status"],
                        "complete_coverage": local_context["complete_coverage"],
                        "coverage_by_category": local_context["coverage_by_category"],
                        "returned_element_count": local_context["returned_element_count"],
                        "provenance": local_context["provenance"],
                    }
                    if local_context["complete_coverage"]:
                        raw_osm = local_context["overpass_data"]
                        osm_data_source = "local_sqlite"
                    else:
                        osm_data_source = "openstreetmap_overpass"
                except (
                    LocalOSMContextError,
                    ValueError,
                    asyncio.TimeoutError,
                    _RouteWorkerTimeoutError,
                    _RouteWorkerCapacityError,
                ) as local_error:
                    local_context_metadata = {
                        "status": "unavailable",
                        "complete_coverage": False,
                        "reason": str(local_error),
                    }
                    osm_data_source = "openstreetmap_overpass"
            else:
                osm_data_source = "openstreetmap_overpass"

            if raw_osm is None:
                overpass_started = time.perf_counter()
                async with asyncio.timeout_at(enrichment_deadline):
                    raw_osm = await query_route_features(geometry=geometry)
                _log_route_stage(
                    request_id,
                    "online_overpass_enrichment",
                    overpass_started,
                    route_id=f"route_{index + 1}",
                    element_count=len(raw_osm.get("elements", [])),
                    deadline=enrichment_deadline,
                )

            osm_features = extract_route_features(raw_osm)

            # -------------------------------------------------
            # ROAD TYPES
            # -------------------------------------------------

            # Use original highway tag values so route-time scores
            # follow the same encoding used when training the model.
            road_type_score = weighted_tag_score(
                osm_features.get("road_type_value_distribution"),
                ROAD_TYPE_SCORES,
                default=0.5,
                unknown_score=0.5,
            )

            # -------------------------------------------------
            # CROSSINGS
            # -------------------------------------------------

            crossing_count = (
                osm_features.get("crossing_count")
                or 0
            )

            osm_counts = osm_features.get("osm_counts", {})
            road_count = int(
                osm_features.get(
                    "feature_way_count",
                    osm_counts.get("road_ways", 0)
                    + osm_counts.get("pedestrian_ways", 0),
                )
                or 0
            )

            if road_count > 0:

                crossing_density = min(
                    crossing_count / road_count,
                    1.0,
                )

            else:

                crossing_density = 0.0

            # -------------------------------------------------
            # WIDTH
            # -------------------------------------------------

            width = osm_features.get(
                "road_width_mean_m"
            )

            width_distribution = osm_features.get(
                "width_score_distribution"
            )
            if width_distribution:
                width_score = weighted_score_distribution(
                    width_distribution,
                    score_width_value,
                    default=0.5,
                )
            else:
                width_score = score_width_m(width)

            # -------------------------------------------------
            # SIDEWALK
            # -------------------------------------------------

            sidewalk_coverage = osm_features.get(
                "sidewalk_coverage"
            )
            pedestrian_path_coverage = osm_features.get(
                "pedestrian_path_coverage"
            )

            if sidewalk_coverage is None:
                sidewalk_score = 0.5
            else:
                sidewalk_score = sidewalk_coverage

            # Route-level means of the same per-road binary features
            # used during model training.
            sidewalk_known = float(
                osm_features.get(
                    "sidewalk_known_fraction",
                    1.0 if sidewalk_coverage is not None else 0.0,
                )
            )
            sidewalk_positive = float(
                osm_features.get(
                    "sidewalk_positive_fraction",
                    1.0 if sidewalk_score >= 0.8 else 0.0,
                )
            )

            # -------------------------------------------------
            # PEDESTRIAN PATH
            # -------------------------------------------------

            foot_access_score = weighted_tag_score(
                osm_features.get("foot_access_distribution"),
                FOOT_ACCESS_SCORES,
                default=0.5,
                unknown_score=0.5,
            )

            # -------------------------------------------------
            # REAL OSM LIGHTING
            # -------------------------------------------------

            street_lamp_count = (
                osm_features.get(
                    "street_lamp_count",
                    0,
                )
                or 0
            )

            lit_feature_count = (
                osm_features.get(
                    "lit_feature_count",
                    0,
                )
                or 0
            )

            if road_count > 0:

                lamp_density = min(
                    street_lamp_count / road_count,
                    1.0,
                )

                lit_feature_density = min(
                    lit_feature_count / road_count,
                    1.0,
                )

            else:

                lamp_density = 0.0
                lit_feature_density = 0.0

            explicit_lit_score = weighted_tag_score(
                osm_features.get("lit_value_distribution"),
                EXPLICIT_LIT_SCORES,
                default=0.5,
                unknown_score=0.5,
            )

            # -------------------------------------------------
            # REAL OSM SURFACE
            # -------------------------------------------------

            surface_score = weighted_surface_score(
                osm_features.get("surface_distribution"),
                default=0.5,
            )

            # -------------------------------------------------
            # DERIVED FEATURES
            # -------------------------------------------------

            pedestrian_infrastructure_score = (
                0.45 * road_type_score
                + 0.25 * foot_access_score
                + 0.20 * surface_score
                + 0.10 * width_score
            )

            lighting_score = (
                0.55 * lamp_density
                + 0.30 * lit_feature_density
                + 0.15 * explicit_lit_score
            )

            # -------------------------------------------------
            # ML FEATURES
            # -------------------------------------------------

            # -------------------------------------------------
            # PER-ROAD TRAINING-SEMANTICS ML PIPELINE
            # -------------------------------------------------
            # The Random Forest was trained on one row per road. Build those
            # same vectors from matched full OSM way geometries, then aggregate
            # the model probabilities by the length each road contributes to
            # this route. Do not score route-level averages as if they were
            # training rows.
            scoring_started = time.perf_counter()
            road_feature_data, road_predictions, safety_prediction = (
                await _run_bounded_route_work(
                    _build_and_predict_route_roads,
                    raw_osm,
                    geometry,
                    timeout_seconds=max(
                        0.01,
                        enrichment_deadline - asyncio.get_running_loop().time(),
                    ),
                )
            )
            _log_route_stage(
                request_id,
                "online_route_scoring",
                scoring_started,
                route_id=f"route_{index + 1}",
                matched_road_count=len(road_feature_data["roads"]),
                coverage_fraction=road_feature_data["coverage_fraction"],
                deadline=enrichment_deadline,
            )
            ml_features = road_feature_data["route_features"]
            per_road_predictions = [
                {
                    "osm_id": road["osm_id"],
                    "road_type": road["road_type"],
                    "matched_route_length_m": round(road["route_length_m"], 2),
                    "safety_score": prediction["safety_score"],
                    "safety_class": prediction["safety_class"],
                    "confidence": prediction["confidence"],
                }
                for road, prediction in zip(
                    road_feature_data["roads"],
                    road_predictions,
                )
            ]
            print("\n=== LENGTH-WEIGHTED PER-ROAD ML FEATURES ===")
            print(json.dumps({
                "feature_semantics": road_feature_data["feature_semantics"],
                "route_length_m": road_feature_data["route_length_m"],
                "coverage_fraction": road_feature_data["coverage_fraction"],
                "matched_road_count": len(road_feature_data["roads"]),
                "route_features": ml_features,
            }, indent=2))

            # -------------------------------------------------
            # EXPLAINABILITY
            # -------------------------------------------------

            positive_reasons = []
            caution_reasons = []

            # Surface
            if surface_score >= 0.8:

                positive_reasons.append(
                    "Good mapped road surface conditions"
                )

            elif surface_score < 0.5:

                caution_reasons.append(
                    "Some less suitable surface types are mapped"
                )

            # Lighting
            if street_lamp_count > 0:

                positive_reasons.append(
                    f"{street_lamp_count} mapped street lamp(s)"
                )

            elif lit_feature_count > 0:

                positive_reasons.append(
                    "Mapped lighting information is available"
                )

            else:

                caution_reasons.append(
                    "No mapped street lamps were found"
                )

            # Sidewalk
            if sidewalk_known:

                if sidewalk_positive:

                    positive_reasons.append(
                        "Mapped sidewalk coverage is good"
                    )

                elif sidewalk_score < 0.5:

                    caution_reasons.append(
                        "Limited mapped sidewalk coverage"
                    )

            else:

                caution_reasons.append(
                    "Sidewalk information is unavailable in OSM"
                )

            # Pedestrian infrastructure
            if pedestrian_path_coverage is None:

                caution_reasons.append(
                    "Dedicated pedestrian-path information is unavailable in OSM"
                )

            elif pedestrian_path_coverage > 0:

                positive_reasons.append(
                    "Dedicated pedestrian infrastructure is mapped along the route"
                )

            else:

                caution_reasons.append(
                    "No dedicated pedestrian paths are mapped along this route"
                )

            # Crossings
            if crossing_count > 0:

                positive_reasons.append(
                    f"{crossing_count} mapped crossing feature(s)"
                )

            else:

                caution_reasons.append(
                    "No mapped crossings detected along this route"
                )

            # Road type
            if road_type_score >= 0.8:

                positive_reasons.append(
                    "Route uses pedestrian-friendly road types"
                )

            elif road_type_score < 0.5:

                caution_reasons.append(
                    "Route contains less pedestrian-friendly road types"
                )

            # Data availability
            if width is None:

                caution_reasons.append(
                    "Road width information is unavailable"
                )

            # -------------------------------------------------
            # FALLBACK REASONS
            # -------------------------------------------------

            if not positive_reasons:

                positive_reasons.append(
                    "No strong positive OSM indicators were detected"
                )

            if not caution_reasons:

                caution_reasons.append(
                    "No major OSM data limitations detected"
                )


            # -------------------------------------------------
            # ATTACH ML + EXPLANATION DATA
            # -------------------------------------------------

            osm_features["ml_features"] = ml_features
            osm_features["safety_prediction"] = safety_prediction
            osm_features["feature_contract"] = {
                "feature_semantics": road_feature_data["feature_semantics"],
                "route_length_m": round(road_feature_data["route_length_m"], 2),
                "matched_route_length_m": round(road_feature_data["matched_route_length_m"], 2),
                "coverage_fraction": road_feature_data["coverage_fraction"],
                "matched_road_count": len(road_feature_data["roads"]),
                "aggregation": "route_length_weighted_per_road_probabilities",
            }
            osm_features["per_road_predictions"] = per_road_predictions

            osm_features["explanation"] = {
                "positive_reasons": positive_reasons,
                "caution_reasons": caution_reasons,
            }

            osm_status = "ok"

        except (FeatureSemanticsError, FeatureValidationError) as exc:
            # Keep mapped route context when available, but withhold the model
            # score if any route segment lacks supported, fully matched road data.
            if osm_features is None:
                osm_features = {}
            osm_features["scoring_status"] = "insufficient_data"
            osm_features["scoring_error"] = str(exc)
            osm_status = "insufficient_data"
            osm_error_message = str(exc)

        except (
            _RouteWorkerTimeoutError,
            _RouteWorkerCapacityError,
            TimeoutError,
        ) as exc:
            if osm_features is None:
                osm_features = {}
            osm_features["scoring_status"] = "unavailable"
            osm_features["scoring_error"] = str(exc)
            osm_status = "unavailable"
            osm_error_message = str(exc)

        except OSMError as exc:
            raw_osm = None
            osm_features = None
            osm_status = "unavailable"
            osm_error_message = str(exc)

        route = {
            "route_id": f"route_{index + 1}",
            "distance_m": summary.get("distance"),
            "duration_s": summary.get("duration"),
            "geometry": geometry,
            "segments": properties.get(
                "segments",
                [],
            ),
            "osm_status": osm_status,
            "osm_data_source": osm_data_source,
            "osm_context_coverage": local_context_metadata,
            "osm_features": osm_features,
        }

        if osm_status in {"unavailable", "insufficient_data"}:
            route["osm_error"] = (
                osm_error_message
                or "OpenStreetMap feature data was temporarily unavailable."
            )

        routes.append(route)

    # =========================================================
    # ROUTE RANKING
    # =========================================================

    available_routes = [
        route
        for route in routes
        if route.get("osm_status") == "ok"
        and route.get("osm_features")
        and route["osm_features"].get("safety_prediction")
    ]

    if available_routes:

        distances = [
            float(route.get("distance_m") or 0)
            for route in available_routes
        ]

        min_distance = min(distances)
        max_distance = max(distances)

        for route in available_routes:

            safety_prediction = (
                route["osm_features"]
                ["safety_prediction"]
            )

            safety_score = float(
                safety_prediction.get(
                    "safety_score",
                    50.0,
                )
            )

            distance = float(
                route.get("distance_m") or 0
            )

            # -------------------------------------------------
            # Distance efficiency
            # -------------------------------------------------

            if max_distance == min_distance:

                distance_efficiency = 1.0

            else:

                distance_efficiency = (
                    max_distance - distance
                ) / (
                    max_distance - min_distance
                )

            distance_score = (
                distance_efficiency * 100
            )

            # -------------------------------------------------
            # Final route score
            # -------------------------------------------------

            final_route_score = (
                0.80 * safety_score
                + 0.20 * distance_score
            )

            route["distance_efficiency"] = round(
                distance_efficiency,
                4,
            )

            route["route_score"] = round(
                final_route_score,
                2,
            )

        # -----------------------------------------------------
        # Sort routes
        # -----------------------------------------------------

        available_routes.sort(
            key=lambda route: route["route_score"],
            reverse=True,
        )

        # -----------------------------------------------------
        # Assign ranks
        # -----------------------------------------------------

        for rank, route in enumerate(
            available_routes,
            start=1,
        ):

            route["rank"] = rank

        # -----------------------------------------------------
        # Unavailable OSM routes go last
        # -----------------------------------------------------

        unavailable_routes = [
            route
            for route in routes
            if route not in available_routes
        ]

        routes = (
            available_routes
            + unavailable_routes
        )

    # =========================================================
    # RECOMMENDED ROUTE
    # =========================================================

    recommended_route = None

    if routes:

        for route in routes:

            if route.get("rank") == 1:

                recommended_route = route
                break

    # =========================================================
    # RECOMMENDATION SUMMARY
    # =========================================================

    recommendation = None

    if recommended_route:

        recommended_osm = (
            recommended_route.get(
                "osm_features"
            )
            or {}
        )

        recommended_prediction = (
            recommended_osm.get(
                "safety_prediction"
            )
            or {}
        )

        recommendation = {
            "title": "Recommended route by infrastructure suitability and distance",

            "route_id": recommended_route[
                "route_id"
            ],

            "safety_score": recommended_prediction.get(
                "safety_score"
            ),

            "route_score": recommended_route.get(
                "route_score"
            ),

            "distance_m": recommended_route.get(
                "distance_m"
            ),

            "reason": (
                "This route has the highest composite score "
                "from mapped pedestrian-infrastructure suitability "
                "indicators and relative distance. This is not a "
                "guarantee of real-world safety."
            ),

            "score_label": recommended_prediction.get(
                "score_label",
                "Infrastructure suitability index",
            ),

            "score_semantics": recommended_prediction.get(
                "score_semantics",
                "pseudo_label_infrastructure_suitability",
            ),

            "ground_truth_validated": recommended_prediction.get(
                "ground_truth_validated",
                False,
            ),

            "ranking_method": {
                "infrastructure_suitability_weight": 0.80,
                "relative_distance_weight": 0.20,
            },

            "explanation": (
                recommended_osm.get(
                    "explanation",
                    {}
                )
            ),
        }

    # =========================================================
    # FINAL RESPONSE
    # =========================================================

    response_payload = {
    "status": "ok",
    "profile": "foot-walking",
    "routing_mode": "online",
    "routing_algorithm": "ors_alternatives",
    "origin": {
        "requested_name": request.start_name,
        "requested": {
            "latitude": request.start.latitude,
            "longitude": request.start.longitude,
        },
        "resolved": {
            "latitude": request.start.latitude,
            "longitude": request.start.longitude,
        },
        "snap_distance_m": 0.0,
        "adjusted": False,
        "warning": None,
    },
    "destination_name": request.destination_name,
    "route_count": len(routes),

    "destination": {
        "requested": {
            "latitude": request.destination.latitude,
            "longitude": request.destination.longitude,
        },
        "resolved": (
            {
                "latitude": destination_latitude,
                "longitude": destination_longitude,
            }
            if destination_adjusted
            else None
        ),
        "adjusted": destination_adjusted,
        "adjustment_reason": (
            "Original destination was not directly routable. "
            "A nearby walkable OSM access point was used."
            if destination_adjusted
            else None
        ),
    },

    "recommended_route_id": (
        recommended_route["route_id"]
        if recommended_route
        else None
    ),

    "recommendation": recommendation,

    "routes": routes,
    "request_id": request_id,
}
    _log_route_stage(
        request_id,
        "request_completed",
        request_started,
        status="ok",
        routing_mode="online",
        route_count=len(routes),
        scored_route_count=sum(1 for route in routes if route.get("osm_status") == "ok"),
    )
    return response_payload


# Contextual camera/video routes are intentionally unavailable until an
# authorised source registry and source adapter are configured. These
# endpoints return explicit "no evidence" states rather than fabricated
# camera coverage or sample activity.
@app.post("/api/context/routes/{route_id}/assessment", tags=["context"])
async def contextual_route_assessment(route_id: str) -> dict[str, Any]:
    return {
        "route_id": route_id,
        "status": "unavailable",
        "assessment_type": "camera_coverage_and_recent_activity",
        "camera_coverage": {
            "status": "not_configured",
            "verified_camera_count": 0,
            "route_camera_count": 0,
            "covered_segment_count": 0,
            "total_segment_count": 0,
            "covered_segments": [],
            "uncovered_segments": [],
            "camera_locations": [],
            "segments": [],
        },
        "monitoring": {
            "status": "unavailable",
            "session_id": None,
            "can_start": False,
            "reason": "No verified, authorised camera registry and live source adapter are configured.",
        },
        "activity_by_camera": [],
        "warnings": [{
            "segment_id": None,
            "segment_index": None,
            "codes": ["camera_registry_not_configured", "no_live_camera_evidence"],
        }],
        "evidence_freshness": "unavailable",
        "data_sufficiency": "insufficient",
        "route_context_confidence": None,
        "safety_score": None,
    }


@app.post("/api/context/routes/{route_id}/monitoring", tags=["context"])
async def start_contextual_route_monitoring(route_id: str) -> dict[str, Any]:
    raise HTTPException(
        status_code=409,
        detail={
            "code": "authorised_camera_source_unavailable",
            "message": "Route monitoring cannot start because no verified authorised camera source is configured.",
            "route_id": route_id,
        },
    )


@app.get("/api/context/monitoring/{session_id}", tags=["context"])
async def get_contextual_monitoring_session(session_id: str) -> dict[str, Any]:
    raise HTTPException(
        status_code=404,
        detail={"code": "monitoring_session_not_found", "message": "No live monitoring session exists.", "session_id": session_id},
    )


@app.post("/api/context/monitoring/{session_id}/stop", tags=["context"])
async def stop_contextual_monitoring_session(session_id: str) -> dict[str, Any]:
    raise HTTPException(
        status_code=404,
        detail={"code": "monitoring_session_not_found", "message": "No live monitoring session exists.", "session_id": session_id},
    )


def _demo_unavailable_config() -> dict[str, Any]:
    return {
        "mode": "TEST/DEMO",
        "demo_id": "local_clip_demo",
        "label": "Local TEST/DEMO video analysis",
        "available": False,
        "status": "not_configured",
        "sample_id": "",
        "source_attribution": "",
        "license": "",
        "license_url": "",
        "source_page": "",
        "disclaimer": "No local demo clip, model weights or configured detector are available in this repository environment.",
        "route_id": "synthetic_demo_route",
        "route_label": "Synthetic demonstration route (not a real route)",
        "interval_seconds": 5,
        "frame_stride": 5,
        "unavailable_reason": "The allowlisted demo clip and compatible YOLO/ByteTrack model assets have not been configured.",
    }


@app.get("/api/context/demo/config", tags=["context"])
async def get_context_demo_config() -> dict[str, Any]:
    return _demo_unavailable_config()


@app.post("/api/context/demo/monitoring", tags=["context"])
async def start_context_demo_monitoring() -> dict[str, Any]:
    raise HTTPException(
        status_code=409,
        detail={
            "code": "local_demo_source_unavailable",
            "message": "TEST/DEMO processing cannot start because no allowlisted local clip and compatible detector weights are configured.",
            "demo": _demo_unavailable_config(),
        },
    )


@app.get("/api/context/demo/monitoring/{session_id}", tags=["context"])
async def get_context_demo_session(session_id: str) -> dict[str, Any]:
    raise HTTPException(
        status_code=404,
        detail={"code": "demo_session_not_found", "message": "No TEST/DEMO session exists.", "session_id": session_id},
    )


@app.post("/api/context/demo/monitoring/{session_id}/stop", tags=["context"])
async def stop_context_demo_session(session_id: str) -> dict[str, Any]:
    raise HTTPException(
        status_code=404,
        detail={"code": "demo_session_not_found", "message": "No TEST/DEMO session exists.", "session_id": session_id},
    )
