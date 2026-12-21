"""Build training-semantics per-road vectors and aggregate by matched route length."""
from __future__ import annotations

from collections import defaultdict
import math
from typing import Any

from pyproj import CRS, Transformer
from shapely import wkb
from shapely.geometry import LineString, Point, shape
from shapely.ops import transform
from shapely.strtree import STRtree

from ml.feature_contract import (
    FEATURES,
    FEATURE_SEMANTICS,
    SUPPORTED_ROAD_TYPES,
    FeatureSemanticsError,
    FeatureValidationError,
    validate_per_road_features,
)
from ml.feature_scoring import (
    score_explicit_lit_value,
    score_foot_access_value,
    score_road_type_value,
    score_surface_value,
    score_width_value,
)

ROUTE_SAMPLE_INTERVAL_M = 2.0
ROUTE_ROAD_MATCH_RADIUS_M = 30.0
TRAINING_INFRASTRUCTURE_MATCH_RADIUS_DEG = 0.0015


def _route_line(geometry: dict[str, Any]) -> LineString:
    if not isinstance(geometry, dict) or geometry.get("type") != "LineString":
        raise FeatureSemanticsError("Route scoring requires a GeoJSON LineString.")
    coordinates = geometry.get("coordinates")
    if not isinstance(coordinates, list) or len(coordinates) < 2:
        raise FeatureSemanticsError("Route geometry has fewer than two coordinates.")
    try:
        line = LineString([(float(p[0]), float(p[1])) for p in coordinates])
    except (TypeError, ValueError, IndexError) as exc:
        raise FeatureSemanticsError("Route geometry contains invalid coordinates.") from exc
    if line.is_empty or not line.is_valid or line.length <= 0:
        raise FeatureSemanticsError("Route geometry is empty or invalid.")
    for lon, lat in line.coords:
        if not math.isfinite(lon) or not math.isfinite(lat) or not -180 <= lon <= 180 or not -90 <= lat <= 90:
            raise FeatureSemanticsError("Route geometry contains coordinates outside WGS84 bounds.")
    return line


