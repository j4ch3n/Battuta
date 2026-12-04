import csv
import io
import stat
import xml.etree.ElementTree as ET

import pytest

from battuta_location.config import LocationError
from battuta_location.export import write_export
from battuta_location.store import Store, new_item


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "location.sqlite3", now=lambda: 1_700_000_000.0)


def save_places(store, *items):
    payload = {"items": [{"item_id": i.item_id, "place_id": i.source_id, "name": i.name} for i in items]}
    return store.save_map("places", payload, list(items))


def test_kml_escapes_and_orders_lng_lat(store, tmp_path):
    map_id = save_places(store, new_item("p-1", "A & <B>", "1 High St", 55.95, -3.19))
    path = write_export(map_id, "kml", store, tmp_path / "exports")
    text = path.read_text(encoding="utf-8")
    assert "A &amp; &lt;B&gt;" in text
    assert "-3.19,55.95,0" in text
    ET.fromstring(text)  # still well-formed XML


def test_csv_quotes_commas(store, tmp_path):
    map_id = save_places(store, new_item("p-1", "Cafe, Bar", "1 High St", 55.95, -3.19))
    path = write_export(map_id, "csv", store, tmp_path / "exports")
    rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"))))
    assert rows[0] == ["name", "address", "lat", "lng", "google_maps_url"]
    assert rows[1][0] == "Cafe, Bar"


def test_trail_csv_invalid(store, tmp_path):
    map_id = store.save_map("trail", {"name": "Loop", "lines": [], "attribution": []}, [])
    with pytest.raises(LocationError) as error:
        write_export(map_id, "csv", store, tmp_path / "exports")
    assert error.value.code == "invalid_input"


def test_export_file_mode_0600(store, tmp_path):
    map_id = save_places(store, new_item("p-1", "A", "", 55.95, -3.19))
    path = write_export(map_id, "kml", store, tmp_path / "exports")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_export_tool_returns_only_the_path(store, tmp_path):
    import asyncio
    import json

    from battuta_location.tools import dispatch

    map_id = save_places(store, new_item("p-1", "A", "", 55.95, -3.19))
    result = asyncio.run(dispatch("location_export", {"map_id": map_id, "format": "kml"}, google=None, store=store,
                                  export_dir=tmp_path / "exports"))
    body = json.loads(result[0].text)
    assert set(body) == {"path"}
    assert body["path"] == str(tmp_path / "exports" / f"{map_id}.kml")
