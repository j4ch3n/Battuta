import asyncio
import json
from urllib.parse import unquote_plus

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


def overpass_by_host(tmp_path, responses):
    """responses maps an Overpass host to a status code (or 'error' for a connection failure)."""
    store = Store(tmp_path / "location.sqlite3", now=lambda: 1_700_000_000.0)
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        status = responses[request.url.host]
        if status == "error":
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(status, json={"elements": [NEAR]})

    overpass = Overpass(httpx.AsyncClient(transport=httpx.MockTransport(handler)), store)
    return store, overpass, hosts


def test_failover_uses_the_next_server_when_one_is_down(tmp_path):
    store, overpass, hosts = overpass_by_host(tmp_path, {"overpass-api.de": 502, "overpass.kumi.systems": 200,
                                                        "maps.mail.ru": 200})
    result = find_trail(store, overpass)
    assert [i["name"] for i in result["items"]] == ["Near loop"]
    assert hosts[:2] == ["overpass-api.de", "overpass.kumi.systems"]


def test_connection_errors_also_fail_over(tmp_path):
    store, overpass, hosts = overpass_by_host(tmp_path, {"overpass-api.de": "error", "overpass.kumi.systems": 200,
                                                        "maps.mail.ru": 200})
    assert find_trail(store, overpass)["items"]
    assert hosts[:2] == ["overpass-api.de", "overpass.kumi.systems"]


def test_requests_rotate_round_robin_across_servers(tmp_path):
    store, overpass, hosts = overpass_by_host(tmp_path, {"overpass-api.de": 200, "overpass.kumi.systems": 200,
                                                        "maps.mail.ru": 200})
    for _ in range(3):
        find_trail(store, overpass)
    assert hosts[0::1][:3] == ["overpass-api.de", "overpass.kumi.systems", "maps.mail.ru"]


def test_all_servers_down_is_upstream_error(tmp_path):
    store, overpass, _ = overpass_by_host(tmp_path, {"overpass-api.de": 502, "overpass.kumi.systems": "error",
                                                    "maps.mail.ru": 503})
    with pytest.raises(LocationError) as error:
        find_trail(store, overpass)
    assert error.value.code == "upstream_error"


def test_query_returns_relation_members_so_trails_have_geometry(tmp_path):
    """Overpass sends relation members only for `out body`; `out tags` returns tags and bounds alone."""
    store = Store(tmp_path / "location.sqlite3", now=lambda: 1_700_000_000.0)

    def handler(request):
        query = unquote_plus(request.content.decode())
        members = [] if "out body" not in query else NEAR["members"]
        return httpx.Response(200, json={"elements": [{**NEAR, "members": members}]})

    overpass = Overpass(httpx.AsyncClient(transport=httpx.MockTransport(handler)), store)
    result = find_trail(store, overpass)
    assert result["items"][0]["length_m"] > 0


def test_saved_trail_payload_carries_its_point_and_link(tmp_path):
    store, overpass, _ = overpass_for(tmp_path, lambda call: [NEAR])
    result = find_trail(store, overpass)
    [item] = store.load_map(result["map_id"])["items"]
    assert item["lat"] and item["lng"]
    assert item["verification"] == "unverified"
    assert item["maps_url"].startswith("https://www.google.com/maps/search/")