def _metric_transformers(route: LineString):
    lon, lat = route.centroid.x, route.centroid.y
    zone = max(1, min(60, int((lon + 180) // 6) + 1))
    epsg = (32600 if lat >= 0 else 32700) + zone
    crs = CRS.from_epsg(epsg)
    return (
        Transformer.from_crs(CRS.from_epsg(4326), crs, always_xy=True).transform,
        Transformer.from_crs(crs, CRS.from_epsg(4326), always_xy=True).transform,
        epsg,
    )


def _geometry_from_element(element: dict[str, Any]):
    geojson = element.get("geometry_geojson")
    if isinstance(geojson, dict):
        try:
            geometry = shape(geojson)
            if not geometry.is_empty and geometry.is_valid:
                return geometry
        except Exception:
            pass

    geometry_type = str(element.get("geometry_type") or "").lower()
    raw = element.get("geometry")
    if not isinstance(raw, list) or len(raw) < 2:
        return None
    coords: list[tuple[float, float]] = []
    try:
        for item in raw:
            if isinstance(item, dict):
                coords.append((float(item["lon"]), float(item["lat"])))
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                coords.append((float(item[0]), float(item[1])))
            else:
                return None
    except (KeyError, TypeError, ValueError):
        return None

    try:
        if geometry_type in {"polygon", "multipolygon"}:
            if geometry_type == "polygon":
                return shape({"type": "Polygon", "coordinates": [coords]})
            return None
        return LineString(coords)
    except Exception:
        return None


def _feature_elements(raw_osm: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(raw_osm, dict):
        raise FeatureSemanticsError("OSM context must be an object.")
    elements = raw_osm.get("elements")
    if elements is None and isinstance(raw_osm.get("overpass_data"), dict):
        elements = raw_osm["overpass_data"].get("elements")
    if not isinstance(elements, list):
        raise FeatureSemanticsError("OSM context does not contain an elements list.")
    return [item for item in elements if isinstance(item, dict)]


def _node_point(element: dict[str, Any]):
    try:
        if element.get("lat") is not None and element.get("lon") is not None:
            point = Point(float(element["lon"]), float(element["lat"]))
            return point if point.is_valid else None
    except (TypeError, ValueError):
        pass
    geojson = element.get("geometry_geojson")
    if isinstance(geojson, dict):
        try:
            candidate = shape(geojson)
            if candidate.geom_type == "Point" and candidate.is_valid:
                return candidate
        except Exception:
            pass
    return None


def _infrastructure_point(element: dict[str, Any]):
    tags = element.get("tags") or {}
    element_type = str(element.get("type") or "").lower()
    source_category = str(element.get("source_category") or "").strip().lower()

    # Local SQLite rows carry an explicit collection category. Prefer it over
    # incidental tags on a road record (for example, lit=yes on a road way).
    local_category_map = {
        "crossings": "crossing",
        "street_lamps": "street_lamp",
        "lit_features": "lit_feature",
    }
    if source_category:
        if source_category not in local_category_map:
            # A local road row may itself have lit=yes; that is an explicit
            # road tag, not a separate lit-feature record.
            return None, None
        if element_type == "node":
            point = _node_point(element)
        else:
            geometry = _geometry_from_element(element)
            try:
                point = geometry.representative_point() if geometry is not None else None
            except Exception:
                point = None
        return local_category_map[source_category], point

    # Online Overpass responses do not necessarily include source_category;
    # preserve their existing tag-based interpretation.
    highway = tags.get("highway")
    if element_type == "node" and highway in {"crossing", "street_lamp"}:
        return highway, _node_point(element)
    if element_type == "way" and "lit" in tags:
        geometry = _geometry_from_element(element)
        if geometry is not None:
            try:
                return "lit_feature", geometry.representative_point()
            except Exception:
                return None, None
    return None, None


def _build_route_samples(route_metric: LineString):
    length = float(route_metric.length)
    if not math.isfinite(length) or length <= 0:
        raise FeatureSemanticsError("Projected route length is invalid.")
    sample_count = max(1, int(math.ceil(length / ROUTE_SAMPLE_INTERVAL_M)))
    samples: list[tuple[Point, float]] = []
    for index in range(sample_count):
        start = index * ROUTE_SAMPLE_INTERVAL_M
        weight = min(ROUTE_SAMPLE_INTERVAL_M, length - start)
        distance = min(length, start + weight / 2.0)
        samples.append((route_metric.interpolate(distance), weight))
    return samples, length


def _nearest_index(tree: STRtree, point: Point, geometries: list[Any]) -> tuple[int, float] | None:
    try:
        indices, distances = tree.query_nearest(
            point,
            all_matches=True,
            return_distance=True,
        )
    except TypeError:
        indices, distances = tree.query_nearest(point, return_distance=True)
    if len(indices) == 0:
        return None
    candidates = [
        (int(index), float(distance))
        for index, distance in zip(indices, distances)
        if math.isfinite(float(distance))
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[1], item[0]))
    return candidates[0]


def _feature_vector(tags: dict[str, Any], counts: dict[str, int]) -> dict[str, float]:
    road_type = tags.get("highway")
    crossing_density = min(max(int(counts.get("crossing", 0)), 0), 1)
    lamp_density = min(max(int(counts.get("street_lamp", 0)), 0), 1)
    lit_density = min(max(int(counts.get("lit_feature", 0)), 0), 1)
    sidewalk = tags.get("sidewalk")
    sidewalk_known = float(sidewalk is not None and str(sidewalk).strip() != "")
    sidewalk_positive = float(
        str(sidewalk or "").strip().lower() in {"both", "separate", "raised"}
    )
    road_type_score = score_road_type_value(road_type)
    foot_access_score = score_foot_access_value(tags.get("foot"))
    surface_score = score_surface_value(tags.get("surface"))
    width_score = score_width_value(tags.get("width"))
    explicit_lit_score = score_explicit_lit_value(tags.get("lit"))

    pedestrian_infrastructure_score = (
        0.45 * road_type_score
        + 0.25 * foot_access_score
        + 0.20 * surface_score
        + 0.10 * width_score
    )
    lighting_score = (
        0.55 * lamp_density
        + 0.30 * lit_density
        + 0.15 * explicit_lit_score
    )
    return validate_per_road_features({
        "road_type_score": road_type_score,
        "foot_access_score": foot_access_score,
        "surface_score": surface_score,
        "width_score": width_score,
        "sidewalk_known": sidewalk_known,
        "sidewalk_positive": sidewalk_positive,
        "explicit_lit_score": explicit_lit_score,
        "crossing_density": float(crossing_density),
        "lamp_density": float(lamp_density),
        "lit_feature_density": float(lit_density),
        "pedestrian_infrastructure_score": pedestrian_infrastructure_score,
        "crossing_score": float(crossing_density),
        "lighting_score": lighting_score,
    })


def build_route_road_feature_vectors(
    raw_osm: dict[str, Any],
    route_geometry: dict[str, Any],
    *,
    stage_observer=None,
) -> dict[str, Any]:
    """Map 2 m samples to unique roads within 30 m and construct training row vectors."""
    route = _route_line(route_geometry)
    to_metric, to_wgs84, epsg = _metric_transformers(route)
    route_metric = transform(to_metric, route)
    samples, route_length_m = _build_route_samples(route_metric)
    elements = _feature_elements(raw_osm)

    roads: list[dict[str, Any]] = []
    road_key_to_index: dict[tuple[str, str], int] = {}
    for element in elements:
        source_category = str(element.get("source_category") or "").strip().lower()
        if source_category and source_category != "roads":
            # Locally indexed crossing/lighting ways are context features,
            # not candidate road geometries for route-to-road matching.
            continue
        if str(element.get("type") or "").lower() != "way":
            continue
        tags = element.get("tags")
        if not isinstance(tags, dict) or not isinstance(tags.get("highway"), str):
            continue
        identifier = ("way", str(element.get("id", "")))
        if identifier in road_key_to_index:
            continue
        geometry_wgs84 = _geometry_from_element(element)
        if geometry_wgs84 is None:
            continue
        try:
            geometry_metric = transform(to_metric, geometry_wgs84)
        except Exception:
            continue
        if geometry_metric.is_empty or not geometry_metric.is_valid:
            continue
        road_key_to_index[identifier] = len(roads)
        roads.append({
            "osm_id": str(element.get("id", "")),
            "element_type": "way",
            "tags": dict(tags),
            "geometry_type": str(element.get("geometry_type") or geometry_wgs84.geom_type),
            "geometry": geometry_wgs84,
            "geometry_metric": geometry_metric,
            "sampled_route_length_m": 0.0,
            "sample_count": 0,
            "infrastructure_counts": {"crossing": 0, "street_lamp": 0, "lit_feature": 0},
        })

    if not roads:
        raise FeatureSemanticsError("No full-geometry OSM highway ways are available for route scoring.")

    if stage_observer:
        stage_observer({"stage": "feature_construction", "outcome": "started"})

    metric_geometries = [road["geometry_metric"] for road in roads]
    metric_tree = STRtree(metric_geometries)
    matched_length_m = 0.0
    for point, weight in samples:
        nearest = _nearest_index(metric_tree, point, metric_geometries)
        if nearest is None:
            raise FeatureSemanticsError("No road geometry matched part of the route.")
        index, distance_m = nearest
        if distance_m > ROUTE_ROAD_MATCH_RADIUS_M:
            raise FeatureSemanticsError(
                f"Route coverage gap: nearest road is {distance_m:.1f} m away; "
                f"the route match threshold is {ROUTE_ROAD_MATCH_RADIUS_M:.0f} m."
            )
        road = roads[index]
        highway = str(road["tags"].get("highway") or "").strip().lower()
        if highway not in SUPPORTED_ROAD_TYPES:
            raise FeatureSemanticsError(
                f"Road {road['osm_id']} uses unsupported training road type {highway!r}; "
                "route suitability is withheld rather than extrapolated."
            )
        road["sampled_route_length_m"] += weight
        road["sample_count"] += 1
        matched_length_m += weight

    if matched_length_m + 1e-6 < route_length_m:
        raise FeatureSemanticsError(
            f"Route geometry matching is incomplete ({matched_length_m:.1f}/{route_length_m:.1f} m)."
        )

    # Match crossing/lamp/lit points to nearest OSM road using the exact
    # degree threshold used by ml/build_dataset.py around Bengaluru.
    wgs_geometries = [road["geometry"] for road in roads]
    wgs_tree = STRtree(wgs_geometries)
    for element in elements:
        kind, point = _infrastructure_point(element)
        if kind is None or point is None or point.is_empty:
            continue
        nearest = _nearest_index(wgs_tree, point, wgs_geometries)
        if nearest is None:
            continue
        road_index, distance_deg = nearest
        if distance_deg <= TRAINING_INFRASTRUCTURE_MATCH_RADIUS_DEG:
            roads[road_index]["infrastructure_counts"][kind] += 1

    route_roads: list[dict[str, Any]] = []
    for road in roads:
        weight = float(road["sampled_route_length_m"])
        if weight <= 0:
            continue
        features = _feature_vector(road["tags"], road["infrastructure_counts"])
        route_roads.append({
            "osm_id": road["osm_id"],
            "element_type": road["element_type"],
            "road_type": road["tags"].get("highway"),
            "geometry_type": road["geometry_type"],
            "route_length_m": weight,
            "route_share": weight / route_length_m,
            "sample_count": road["sample_count"],
            "features": features,
            "observed_tags": {
                key: road["tags"].get(key)
                for key in ("highway", "foot", "surface", "width", "lit", "sidewalk")
            },
            "infrastructure_counts": dict(road["infrastructure_counts"]),
        })

    if not route_roads:
        raise FeatureSemanticsError("No supported road segment was matched to the route.")

    route_features = {
        feature: sum(road["features"][feature] * road["route_share"] for road in route_roads)
        for feature in FEATURES
    }
    if stage_observer:
        stage_observer({
            "stage": "feature_construction",
            "outcome": "success",
            "duration_ms": None,
        })
    return {
        "feature_semantics": FEATURE_SEMANTICS,
        "route_length_m": route_length_m,
        "matched_route_length_m": matched_length_m,
        "coverage_fraction": min(1.0, matched_length_m / route_length_m),
        "route_sample_interval_m": ROUTE_SAMPLE_INTERVAL_M,
        "route_match_radius_m": ROUTE_ROAD_MATCH_RADIUS_M,
        "infrastructure_match_radius_deg": TRAINING_INFRASTRUCTURE_MATCH_RADIUS_DEG,
        "metric_crs": f"EPSG:{epsg}",
        "roads": route_roads,
        "route_features": route_features,
    }


def aggregate_road_predictions(
    feature_data: dict[str, Any],
    predictions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Aggregate per-road probabilities and suitability by matched route length."""
    roads = feature_data.get("roads")
    if not isinstance(roads, list) or not roads:
        raise FeatureSemanticsError("Cannot aggregate an empty route road set.")
    if len(roads) != len(predictions):
        raise FeatureValidationError(
            f"Prediction count ({len(predictions)}) does not match matched road count ({len(roads)})."
        )

    total_weight = sum(float(road["route_length_m"]) for road in roads)
    if not math.isfinite(total_weight) or total_weight <= 0:
        raise FeatureSemanticsError("Matched route length is missing or invalid.")

    classes = sorted({
        key
        for prediction in predictions
        for key in (prediction.get("probabilities") or {})
    })
    if not classes:
        raise FeatureValidationError("Road model output contains no class probabilities.")

    weighted_probabilities = {label: 0.0 for label in classes}
    weighted_score = 0.0
    for road, prediction in zip(roads, predictions):
        weight = float(road["route_length_m"]) / total_weight
        probabilities = prediction.get("probabilities") or {}
        if any(label not in probabilities for label in classes):
            raise FeatureValidationError("Road predictions do not share the same class set.")
        for label in classes:
            value = float(probabilities[label])
            if not math.isfinite(value) or not 0.0 <= value <= 1.0:
                raise FeatureValidationError(f"Invalid class probability for {label!r}.")
            weighted_probabilities[label] += value * weight
        try:
            road_score = float(prediction["safety_score"])
        except (KeyError, TypeError, ValueError) as exc:
            raise FeatureValidationError("Road prediction has no numeric suitability score.") from exc
        if not math.isfinite(road_score) or not 0.0 <= road_score <= 100.0:
            raise FeatureValidationError("Road suitability score must be between 0 and 100.")
        weighted_score += road_score * weight

    # Normalize tiny floating point drift so consumers receive a probability distribution.
    probability_total = sum(weighted_probabilities.values())
    if probability_total <= 0:
        raise FeatureValidationError("Aggregated probability mass is zero.")
    weighted_probabilities = {
        key: value / probability_total for key, value in weighted_probabilities.items()
    }
    predicted_class = max(weighted_probabilities, key=weighted_probabilities.get)
    return {
        "safety_score": round(weighted_score, 2),
        "score_label": "Infrastructure suitability index",
        "score_semantics": "pseudo_label_infrastructure_suitability",
        "ground_truth_validated": False,
        "safety_class": predicted_class,
        "confidence": round(max(weighted_probabilities.values()), 4),
        "probabilities": weighted_probabilities,
        "aggregation": "route_length_weighted_per_road_probabilities",
        "matched_road_count": len(roads),
        "matched_route_length_m": round(total_weight, 2),
        "route_coverage_fraction": feature_data.get("coverage_fraction"),
    }
