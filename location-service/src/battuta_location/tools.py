"""MCP tool definitions and dispatch for battuta-location."""

import json
from pathlib import Path

from mcp import types

from .config import LocationError
from .export import FORMATS, write_export
from .geo import distance_m, maps_search_url
from .google import MAX_RADIUS_M, Google
from .overpass import ROUTE_TYPES, Overpass, length_m, member_ways, nearest_point
from .route import MAX_STOPS_PER_DAY, MODES, chunk, order_stops
from .route import directions_url as day_directions_url
from .store import Store, new_item

ATTRIBUTION = ["Map data © Google"]
TRAIL_ATTRIBUTION = ["Map data © Google", "Trail data © OpenStreetMap contributors (ODbL)"]
DEFAULT_RADIUS_M = 10_000
MAX_LIMIT = 20
MAX_QUERY_CHARS = 200
INT_BOUNDS = {"radius_m": (1, MAX_RADIUS_M), "limit": (1, MAX_LIMIT), "min_reviews": (0, 10**9),
              "per_day_max": (1, MAX_STOPS_PER_DAY)}


def _schema(properties: dict, required=()) -> dict:
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


TOOLS = [
    types.Tool(name="location_find", description=(
        "Find places of interest, or one trail (query hiking or running), near an origin. Returns map_id, items "
        "and a maps_url for the query. Origin: {lat,lng}, {address} or {place}; omit it for no fixed start (trails "
        "need one). Use exclude with earlier item_ids for another result."),
        inputSchema=_schema({
            "kind": {"type": "string", "enum": ["places", "trail"]},
            "query": {"type": "string", "minLength": 1, "maxLength": MAX_QUERY_CHARS},
            "origin": {"type": "object", "additionalProperties": False, "properties": {
                "lat": {"type": "number"}, "lng": {"type": "number"},
                "address": {"type": "string"}, "place": {"type": "string"}}},
            "radius_m": {"type": "integer", "minimum": 1, "maximum": MAX_RADIUS_M, "default": DEFAULT_RADIUS_M},
            "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": 10},
            "min_rating": {"type": "number", "minimum": 0, "maximum": 5},
            "min_reviews": {"type": "integer", "minimum": 0},
            "open_now": {"type": "boolean", "default": False},
            "exclude": {"type": "array", "items": {"type": "string"}},
        }, ["kind", "query"])),
    types.Tool(name="location_route", description=(
        "Order stops into days, nearest first. Stops are item_ids from an earlier result or {query} entries. "
        "Returns map_id, days (stops, directions_url) and a summary. Use per_day_max 1-9."),
        inputSchema=_schema({
            "stops": {"type": "array", "minItems": 1, "maxItems": 50, "items": {"anyOf": [
                {"type": "string"},
                {"type": "object", "properties": {"query": {"type": "string", "minLength": 1}},
                 "required": ["query"], "additionalProperties": False}]}},
            "origin": {"type": "object", "additionalProperties": False, "properties": {
                "lat": {"type": "number"}, "lng": {"type": "number"},
                "address": {"type": "string"}, "place": {"type": "string"}}},
            "mode": {"type": "string", "enum": list(MODES), "default": "walking"},
            "per_day_max": {"type": "integer", "minimum": 1, "maximum": 9, "default": 9},
        }, ["stops"])),
    types.Tool(name="location_export", description=(
        "Write a map as a KML or CSV file for the owner to import into Google My Maps. Returns the file path only; "
        "never read or paste the file. Trails export as kml only."),
        inputSchema=_schema({
            "map_id": {"type": "string", "minLength": 1},
            "format": {"type": "string", "enum": list(FORMATS)},
        }, ["map_id", "format"])),
]


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _need_google(google: Google | None) -> Google:
    if google is None:
        raise LocationError("missing_server_key", "GOOGLE_MAP_SERVER_API_KEY is not set")
    return google


async def resolve_origin(origin, google: Google | None) -> tuple[float, float] | None:
    if origin is None:
        return None
    if not isinstance(origin, dict):
        raise LocationError("invalid_input", "origin must be an object")
    if set(origin) == {"lat", "lng"}:
        lat, lng = origin["lat"], origin["lng"]
        if not (_number(lat) and _number(lng) and -90 <= lat <= 90 and -180 <= lng <= 180):
            raise LocationError("invalid_input", "origin coordinates are out of range")
        return float(lat), float(lng)
    if set(origin) == {"address"} and isinstance(origin["address"], str):
        return await _need_google(google).geocode(origin["address"])
    if set(origin) == {"place"} and isinstance(origin["place"], str):
        found = await _need_google(google).search_text(origin["place"], center=None, radius_m=MAX_RADIUS_M, limit=1,
                                         open_now=False, min_rating=None)
        if not found:
            raise LocationError("origin_not_found", "could not find that place")
        location = found[0]["location"]
        return location["latitude"], location["longitude"]
    raise LocationError("invalid_input", "origin takes lat and lng, address, or place")


