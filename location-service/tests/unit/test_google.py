import asyncio
import json

import httpx
import pytest

from battuta_location.config import LocationError
from battuta_location.google import SEARCH_MASK, Google
from battuta_location.store import Store

KEY = "test-key-123"


def store_for(tmp_path):
    return Store(tmp_path / "location.sqlite3", now=lambda: 1_700_000_000.0)


def google_for(handler, store):
    return Google(httpx.AsyncClient(transport=httpx.MockTransport(handler)), KEY, store)


def search(google, **overrides):
    options = {"center": (55.95, -3.19), "radius_m": 20000, "limit": 5, "open_now": False, "min_rating": None}
    return asyncio.run(google.search_text("coffee", **(options | overrides)))


def test_search_sends_key_header_and_field_mask(tmp_path):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"places": []})

    search(google_for(handler, store_for(tmp_path)))
    request = seen[0]
    assert request.headers["X-Goog-Api-Key"] == KEY
    assert "places.id" in request.headers["X-Goog-FieldMask"]
    assert KEY not in str(request.url)
    body = json.loads(request.content)
    assert body["textQuery"] == "coffee"
    assert body["locationBias"]["circle"]["radius"] == 20000


def test_radius_is_capped_at_50_km(tmp_path):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"places": []})

    search(google_for(handler, store_for(tmp_path)), radius_m=80000)
    assert json.loads(seen[0].content)["locationBias"]["circle"]["radius"] == 50000


def test_upstream_error_message_has_no_key_or_coordinates(tmp_path):
    def handler(request):
        return httpx.Response(500, text=f"echo {KEY} 55.95")

    with pytest.raises(LocationError) as error:
        search(google_for(handler, store_for(tmp_path)))
    assert error.value.code == "upstream_error"
    assert KEY not in error.value.message
    assert "55.95" not in error.value.message


def test_geocode_zero_results_is_origin_not_found(tmp_path):
    def handler(request):
        return httpx.Response(200, json={"status": "ZERO_RESULTS", "results": []})

    google = google_for(handler, store_for(tmp_path))
    with pytest.raises(LocationError) as error:
        asyncio.run(google.geocode("nowhere at all"))
    assert error.value.code == "origin_not_found"
