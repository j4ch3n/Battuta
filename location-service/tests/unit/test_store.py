import re

import pytest

from battuta_location.config import RETENTION_SECONDS, LocationError
from battuta_location.store import Store, new_item


class Clock:
    def __init__(self):
        self.t = 1_700_000_000.0  # 22:13 UTC

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(tmp_path, clock):
    return Store(tmp_path / "location.sqlite3", now=clock)


def test_save_and_load_round_trip(store):
    item = new_item("place-1", "Cafe", "1 High St", 55.95, -3.19)
    map_id = store.save_map("places", {"items": [{"item_id": item.item_id}]}, [item])
    assert re.fullmatch(r"m_[0-9a-f]{12}", map_id)
    assert store.load_map(map_id) == {"kind": "places", "items": [{"item_id": item.item_id}]}
    assert store.items([item.item_id]) == [item]


def test_unknown_map_is_map_not_found(store):
    with pytest.raises(LocationError) as error:
        store.load_map("m_000000000000")
    assert error.value.code == "map_not_found"


def test_map_expires_after_retention_and_purge_removes_it(store, clock):
    item = new_item("place-1", "Cafe", "1 High St", 55.95, -3.19)
    map_id = store.save_map("places", {}, [item])
    clock.t += RETENTION_SECONDS + 1
    with pytest.raises(LocationError) as error:
        store.load_map(map_id)
    assert error.value.code == "map_not_found"
    store.purge()
    assert store.items([item.item_id]) == []


def test_daily_quota_resets_next_utc_day(store, clock):
    store.count("places", 2)
    store.count("places", 2)
    with pytest.raises(LocationError) as error:
        store.count("places", 2)
    assert error.value.code == "quota_exhausted"
    clock.t += 86400
    store.count("places", 2)


def test_purge_removes_old_exports_and_keeps_new_ones(store, clock, tmp_path):
    import os

    exports = tmp_path / "exports"
    exports.mkdir()
    old, new = exports / "m_old.kml", exports / "m_new.kml"
    old.write_text("old")
    new.write_text("new")
    os.utime(old, (clock.t - RETENTION_SECONDS - 10,) * 2)
    os.utime(new, (clock.t, clock.t))
    store.purge()
    assert not old.exists()
    assert new.exists()
