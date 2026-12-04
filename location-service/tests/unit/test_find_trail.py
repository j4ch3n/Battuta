import asyncio
import json

import httpx
import pytest

from battuta_location.config import LocationError
from battuta_location.overpass import USER_AGENT, Overpass
from battuta_location.store import Store, new_item
from battuta_location.tools import dispatch

ORIGIN = {"lat": 55.95, "lng": -3.19}


def way(points):
    return {"type": "way", "ref": 1, "role": "", "geometry": [{"lat": lat, "lon": lng} for lat, lng in points]}


def relation(rel_id, name, ways):
    return {"type": "relation", "id": rel_id, "tags": {"route": "hiking", "name": name}, "members": ways}


def overpass_for(tmp_path, elements_for_call):
    """elements_for_call(index) -> the Overpass elements answered for the Nth request."""
    store = Store(tmp_path / "location.sqlite3", now=lambda: 1_700_000_000.0)
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"elements": elements_for_call(len(requests) - 1)})

    overpass = Overpass(httpx.AsyncClient(transport=httpx.MockTransport(handler)), store)
    return store, overpass, requests


def find_trail(store, overpass, **arguments):
    result = asyncio.run(dispatch("location_find", {"kind": "trail", "query": "hiking", "origin": ORIGIN} | arguments,
                                  google=None, store=store, overpass=overpass))
    return json.loads(result[0].text)


NEAR = relation(1, "Near loop", [way([(55.9501, -3.1900), (55.9510, -3.1880)])])
FAR = relation(2, "Far ridge", [way([(50.0, -3.0), (50.1, -3.0)])])


def test_picks_nearest_relation(tmp_path):
    store, overpass, _ = overpass_for(tmp_path, lambda call: [FAR, NEAR])
    assert [i["name"] for i in find_trail(store, overpass)["items"]] == ["Near loop"]


def test_widens_once_then_empty_with_warning(tmp_path):
    store, overpass, requests = overpass_for(tmp_path, lambda call: [])
    result = find_trail(store, overpass)
    assert result["items"] == []
    assert len(result["warnings"]) == 1
    assert "widened to 20 km" in result["warnings"][0]
    assert len(requests) == 2


def test_exclude_skips_previous_trail(tmp_path):
    store, overpass, _ = overpass_for(tmp_path, lambda call: [NEAR, FAR])
    earlier = new_item("relation/1", "Near loop", "", 55.95, -3.19)
    store.save_map("trail", {}, [earlier])
    assert [i["name"] for i in find_trail(store, overpass, exclude=[earlier.item_id])["items"]] == ["Far ridge"]


def test_length_sums_member_ways(tmp_path):
    # Two equatorial segments of 0.01 degree longitude each: about 1112 m apart.
    two_ways = relation(3, "Two parts", [way([(0.0, 0.0), (0.0, 0.01)]), way([(0.0, 0.01), (0.0, 0.02)])])
    store, overpass, _ = overpass_for(tmp_path, lambda call: [two_ways])
    item = find_trail(store, overpass, origin={"lat": 0.0, "lng": 0.0})["items"][0]
    assert item["length_m"] == pytest.approx(2223.9, rel=0.01)


def test_sends_user_agent(tmp_path):
    store, overpass, requests = overpass_for(tmp_path, lambda call: [NEAR])
    find_trail(store, overpass)
    assert requests[0].headers["User-Agent"] == USER_AGENT


def test_trail_without_origin_is_invalid_input(tmp_path):
    store, overpass, _ = overpass_for(tmp_path, lambda call: [NEAR])
    with pytest.raises(LocationError) as error:
        asyncio.run(dispatch("location_find", {"kind": "trail", "query": "hiking"},
                             google=None, store=store, overpass=overpass))
    assert error.value.code == "invalid_input"


def test_trail_output_never_carries_the_owner_coordinates(tmp_path):
    store, overpass, _ = overpass_for(tmp_path, lambda call: [NEAR])
    result = find_trail(store, overpass, origin={"lat": 55.1234, "lng": -3.4567})
    text = json.dumps(result)
    assert "55.1234" not in text and "3.4567" not in text
