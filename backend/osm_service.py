from __future__ import annotations

from typing import Any, Iterable
import hashlib
import json
import time

import httpx


OVERPASS_URL = "https://overpass-api.de/api/interpreter"

DEFAULT_BUFFER_METERS = 40.0
MAX_ROUTE_POINTS = 25

ROUTE_FEATURE_CACHE_TTL_SECONDS = 60.0
ROUTE_FEATURE_CACHE_MAX_ENTRIES = 128
_ROUTE_FEATURE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
OVERPASS_FALLBACK_URL = "https://overpass.kumi.systems/api/interpreter"


class OSMError(Exception):
    """Raised when the Overpass API cannot provide OSM data."""


def _simplify_route_coordinates(
    coordinates: list[list[float]],
    max_points: int = MAX_ROUTE_POINTS,
) -> list[list[float]]:
    if len(coordinates) <= max_points:
        return coordinates

    step = (len(coordinates) - 1) / (max_points - 1)

    simplified = []

    for index in range(max_points):
        source_index = round(index * step)
        simplified.append(coordinates[source_index])

    return simplified


def _build_linestring_query_points(
    geometry: dict[str, Any],
) -> str:

    coordinates = geometry.get("coordinates")

    if not isinstance(coordinates, list):
        raise OSMError(
            "Route geometry does not contain coordinates."
        )

    usable_coordinates: list[list[float]] = []

    for coordinate in coordinates:

        if (
            isinstance(coordinate, list)
            and len(coordinate) >= 2
        ):

            longitude = coordinate[0]
            latitude = coordinate[1]

            if (
                isinstance(longitude, (int, float))
                and isinstance(latitude, (int, float))
            ):

                usable_coordinates.append(
                    [
                        float(longitude),
                        float(latitude),
                    ]
                )

    if len(usable_coordinates) < 2:
        raise OSMError(
            "Route geometry contains insufficient coordinates."
        )

    usable_coordinates = _simplify_route_coordinates(
        usable_coordinates
    )

    # Overpass around-linestring expects:
    # latitude,longitude
    points = []

    for longitude, latitude in usable_coordinates:

        points.append(
            f"{latitude:.7f},{longitude:.7f}"
        )

    return ",".join(points)


def _build_overpass_query(
    geometry: dict[str, Any],
    buffer_meters: float,
) -> str:

    line_points = _build_linestring_query_points(
        geometry
    )

    return f"""
[out:json][timeout:60];

(
  /* All highway ways near the route */
  way["highway"]
    (around:{buffer_meters},{line_points});

  /* Crossing nodes */
  node["highway"="crossing"]
    (around:{buffer_meters},{line_points});

  /* Dedicated crossing ways */
  way["highway"="footway"]["footway"="crossing"]
    (around:{buffer_meters},{line_points});

  /* Pedestrian infrastructure */
  way["highway"="path"]
    (around:{buffer_meters},{line_points});

  way["highway"="pedestrian"]
    (around:{buffer_meters},{line_points});

  way["highway"="footway"]
    (around:{buffer_meters},{line_points});

  /* Street lamps */
  node["highway"="street_lamp"]
    (around:{buffer_meters},{line_points});

  /* Explicitly lit features */
  way["highway"]["lit"]
    (around:{buffer_meters},{line_points});

  /* Named establishments and public-facing places near this route */
  nwr["amenity"]
    (around:{buffer_meters},{line_points});
  nwr["healthcare"]
    (around:{buffer_meters},{line_points});
  nwr["shop"]
    (around:{buffer_meters},{line_points});
  nwr["tourism"]
    (around:{buffer_meters},{line_points});
  nwr["leisure"]
    (around:{buffer_meters},{line_points});
);

/* IMPORTANT:
   geom gives us the complete geometry of each way.
   This lets us inspect actual OSM connectivity. */
out body geom;
"""


