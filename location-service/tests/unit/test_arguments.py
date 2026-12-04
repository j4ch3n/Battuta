import asyncio

import pytest

from battuta_location.config import LocationError
from battuta_location.store import Store
from battuta_location.tools import dispatch


@pytest.mark.parametrize(("name", "arguments"), [
    ("location_find", {"kind": "places", "query": "coffee", "radius_m": 0}),
    ("location_find", {"kind": "places", "query": "coffee", "radius_m": 50001}),
    ("location_find", {"kind": "places", "query": "coffee", "limit": 21}),
    ("location_find", {"kind": "places", "query": "coffee", "min_reviews": -1}),
    ("location_find", {"kind": "places", "query": "coffee", "min_reviews": "5"}),
    ("location_find", {"kind": "places", "query": "coffee", "exclude": "i_x"}),
    ("location_find", {"kind": "trail", "query": "hiking", "origin": {"lat": 0, "lng": 0}, "radius_m": 1.5}),
    ("location_route", {"stops": ["i_x"], "per_day_max": "9"}),
    ("location_route", {"stops": ["i_x"], "per_day_max": 10}),
])
def test_out_of_range_arguments_are_invalid_before_any_upstream_call(tmp_path, name, arguments):
    store = Store(tmp_path / "location.sqlite3", now=lambda: 1_700_000_000.0)
    with pytest.raises(LocationError) as error:
        asyncio.run(dispatch(name, arguments, google=None, store=store, overpass=None))
    assert error.value.code == "invalid_input"
