"""Distances and Google Maps links."""

from math import asin, cos, radians, sin, sqrt
from urllib.parse import quote

EARTH_RADIUS_M = 6_371_000


def distance_m(a: tuple[float, float], b: tuple[float, float]) -> int:
    lat1, lng1 = map(radians, a)
    lat2, lng2 = map(radians, b)
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lng2 - lng1) / 2) ** 2
    return round(2 * EARTH_RADIUS_M * asin(sqrt(h)))


def maps_search_url(name: str, place_id: str | None = None) -> str:
    url = f"https://www.google.com/maps/search/?api=1&query={quote(name, safe='')}"
    return url + (f"&query_place_id={quote(place_id, safe='')}" if place_id else "")
