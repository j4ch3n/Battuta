import asyncio
import json

import pytest

from battuta_location.config import LocationError
from battuta_location.route import chunk, directions_url, order_stops
from battuta_location.store import Store, new_item
from battuta_location.tools import dispatch


def item(place_id, name, lat=55.95, lng=-3.19):
    return new_item(place_id, name, "", lat, lng)


def test_order_nearest_neighbour():
    stops = [item("p3", "d", 55.3), item("p1", "b", 55.1), item("p0", "a", 55.0), item("p2", "c", 55.2)]
    ordered = order_stops((54.9, -3.19), stops)
    assert [s.name for s in ordered] == ["a", "b", "c", "d"]


@pytest.mark.parametrize(("stop_count", "per_day", "sizes"), [(10, 9, [9, 1]), (3, 9, [3]), (4, 2, [2, 2])])
def test_chunk_splits_in_order(stop_count, per_day, sizes):
    stops = [item(f"p{i}", str(i)) for i in range(stop_count)]
    days = chunk(stops, per_day)
    assert [len(day) for day in days] == sizes
    assert [s for day in days for s in day] == stops


@pytest.mark.parametrize("per_day", [0, 10])
def test_chunk_rejects_out_of_range_per_day(per_day):
    with pytest.raises(LocationError) as error:
        chunk([item("p0", "a")], per_day)
    assert error.value.code == "invalid_input"


def test_directions_url_encodes_names_and_ids():
    day = [item("p-a", "Cafe & Bar"), item("p-b", "Shop"), item("p-c", "Park"), item("p-d", "Museum")]
    url = directions_url(day, "walking")
    assert "origin=Cafe%20%26%20Bar" in url
    assert "origin_place_id=p-a" in url
    assert "waypoint_place_ids=p-b%7Cp-c" in url
    assert "destination_place_id=p-d" in url
    assert "travelmode=walking" in url


def test_directions_link_never_carries_coordinates():
    url = directions_url([item("p-a", "A"), item("p-b", "B")], "transit")
    assert "origin=A" in url
    assert "travelmode=transit" in url
    assert "%2C" not in url


def test_unknown_item_id_is_invalid_input(tmp_path):
    store = Store(tmp_path / "location.sqlite3", now=lambda: 1_700_000_000.0)
    with pytest.raises(LocationError) as error:
        asyncio.run(dispatch("location_route", {"stops": ["i_missing"]}, google=None, store=store, overpass=None))
    assert error.value.code == "invalid_input"


def test_route_splits_into_days_in_nearest_order(tmp_path):
    store = Store(tmp_path / "location.sqlite3", now=lambda: 1_700_000_000.0)
    stops = [item("p2", "c", 55.2), item("p0", "a", 55.0), item("p1", "b", 55.1)]
    store.save_map("places", {}, stops)
    arguments = {"stops": [s.item_id for s in stops], "origin": {"lat": 54.9, "lng": -3.19}, "per_day_max": 2}
    result = json.loads(asyncio.run(dispatch("location_route", arguments, google=None, store=store,
                                             overpass=None))[0].text)
    assert [[s["name"] for s in day["stops"]] for day in result["days"]] == [["a", "b"], ["c"]]
    assert result["summary"] == {"stops": 3, "days": 2}
    assert all(day["directions_url"].startswith("https://www.google.com/maps/dir/") for day in result["days"])
    assert all("54.9" not in day["directions_url"] and "-3.19" not in day["directions_url"] for day in result["days"])


def test_query_stop_is_resolved_and_saved_as_new_item(tmp_path):
    import httpx

    from battuta_location.google import Google

    store = Store(tmp_path / "location.sqlite3", now=lambda: 1_700_000_000.0)
    place = {"id": "p-q", "displayName": {"text": "Query Cafe"}, "shortFormattedAddress": "2 Main St",
             "location": {"latitude": 55.96, "longitude": -3.18}, "rating": 4.1, "userRatingCount": 80}
    google = Google(httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"places": [place]}))), "test-key", store)
    result = json.loads(asyncio.run(dispatch("location_route", {"stops": [{"query": "cafe"}]},
                                             google=google, store=store, overpass=None))[0].text)
    stop = result["days"][0]["stops"][0]
    assert stop["name"] == "Query Cafe"
    assert store.items([stop["item_id"]])[0].source_id == "p-q"