def _need_overpass(overpass: Overpass | None) -> Overpass:
    if overpass is None:
        raise LocationError("upstream_error", "trail search is not available")
    return overpass


def _query(arguments: dict) -> str:
    query = arguments.get("query")
    if not isinstance(query, str) or not 0 < len(query) <= MAX_QUERY_CHARS:
        raise LocationError("invalid_input", f"query must be 1-{MAX_QUERY_CHARS} characters")
    return query


async def find_places(arguments: dict, google: Google | None, store: Store) -> dict:
    query = _query(arguments)
    origin = await resolve_origin(arguments.get("origin"), google)
    results = await _need_google(google).search_text(
        query, center=origin, radius_m=int(arguments.get("radius_m", DEFAULT_RADIUS_M)),
        limit=int(arguments.get("limit", 10)), open_now=bool(arguments.get("open_now", False)),
        min_rating=arguments.get("min_rating"))
    excluded = {item.source_id for item in store.items(list(arguments.get("exclude", [])))}
    min_reviews = int(arguments.get("min_reviews", 0))
    kept = [place for place in results
            if place.get("userRatingCount", 0) >= min_reviews and place.get("id") not in excluded]

    pairs = []
    for place in kept:
        location = place["location"]
        name = place.get("displayName", {}).get("text", "")
        item = new_item(place["id"], name, place.get("shortFormattedAddress", ""),
                        location["latitude"], location["longitude"])
        pairs.append((place, item))
    items = [item for _, item in pairs]
    # Google place coordinates may be cached for 30 days only, so the page keeps names and links, never coordinates.
    map_id = store.save_map("places", {
        "items": [{"item_id": item.item_id, "name": item.name, "verification": "verified",
                   "maps_url": maps_search_url(item.name, item.source_id)} for item in items],
        "attribution": ATTRIBUTION,
    }, items)
    return {
        "map_id": map_id,
        "items": [{
            "item_id": item.item_id, "name": item.name, "short_address": item.address,
            "rating": place.get("rating"), "reviews": place.get("userRatingCount"),
            "distance_m": distance_m(origin, (item.lat, item.lng)) if origin else None,
            "maps_url": maps_search_url(item.name, item.source_id),
        } for place, item in pairs],
        "maps_url": maps_search_url(query),
        "attribution": ATTRIBUTION,
        "warnings": [],
    }


async def find_trail(arguments: dict, google: Google | None, overpass: Overpass, store: Store) -> dict:
    activity = _query(arguments)
    if activity not in ROUTE_TYPES:
        raise LocationError("invalid_input", "a trail query is hiking or running")
    origin = await resolve_origin(arguments.get("origin"), google)
    if origin is None:
        raise LocationError("invalid_input", "a trail needs an origin: a pin, an address or a place")
    radius = int(arguments.get("radius_m", DEFAULT_RADIUS_M))
    excluded = {item.source_id for item in store.items(list(arguments.get("exclude", [])))}
    warnings = []
    best = await _nearest_trail(overpass, origin, radius, activity, excluded)
    widened = min(2 * radius, MAX_RADIUS_M)
    if best is None and widened > radius:
        warnings.append(f"no trail within {radius / 1000:g} km; widened to {widened / 1000:g} km")
        best = await _nearest_trail(overpass, origin, widened, activity, excluded)

    items, lines, name = [], [], ""
    if best is not None:
        relation, _, point = best
        name = relation.get("tags", {}).get("name", "Unnamed trail")
        item = new_item(f"relation/{relation['id']}", name, "", point[0], point[1])
        items.append(item)
        lines = [[[lat, lng] for lat, lng in way] for way in member_ways(relation)]
    map_items = [{"item_id": item.item_id, "name": item.name, "lat": item.lat, "lng": item.lng,
                  "verification": "unverified", "maps_url": maps_search_url(f"{item.lat},{item.lng}")}
                 for item in items]
    map_id = store.save_map("trail", {"name": name, "lines": lines, "items": map_items,
                                      "attribution": TRAIL_ATTRIBUTION}, items)
    return {
        "map_id": map_id,
        "items": [{
            "item_id": item.item_id, "name": item.name, "length_m": length_m(best[0]), "distance_m": best[1],
            "maps_url": maps_search_url(f"{item.lat},{item.lng}"),
        } for item in items],
        "maps_url": maps_search_url(activity),
        "attribution": TRAIL_ATTRIBUTION,
        "warnings": warnings,
    }


