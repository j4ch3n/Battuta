"""Google Places and Geocoding calls. The key travels in a header or the geocode query only; errors carry no payloads."""

import httpx

from .config import GEOCODE_DAILY_LIMIT, PLACES_DAILY_LIMIT, LocationError
from .store import Store

PLACES_URL = "https://places.googleapis.com/v1/places:searchText"
GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"
SEARCH_MASK = (
    "places.id,places.displayName,places.shortFormattedAddress,places.location,"
    "places.rating,places.userRatingCount"
)
MAX_RADIUS_M = 50_000
MAX_PAGE_SIZE = 20


class Google:
    def __init__(self, client: httpx.AsyncClient, key: str, store: Store):
        self.client = client
        self.key = key
        self.store = store

    async def search_text(self, query: str, *, center: tuple[float, float] | None, radius_m: int, limit: int,
                          open_now: bool, min_rating: float | None) -> list[dict]:
        self.store.count("places", PLACES_DAILY_LIMIT)
        body: dict = {"textQuery": query, "pageSize": min(limit, MAX_PAGE_SIZE)}
        if center is not None:
            body["locationBias"] = {"circle": {
                "center": {"latitude": center[0], "longitude": center[1]},
                "radius": min(radius_m, MAX_RADIUS_M)}}
        if open_now:
            body["openNow"] = True
        if min_rating is not None:
            body["minRating"] = min_rating
        response = await self._send("POST", PLACES_URL, json=body,
                                    headers={"X-Goog-Api-Key": self.key, "X-Goog-FieldMask": SEARCH_MASK})
        return _json(response).get("places", [])

    async def geocode(self, address: str) -> tuple[float, float]:
        self.store.count("geocode", GEOCODE_DAILY_LIMIT)
        data = _json(await self._send("GET", GEOCODE_URL, params={"address": address, "key": self.key}))
        status = data.get("status")
        if status == "ZERO_RESULTS":
            raise LocationError("origin_not_found", "could not find that address")
        if status == "OVER_QUERY_LIMIT":
            raise LocationError("quota_exhausted", "Google quota reached; try again tomorrow")
        if status != "OK" or not data.get("results"):
            raise LocationError("upstream_error", "Google geocoding failed; retry later")
        location = data["results"][0]["geometry"]["location"]
        return location["lat"], location["lng"]

    async def _send(self, method: str, url: str, **kwargs) -> httpx.Response:
        try:
            response = await self.client.request(method, url, **kwargs)
        except httpx.HTTPError:
            raise LocationError("upstream_error", "Google did not answer; retry later") from None
        if response.status_code == 429:
            raise LocationError("quota_exhausted", "Google quota reached; try again tomorrow")
        if response.status_code != 200:
            raise LocationError("upstream_error", f"Google returned HTTP {response.status_code}")
        return response


def _json(response: httpx.Response) -> dict:
    try:
        return response.json()
    except ValueError:
        raise LocationError("upstream_error", "Google returned an unreadable answer") from None
