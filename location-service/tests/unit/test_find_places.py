import asyncio
import json

import httpx
import pytest

from battuta_location.config import LocationError
from battuta_location.google import Google
from battuta_location.store import Store, new_item
from battuta_location.tools import dispatch

KEY = "test-key-123"


def fake_place(place_id, name, reviews, lat=55.95, lng=-3.19):
    return {
        "id": place_id,
        "displayName": {"text": name},
        "shortFormattedAddress": "1 High St",
        "location": {"latitude": lat, "longitude": lng},
        "rating": 4.5,
        "userRatingCount": reviews,
    }


def google_for(tmp_path, places=(), geocode=None):
    store = Store(tmp_path / "location.sqlite3", now=lambda: 1_700_000_000.0)

    def handler(request):
        if request.url.host == "places.googleapis.com":
            return httpx.Response(200, json={"places": list(places)})
        return httpx.Response(200, json=geocode)

    return store, Google(httpx.AsyncClient(transport=httpx.MockTransport(handler)), KEY, store)


def find(google, store, **arguments):
    result = asyncio.run(dispatch("location_find", {"kind": "places", "query": "coffee"} | arguments,
                                  google=google, store=store))
    return json.loads(result[0].text)


def test_find_places_filters_min_reviews_and_excludes(tmp_path):
    places = [fake_place("p-a", "A", 120), fake_place("p-b", "B", 10), fake_place("p-c", "C", 300)]
    store, google = google_for(tmp_path, places)
    earlier_item = new_item("p-a", "A", "", 55.95, -3.19)
    store.save_map("places", {}, [earlier_item])

    assert [i["name"] for i in find(google, store, min_reviews=50)["items"]] == ["A", "C"]
    assert [i["name"] for i in find(google, store, exclude=[earlier_item.item_id])["items"]] == ["B", "C"]


def test_find_places_without_server_key(tmp_path):
    store, _ = google_for(tmp_path)
    with pytest.raises(LocationError) as error:
        asyncio.run(dispatch("location_find", {"kind": "places", "query": "coffee"}, google=None, store=store))
    assert error.value.code == "missing_server_key"


def test_origin_address_not_found(tmp_path):
    store, google = google_for(tmp_path, geocode={"status": "ZERO_RESULTS", "results": []})
    with pytest.raises(LocationError) as error:
        find(google, store, origin={"address": "nowhere"})
    assert error.value.code == "origin_not_found"


@pytest.mark.parametrize("origin", [{"lat": 91, "lng": 0}, {"lat": 0, "lng": 181}, {"lat": "x", "lng": 0}])
def test_origin_coordinates_out_of_range_are_invalid(tmp_path, origin):
    store, google = google_for(tmp_path, [fake_place("p-a", "A", 120)])
    with pytest.raises(LocationError) as error:
        find(google, store, origin=origin)
    assert error.value.code == "invalid_input"


def test_map_and_items_carry_no_coordinates(tmp_path):
    store, google = google_for(tmp_path, [fake_place("p-a", "A", 120, lat=55.9533, lng=-3.1883)])
    result = find(google, store, origin={"lat": 55.95, "lng": -3.19})
    assert all("lat" not in item and "lng" not in item for item in result["items"])
    payload = store.load_map(result["map_id"])
    assert "55.9533" not in json.dumps(payload)
    assert "lat" not in json.dumps(payload) and "lng" not in json.dumps(payload)