async def query_route_features(
    geometry: dict[str, Any],
    buffer_meters: float = DEFAULT_BUFFER_METERS,
) -> dict[str, Any]:
    """Fetch route-adjacent OSM features with bounded providers and caching."""
    if not isinstance(buffer_meters, (int, float)) or not (5 <= buffer_meters <= 200):
        raise OSMError("Route feature buffer must be between 5 and 200 metres.")

    cache_payload = json.dumps(
        {"geometry": geometry, "buffer_meters": float(buffer_meters)},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    cache_key = hashlib.sha256(cache_payload.encode("utf-8")).hexdigest()
    cached = _ROUTE_FEATURE_CACHE.get(cache_key)
    now = time.monotonic()
    if cached and now - cached[0] < ROUTE_FEATURE_CACHE_TTL_SECONDS:
        return {
            **cached[1],
            "elements": [dict(element) for element in cached[1].get("elements", [])],
            "cached": True,
        }

    query = _build_overpass_query(
        geometry=geometry,
        buffer_meters=buffer_meters,
    )
    query = query.replace("[timeout:60]", "[timeout:15]")

    headers = {
        "User-Agent": (
            "SafeWalkAI/0.2 "
            "(student pedestrian route recommendation project)"
        ),
        "Accept": "application/json",
    }
    last_error: Exception | None = None

    for endpoint in (OVERPASS_URL, OVERPASS_FALLBACK_URL):
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(18.0, connect=4.0),
                limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
            ) as client:
                response = await client.post(
                    endpoint,
                    data={"data": query},
                    headers=headers,
                )
                response.raise_for_status()
                data = response.json()

            if not isinstance(data, dict):
                raise OSMError("Overpass returned an invalid route-feature response.")

            elements = data.get("elements")
            if not isinstance(elements, list):
                raise OSMError(
                    "Overpass returned an unexpected route-feature response structure."
                )

            result = {
                "element_count": len(elements),
                "elements": elements,
                "source": endpoint,
                "buffer_meters": float(buffer_meters),
                "cached": False,
            }
            if len(_ROUTE_FEATURE_CACHE) >= ROUTE_FEATURE_CACHE_MAX_ENTRIES:
                oldest_key = min(
                    _ROUTE_FEATURE_CACHE,
                    key=lambda key: _ROUTE_FEATURE_CACHE[key][0],
                )
                _ROUTE_FEATURE_CACHE.pop(oldest_key, None)
            _ROUTE_FEATURE_CACHE[cache_key] = (
                time.monotonic(),
                result,
            )
            return result

        except (httpx.HTTPError, ValueError, OSMError) as exc:
            last_error = exc

    raise OSMError(
        f"Could not retrieve route features from Overpass providers: {last_error}"
    ) from last_error


def _string_to_float(
    value: Any,
) -> float | None:

    if isinstance(value, (int, float)):
        return float(value)

    if isinstance(value, str):

        try:

            return float(
                value.strip().split()[0]
            )

        except (ValueError, IndexError):

            return None

    return None


def _is_truthy_osm_value(
    value: Any,
) -> bool:

    if value is None:
        return False

    value_text = str(value).strip().lower()

    return value_text not in {
        "",
        "no",
        "none",
        "false",
        "0",
    }


def _classify_road_type(
    highway: str | None,
) -> str:

    if not highway:
        return "unknown"

    major_roads = {
        "motorway",
        "motorway_link",
        "trunk",
        "trunk_link",
        "primary",
        "primary_link",
    }

    secondary_roads = {
        "secondary",
        "secondary_link",
        "tertiary",
        "tertiary_link",
    }

    local_roads = {
        "residential",
        "living_street",
        "unclassified",
        "service",
    }

    pedestrian_types = {
        "footway",
        "path",
        "pedestrian",
        "steps",
        "crossing",
        "corridor",
    }

    if highway in major_roads:
        return "major"

    if highway in secondary_roads:
        return "secondary"

    if highway in local_roads:
        return "local"

    if highway in pedestrian_types:
        return "pedestrian"

    return "other"


