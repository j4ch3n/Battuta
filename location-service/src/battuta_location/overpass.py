"""OpenStreetMap trail relations from the Overpass API. Trails are drawn one polyline per member way."""

from itertools import pairwise

import httpx

from .config import OVERPASS_DAILY_LIMIT, LocationError
from .geo import distance_m
from .store import Store

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
USER_AGENT = "battuta-location/0.1 (https://github.com/j4ch3n/Battuta)"
ROUTE_TYPES = {"hiking": "hiking|foot", "running": "running|fitness_trail|foot|hiking"}


class Overpass:
    def __init__(self, client: httpx.AsyncClient, store: Store):
        self.client = client
        self.store = store

    async def routes(self, center: tuple[float, float], radius_m: int, activity: str) -> list[dict]:
        self.store.count("overpass", OVERPASS_DAILY_LIMIT)
        lat, lng = center
        query = (f'[out:json][timeout:25];\n'
                 f'relation["route"~"^({ROUTE_TYPES[activity]})$"](around:{radius_m},{lat},{lng});\n'
                 'out tags geom;')
        try:
            response = await self.client.post(OVERPASS_URL, data={"data": query}, headers={"User-Agent": USER_AGENT})
        except httpx.HTTPError:
            raise LocationError("upstream_error", "OpenStreetMap did not answer; retry later") from None
        if response.status_code != 200:
            raise LocationError("upstream_error", f"Overpass returned HTTP {response.status_code}")
        try:
            elements = response.json().get("elements", [])
        except ValueError:
            raise LocationError("upstream_error", "Overpass returned an unreadable answer") from None
        return [element for element in elements if element.get("type") == "relation"]


def member_ways(relation: dict) -> list[list[tuple[float, float]]]:
    return [[(point["lat"], point["lon"]) for point in member["geometry"]]
            for member in relation.get("members", []) if member.get("type") == "way" and member.get("geometry")]


def nearest_point(relation: dict, origin: tuple[float, float]) -> tuple[int, tuple[float, float]] | None:
    points = [point for way in member_ways(relation) for point in way]
    if not points:
        return None
    return min((distance_m(origin, point), point) for point in points)


def length_m(relation: dict) -> int:
    return sum(distance_m(a, b) for way in member_ways(relation) for a, b in pairwise(way))