async def _nearest_trail(overpass: Overpass, origin, radius: int, activity: str, excluded: set[str]):
    best = None
    for relation in await overpass.routes(origin, radius, activity):
        if f"relation/{relation['id']}" in excluded:
            continue
        nearest = nearest_point(relation, origin)
        if nearest is not None and (best is None or nearest[0] < best[1]):
            best = (relation, nearest[0], nearest[1])
    return best


async def route_stops(arguments: dict, google: Google | None, store: Store) -> dict:
    mode = arguments.get("mode", "walking")
    if mode not in MODES:
        raise LocationError("invalid_input", f"mode must be one of {', '.join(MODES)}")
    origin = await resolve_origin(arguments.get("origin"), google)
    raw = arguments.get("stops")
    if not isinstance(raw, list) or not raw:
        raise LocationError("invalid_input", "stops must be a non-empty list")
    known_ids = [entry for entry in raw if isinstance(entry, str)]
    found = {stop.item_id: stop for stop in store.items(known_ids)}
    stops, new_items = [], []
    for entry in raw:
        if isinstance(entry, str):
            if entry not in found:
                raise LocationError("invalid_input", f"unknown item_id {entry}; run the search again")
            stop = found[entry]
            if stop.source_id.startswith("relation/"):
                raise LocationError("invalid_input", "a trail cannot be a routine stop")
        elif isinstance(entry, dict) and set(entry) == {"query"} and isinstance(entry["query"], str):
            places = await _need_google(google).search_text(entry["query"], center=origin, radius_m=DEFAULT_RADIUS_M,
                                                            limit=1, open_now=False, min_rating=None)
            if not places:
                raise LocationError("invalid_input", f"no place found for stop query {entry['query']!r}")
            place = places[0]
            location = place["location"]
            stop = new_item(place["id"], place.get("displayName", {}).get("text", ""),
                            place.get("shortFormattedAddress", ""), location["latitude"], location["longitude"])
            new_items.append(stop)
        else:
            raise LocationError("invalid_input", "each stop is an item_id or {query}")
        stops.append(stop)
    ordered = order_stops(origin, stops)
    days = chunk(ordered, int(arguments.get("per_day_max", 9)))
    order = {stop.item_id: n for n, stop in enumerate(ordered, start=1)}
    day_links = [day_directions_url(day, mode) for day in days]
    map_id = store.save_map("route", {
        "items": [{"item_id": s.item_id, "name": s.name, "verification": "verified", "order": order[s.item_id],
                   "maps_url": maps_search_url(s.name, s.source_id)} for s in ordered],
        "days": [{"item_ids": [s.item_id for s in day], "directions_url": link} for day, link in zip(days, day_links, strict=True)],
        "attribution": ATTRIBUTION,
    }, new_items)
    return {
        "map_id": map_id,
        "days": [{"day": n, "stops": [{"item_id": s.item_id, "name": s.name} for s in day], "directions_url": link}
                 for n, (day, link) in enumerate(zip(days, day_links, strict=True), start=1)],
        "summary": {"stops": len(ordered), "days": len(days)},
    }


def _check_arguments(arguments: dict) -> None:
    """The server does not validate against the schema, so bounds are checked here, before any upstream call."""
    for key, (low, high) in INT_BOUNDS.items():
        value = arguments.get(key)
        if key in arguments and not (isinstance(value, int) and not isinstance(value, bool) and low <= value <= high):
            raise LocationError("invalid_input", f"{key} must be a whole number from {low} to {high}")
    exclude = arguments.get("exclude")
    if "exclude" in arguments and not (isinstance(exclude, list) and all(isinstance(x, str) for x in exclude)):
        raise LocationError("invalid_input", "exclude must be a list of item_ids")


async def dispatch(name: str, arguments: dict, *, google: Google | None, store: Store,
                   overpass: Overpass | None = None, export_dir: Path | None = None) -> list[types.TextContent]:
    _check_arguments(arguments)
    if name == "location_route":
        data = await route_stops(arguments, google, store)
    elif name == "location_export":
        if export_dir is None:
            raise LocationError("invalid_input", "exports are not configured")
        map_id = arguments.get("map_id")
        if not isinstance(map_id, str) or not map_id:
            raise LocationError("invalid_input", "map_id is required")
        data = {"path": str(write_export(map_id, arguments.get("format"), store, export_dir))}
    elif name != "location_find":
        raise LocationError("invalid_input", f"unknown tool {name}")
    elif arguments.get("kind") == "places":
        data = await find_places(arguments, google, store)
    elif arguments.get("kind") == "trail":
        data = await find_trail(arguments, google, _need_overpass(overpass), store)
    else:
        raise LocationError("invalid_input", "kind must be places or trail")
    return [types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))]
