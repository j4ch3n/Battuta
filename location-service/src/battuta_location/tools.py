"""MCP tool definitions and dispatch for battuta-location."""

import json

from mcp import types

from .config import LocationError
from .geo import distance_m, maps_search_url
from .google import MAX_RADIUS_M, Google
from .store import Store, new_item

ATTRIBUTION = ["Map data © Google"]
DEFAULT_RADIUS_M = 10_000
MAX_LIMIT = 20
MAX_QUERY_CHARS = 200


def _schema(properties: dict, required=()) -> dict:
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


TOOLS = [
    types.Tool(name="location_find", description=(
        "Find places of interest near an origin. Returns map_id, items (item_id, name, short_address, rating, "
        "reviews, distance_m, maps_url) and a maps_url for the query. Origin: {lat,lng}, {address} or {place}; "
        "omit it for no fixed start. Use exclude with earlier item_ids for another result."),
        inputSchema=_schema({
            "kind": {"type": "string", "enum": ["places"]},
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
]


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


async def resolve_origin(origin, google: Google) -> tuple[float, float] | None:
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
        return await google.geocode(origin["address"])
    if set(origin) == {"place"} and isinstance(origin["place"], str):
        found = await google.search_text(origin["place"], center=None, radius_m=MAX_RADIUS_M, limit=1,
                                         open_now=False, min_rating=None)
        if not found:
            raise LocationError("origin_not_found", "could not find that place")
        location = found[0]["location"]
        return location["latitude"], location["longitude"]
    raise LocationError("invalid_input", "origin takes lat and lng, address, or place")


def _query(arguments: dict) -> str:
    query = arguments.get("query")
    if not isinstance(query, str) or not 0 < len(query) <= MAX_QUERY_CHARS:
        raise LocationError("invalid_input", f"query must be 1-{MAX_QUERY_CHARS} characters")
    return query


async def find_places(arguments: dict, google: Google, store: Store) -> dict:
    query = _query(arguments)
    origin = await resolve_origin(arguments.get("origin"), google)
    results = await google.search_text(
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
    map_id = store.save_map("places", {
        "items": [{"item_id": item.item_id, "place_id": item.source_id, "name": item.name} for item in items],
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


async def dispatch(name: str, arguments: dict, *, google: Google | None, store: Store) -> list[types.TextContent]:
    if name != "location_find":
        raise LocationError("invalid_input", f"unknown tool {name}")
    if google is None:
        raise LocationError("missing_server_key", "GOOGLE_MAP_SERVER_API_KEY is not set")
    if arguments.get("kind") != "places":
        raise LocationError("invalid_input", "kind must be places")
    data = await find_places(arguments, google, store)
    return [types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))]