def _extract_establishment_distribution(
    elements: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    """Count unique named OSM establishments by one primary tag family."""
    precedence = ("amenity", "healthcare", "shop", "tourism", "leisure")
    seen: set[tuple[str, int]] = set()
    by_category: dict[str, dict[str, int]] = {}

    for element in elements:
        if not isinstance(element, dict):
            continue
        element_type = element.get("type")
        element_id = element.get("id")
        if not isinstance(element_type, str) or not isinstance(element_id, int):
            continue
        identity = (element_type, element_id)
        if identity in seen:
            continue
        tags = element.get("tags")
        if not isinstance(tags, dict):
            continue
        name = tags.get("name") or tags.get("name:en") or tags.get("int_name")
        if not isinstance(name, str) or not name.strip():
            continue

        primary_key = next(
            (key for key in precedence if isinstance(tags.get(key), str) and tags[key].strip()),
            None,
        )
        if primary_key is None:
            continue

        seen.add(identity)
        tag_value = tags[primary_key].strip().lower()
        category_counts = by_category.setdefault(primary_key, {})
        category_counts[tag_value] = category_counts.get(tag_value, 0) + 1

    total = sum(sum(values.values()) for values in by_category.values())
    return {
        "status": "available" if total else "no_named_features_mapped",
        "count": total,
        "by_category": by_category,
        "counting_rule": "unique_named_osm_element_primary_tag",
        "interpretation": (
            "Mapped named places in the route corridor; not proof of opening hours, "
            "occupancy, pedestrian activity or safety."
        ),
    }


def extract_route_features(
    overpass_data: dict[str, Any],
) -> dict[str, Any]:

    elements = overpass_data.get(
        "elements",
        [],
    )

    road_ways = []
    pedestrian_ways = []
    feature_ways = []
    crossing_nodes = []
    crossing_ways = []

    street_lamps = []
    lit_features = []

    road_widths: list[float] = []

    road_types: dict[str, int] = {}
    road_type_values: dict[str, int] = {}
    lit_value_distribution: dict[str, int] = {}
    width_score_distribution: dict[str, int] = {}

    surface_types: dict[str, int] = {}
    foot_access_types: dict[str, int] = {}

    sidewalk_yes = 0
    sidewalk_separate = 0
    sidewalk_no = 0
    sidewalk_unknown = 0
    sidewalk_known_count = 0
    sidewalk_training_positive_count = 0

    # ---------------------------------------------------------
    # PROCESS OSM ELEMENTS
    # ---------------------------------------------------------

    for element in elements:

        tags = element.get(
            "tags",
            {}
        )

        if not isinstance(tags, dict):
            continue

        highway = tags.get("highway")

        # A training row represents a named highway way. Keep every
        # highway way (not crossings or lamp nodes), including values not
        # explicitly mapped by the encoder so they receive its unknown score.
        if (
            element.get("type") == "way"
            and isinstance(highway, str)
            and highway
            and highway not in {"crossing", "street_lamp"}
        ):
            if highway != "crossing":
                feature_ways.append(element)
                road_type_values[highway] = road_type_values.get(highway, 0) + 1

        # -----------------------------------------------------
        # STREET LAMPS
        # -----------------------------------------------------

        if highway == "street_lamp":

            street_lamps.append(element)

        # -----------------------------------------------------
        # EXPLICIT LIGHTING
        # -----------------------------------------------------

        if "lit" in tags:
            lit_features.append(element)

        # -----------------------------------------------------
        # PEDESTRIAN WAYS
        # -----------------------------------------------------

        if highway in {
            "footway",
            "path",
            "pedestrian",
        }:

            pedestrian_ways.append(element)

        # -----------------------------------------------------
        # CROSSINGS
        # -----------------------------------------------------

        if highway == "crossing":

            crossing_nodes.append(element)

        if (
            highway == "footway"
            and tags.get("footway") == "crossing"
        ):

            crossing_ways.append(element)

        # -----------------------------------------------------
        # ROAD WAYS
        # -----------------------------------------------------

        if highway in {
            "motorway",
            "motorway_link",
            "trunk",
            "trunk_link",
            "primary",
            "primary_link",
            "secondary",
            "secondary_link",
            "tertiary",
            "tertiary_link",
            "residential",
            "living_street",
            "unclassified",
            "service",
        }:

            road_ways.append(element)

            road_type = _classify_road_type(
                highway
            )

            road_types[road_type] = (
                road_types.get(
                    road_type,
                    0,
                )
                + 1
            )

            # -------------------------------------------------
            # WIDTH
            # -------------------------------------------------

            width = _string_to_float(
                tags.get("width")
            )

            if (
                width is not None
                and width > 0
            ):

                road_widths.append(width)


    # Aggregate model inputs over the same universe of highway ways
    # and count missing tags explicitly, matching the dataset's NaN encodings.
    for way in feature_ways:
        tags = way.get("tags") or {}

        surface = tags.get("surface")
        surface_key = (
            str(surface).strip().lower()
            if surface is not None and str(surface).strip()
            else "__missing__"
        )
        surface_types[surface_key] = surface_types.get(surface_key, 0) + 1

        foot_access = tags.get("foot")
        foot_key = (
            str(foot_access).strip().lower()
            if foot_access is not None and str(foot_access).strip()
            else "__missing__"
        )
        foot_access_types[foot_key] = foot_access_types.get(foot_key, 0) + 1

        lit_value = tags.get("lit")
        lit_key = (
            str(lit_value).strip().lower()
            if lit_value is not None and str(lit_value).strip()
            else "__missing__"
        )
        lit_value_distribution[lit_key] = lit_value_distribution.get(lit_key, 0) + 1

        width_value = tags.get("width")
        width_key = (
            str(width_value).strip().lower()
            if width_value is not None and str(width_value).strip()
            else "__missing__"
        )
        width_score_distribution[width_key] = (
            width_score_distribution.get(width_key, 0) + 1
        )

        sidewalk_value = tags.get("sidewalk")
        if sidewalk_value is not None and str(sidewalk_value).strip():
            sidewalk_known_count += 1
            normalized_sidewalk = str(sidewalk_value).strip().lower()

            if normalized_sidewalk in {"both", "left", "right", "yes", "raised"}:
                sidewalk_yes += 1
            elif normalized_sidewalk == "separate":
                sidewalk_separate += 1
            elif normalized_sidewalk == "no":
                sidewalk_no += 1

            # Exactly matches the training target feature's positive set.
            if normalized_sidewalk in {"both", "separate", "raised"}:
                sidewalk_training_positive_count += 1
        else:
            sidewalk_unknown += 1

    # =========================================================
    # CROSSINGS
    # =========================================================

    crossing_count = (
        len(crossing_nodes)
        + len(crossing_ways)
    )

    # =========================================================
    # SIDEWALK
    # =========================================================

    if sidewalk_known_count > 0:

        sidewalk_coverage = (
            sidewalk_yes
            + sidewalk_separate
        ) / sidewalk_known_count

    else:

        sidewalk_coverage = None

    # =========================================================
    # PEDESTRIAN PATH COVERAGE
    # =========================================================

    pedestrian_path_count = len(
        pedestrian_ways
    )

    if road_ways:

        pedestrian_path_coverage = (
            pedestrian_path_count
            / (
                pedestrian_path_count
                + len(road_ways)
            )
        )

    else:

        pedestrian_path_coverage = (
            1.0
            if pedestrian_path_count > 0
            else None
        )

    # =========================================================
    # INTERSECTIONS
    # =========================================================

    intersection_count = (
        _estimate_intersections(
            road_ways
        )
    )

    # =========================================================
    # WIDTH
    # =========================================================

    mean_width = (
        sum(road_widths)
        / len(road_widths)
        if road_widths
        else None
    )

    max_width = (
        max(road_widths)
        if road_widths
        else None
    )

    # =========================================================
    # RETURN FEATURES
    # =========================================================

    return {

        "sidewalk_coverage":
            sidewalk_coverage,

        "sidewalk_known_fraction":
            sidewalk_known_count / len(feature_ways) if feature_ways else 0.0,

        "sidewalk_positive_fraction":
            sidewalk_training_positive_count / len(feature_ways) if feature_ways else 0.0,

        "feature_way_count":
            len(feature_ways),

        "width_score_distribution":
            width_score_distribution,

        "pedestrian_path_coverage":
            pedestrian_path_coverage,

        "crossing_count":
            crossing_count,

        "road_type_distribution":
            road_types,

        "road_type_value_distribution":
            road_type_values,

        "lit_value_distribution":
            lit_value_distribution,

        "intersection_count":
            intersection_count,

        "road_width_mean_m":
            mean_width,

        "road_width_max_m":
            max_width,

        "street_lamp_count":
            len(street_lamps),

        "lit_feature_count":
            len(lit_features),

        "surface_distribution":
            surface_types,

        "foot_access_distribution":
            foot_access_types,

        "osm_counts": {

            "road_ways":
                len(road_ways),

            "pedestrian_ways":
                len(pedestrian_ways),

            "crossing_nodes":
                len(crossing_nodes),

            "crossing_ways":
                len(crossing_ways),

        },

        "sidewalk_data_quality": {

            "known":
                sidewalk_known_count,

            "unknown":
                sidewalk_unknown,

        },

        "establishment_distribution":
            _extract_establishment_distribution(elements),
    }


def _estimate_intersections(
    road_ways: Iterable[dict[str, Any]],
) -> int:

    """
    Estimate intersections using actual OSM way node
    connectivity.

    A node shared by three or more road ways is treated
    as an intersection.
    """

    node_usage: dict[int, int] = {}

    for way in road_ways:

        nodes = way.get(
            "nodes"
        )

        if not isinstance(
            nodes,
            list,
        ):

            continue

        for node_id in nodes:

            if isinstance(
                node_id,
                int,
            ):

                node_usage[node_id] = (
                    node_usage.get(
                        node_id,
                        0,
                    )
                    + 1
                )

    return sum(
        1
        for usage_count
        in node_usage.values()
        if usage_count >= 3
    )


# Nearby place search ---------------------------------------------------------

NEARBY_CACHE_TTL_SECONDS = 45.0
NEARBY_CACHE_MAX_ENTRIES = 128
_NEARBY_CACHE: dict[tuple[float, float, int, int, str | None], tuple[float, list[dict[str, Any]]]] = {}

NEARBY_POI_TAG_KEYS = (
    "amenity",
    "shop",
    "healthcare",
    "tourism",
    "railway",
    "highway",
    "public_transport",
    "leisure",
)

# Category-specific selectors for pedestrian assistance. Filtering is applied
# again after parsing provider responses so irrelevant features can never
# consume the result limit, even if an Overpass instance returns extra data.
NEARBY_ASSISTANCE_TAGS: dict[str, tuple[tuple[str, str], ...]] = {
    "police": (
        ("amenity", "police"),
    ),
    "hospital": (
        ("amenity", "hospital"),
        ("amenity", "clinic"),
        ("amenity", "doctors"),
        ("healthcare", "hospital"),
        ("healthcare", "clinic"),
        ("healthcare", "doctor"),
        ("healthcare", "health_centre"),
    ),
    "pharmacy": (
        ("amenity", "pharmacy"),
        ("healthcare", "pharmacy"),
    ),
    "transport": (
        ("amenity", "bus_station"),
        ("highway", "bus_stop"),
        ("public_transport", "station"),
        ("public_transport", "platform"),
        ("public_transport", "stop_position"),
        ("railway", "station"),
        ("railway", "halt"),
        ("railway", "tram_stop"),
        ("railway", "platform"),
        ("railway", "subway_entrance"),
    ),
}


def _classify_assistance_category(tags: dict[str, Any]) -> str | None:
    """Return the supported assistance category for an OSM tag set."""
    for category, selectors in NEARBY_ASSISTANCE_TAGS.items():
        if any(tags.get(key) == value for key, value in selectors):
            return category
    return None


def _haversine_distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    import math

    radius = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * radius * math.atan2(math.sqrt(a), math.sqrt(1 - a))


async def search_nearby_places(
    latitude: float,
    longitude: float,
    radius_m: int = 1500,
    limit: int = 100,
    category: str | None = None,
) -> list[dict[str, Any]]:
    """Return named nearby OSM places, optionally filtered to an assistance category.

    Supported assistance categories are police, hospital, pharmacy and transport.
    Category filtering occurs before sorting and applying the result limit.
    """
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise OSMError("Coordinates are outside valid latitude/longitude ranges.")
    if not (250 <= radius_m <= 5000):
        raise OSMError("Search radius must be between 250 and 5000 metres.")
    if not (1 <= limit <= 200):
        raise OSMError("Search limit must be between 1 and 200.")
    normalized_category = category.strip().lower() if isinstance(category, str) else None
    if category is not None and normalized_category not in NEARBY_ASSISTANCE_TAGS:
        supported = ", ".join(NEARBY_ASSISTANCE_TAGS)
        raise OSMError(f"Unsupported assistance category. Choose one of: {supported}.")

    cache_key = (
        round(latitude, 5),
        round(longitude, 5),
        radius_m,
        limit,
        normalized_category,
    )
    cached = _NEARBY_CACHE.get(cache_key)
    now = time.monotonic()
    if cached and now - cached[0] < NEARBY_CACHE_TTL_SECONDS:
        return [dict(item) for item in cached[1]]

    if normalized_category:
        category_selectors = NEARBY_ASSISTANCE_TAGS[normalized_category]
        # Do not require the primary "name" tag in the Overpass filter:
        # some mapped places have only name:en, which is handled below.
        selectors = [
            f'nwr["{key}"="{value}"](around:{radius_m},{latitude:.6f},{longitude:.6f});'
            for key, value in category_selectors
        ]
    else:
        selectors = [
            f'nwr["name"]["{key}"](around:{radius_m},{latitude:.6f},{longitude:.6f});'
            for key in NEARBY_POI_TAG_KEYS
        ]
    query = (
        "[out:json][timeout:12];\\n(\\n"
        + "\\n".join(selectors)
        + "\\n);\\nout center tags;"
    )
    headers = {
        "User-Agent": "SafeWalkAI/0.2 (student pedestrian routing project)",
        "Accept": "application/json",
    }
    endpoints = (
        OVERPASS_URL,
        "https://overpass.kumi.systems/api/interpreter",
    )
    last_error: Exception | None = None

    for endpoint in endpoints:
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(8.0, connect=3.0),
                limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
            ) as client:
                response = await client.post(
                    endpoint,
                    data={"data": query},
                    headers=headers,
                )
                response.raise_for_status()
                payload = response.json()

            if not isinstance(payload, dict):
                raise OSMError("Overpass returned an invalid nearby-search response.")
            elements = payload.get("elements")
            if not isinstance(elements, list):
                raise OSMError("Overpass returned an invalid nearby-search response.")

            results: list[dict[str, Any]] = []
            seen: set[tuple[str, int]] = set()
            for element in elements:
                if not isinstance(element, dict):
                    continue
                element_type = element.get("type")
                element_id = element.get("id")
                if not isinstance(element_type, str) or not isinstance(element_id, int):
                    continue
                identity = (element_type, element_id)
                if identity in seen:
                    continue
                seen.add(identity)

                tags = element.get("tags") or {}
                if not isinstance(tags, dict):
                    continue
                center = element.get("center") or {}
                try:
                    place_lat = float(element.get("lat", center.get("lat")))
                    place_lon = float(element.get("lon", center.get("lon")))
                except (TypeError, ValueError):
                    continue

                name = tags.get("name") or tags.get("name:en") or tags.get("brand")
                if not name:
                    continue

                category = next(
                    (key for key in NEARBY_POI_TAG_KEYS if tags.get(key) is not None),
                    None,
                )
                if category is None:
                    continue

                assistance_category = _classify_assistance_category(tags)
                if normalized_category and assistance_category != normalized_category:
                    continue

                distance_m = _haversine_distance_m(
                    latitude, longitude, place_lat, place_lon
                )
                results.append({
                    "place_name": str(name),
                    "latitude": place_lat,
                    "longitude": place_lon,
                    "distance_m": round(distance_m, 1),
                    "distance_km": round(distance_m / 1000, 3),
                    "category": category,
                    "type": str(tags[category]),
                    "assistance_category": assistance_category,
                    "tags": tags,
                    "osm_type": element_type,
                    "osm_id": element_id,
                    "source": "OpenStreetMap",
                })

            results.sort(key=lambda item: item["distance_m"])
            limited = results[:limit]
            if len(_NEARBY_CACHE) >= NEARBY_CACHE_MAX_ENTRIES:
                oldest_key = min(_NEARBY_CACHE, key=lambda key: _NEARBY_CACHE[key][0])
                _NEARBY_CACHE.pop(oldest_key, None)
            _NEARBY_CACHE[cache_key] = (time.monotonic(), limited)
            return [dict(item) for item in limited]

        except (httpx.HTTPError, ValueError, OSMError) as exc:
            last_error = exc

    raise OSMError(f"Nearby places provider is unavailable: {last_error}") from last_error
