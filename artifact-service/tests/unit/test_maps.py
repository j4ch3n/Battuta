import json
import urllib.error

import pytest
from click.testing import CliRunner

from battuta_artifacts import cli
from battuta_artifacts.maps import MapNotFound, LocationUnavailable, fetch_map, insert_map
from battuta_artifacts.registry import ArtifactError, Registry, migrate

PAGE = ('<!doctype html><html><head><script type="importmap">{"imports": {"leaflet": '
        '"https://unpkg.com/leaflet@1.9.4/dist/leaflet-src.esm.js"}}</script></head>'
        "<body><h1>Trips</h1></body></html>")
PLAIN_PAGE = "<!doctype html><html><body><h1>Trips</h1></body></html>"
PAYLOAD = {"kind": "places", "items": [
    {"item_id": "i_1", "name": "Cafe", "lat": 51.5, "lng": -0.1, "verification": "verified",
     "maps_url": "https://www.google.com/maps/search/?api=1&query=Cafe"}],
    "attribution": ["Map data © OpenStreetMap contributors"]}
RENDERER = "window.battutaDrawn = true;"


def insert(html=PAGE, slot="main", payload=PAYLOAD):
    return insert_map(html, slot, payload, RENDERER)


def test_insert_then_replace_same_slot_keeps_one_block():
    once = insert()
    bakery = {**PAYLOAD["items"][0], "item_id": "i_2", "name": "Bakery",
              "maps_url": "https://www.google.com/maps/search/?api=1&query=Bakery"}
    replacement = {**PAYLOAD, "items": [bakery]}
    twice = insert(once, payload=replacement)
    assert twice.count("<!-- battuta-map:main:start -->") == 1
    assert twice.count("<!-- battuta-map:loader:start -->") == 1
    assert "Bakery" in twice and "Cafe" not in twice
    assert insert(twice, payload=replacement) == twice


def test_two_slots_share_one_module_loader():
    html = insert(slot="day-1")
    html = insert_map(html, "day-2", PAYLOAD, RENDERER)
    assert html.count("<!-- battuta-map:loader:start -->") == 1
    assert html.count('<script type="module">') == 1
    assert html.count("data-slot=\"day-1\"") == 2 and html.count("data-slot=\"day-2\"") == 2


def test_payload_cannot_close_the_script_element():
    hostile = {**PAYLOAD, "items": [{**PAYLOAD["items"][0], "name": "</script><b>x"}]}
    html = insert(payload=hostile)
    assert "</script><b>" not in html
    assert "\\u003c/script\\u003e" in html


def test_page_without_leaflet_import_is_rejected():
    with pytest.raises(ArtifactError, match="--vendor leaflet"):
        insert(html=PLAIN_PAGE)


@pytest.mark.parametrize("slot", ["Main", "", "x" * 33, "a b", "a/b"])
def test_bad_slot_rejected(slot):
    with pytest.raises(ArtifactError):
        insert(slot=slot)


def test_missing_body_raises():
    with pytest.raises(ArtifactError):
        insert(html=PAGE.replace("</body>", ""))


@pytest.mark.parametrize("map_id", ["m_short", "x_0123456789ab", "m_0123456789AB", "m_0123456789ab/../x"])
def test_bad_map_id_rejected_before_any_request(map_id):
    def opener(*args, **kwargs):
        raise AssertionError("no request expected")

    with pytest.raises(ArtifactError):
        fetch_map(map_id, opener=opener)


def test_404_is_map_not_found_and_connection_error_is_unavailable():
    def not_found(url, timeout):
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    def refused(url, timeout):
        raise urllib.error.URLError("refused")

    with pytest.raises(MapNotFound):
        fetch_map("m_0123456789ab", opener=not_found)
    with pytest.raises(LocationUnavailable):
        fetch_map("m_0123456789ab", opener=refused)


@pytest.fixture
def draft(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    db = root / "registry.sqlite3"
    source = root / "source"
    source.mkdir()
    (source / "index.html").write_text(PAGE)
    migrate(db)
    monkeypatch.setattr("battuta_artifacts.files.allowed_link_root", lambda project: None)
    Registry(db).register(slug="sizing", title="Sizing", description="Guide", source_root=str(source),
                          entry_path="index.html", format="html", files={"index.html": "text/html"},
                          project="procurement", name="sizing")
    monkeypatch.setenv("BATTUTA_ARTIFACT_DB", str(db))
    return source / "index.html"


def add_map(*extra):
    return CliRunner().invoke(cli.main, ["add-map", "--project", "procurement", "--artifact", "sizing",
                                         "--map-id", "m_0123456789ab", "--json", *extra])


def test_cli_writes_the_block_into_the_draft(draft, monkeypatch):
    monkeypatch.setattr(cli, "fetch_map", lambda map_id: PAYLOAD)
    result = add_map()
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {"ok": True, "artifact": "sizing", "entry": "index.html", "slot": "main",
                                         "map_id": "m_0123456789ab"}
    assert "Cafe" in draft.read_text()


@pytest.mark.parametrize("error", [LocationUnavailable("down"), MapNotFound("gone")])
def test_cli_error_leaves_page_byte_for_byte_unchanged(draft, monkeypatch, error):
    def fail(map_id):
        raise error

    monkeypatch.setattr(cli, "fetch_map", fail)
    before = draft.read_bytes()
    result = add_map()
    assert result.exit_code != 0
    assert draft.read_bytes() == before



def test_cli_refuses_an_app_before_fetching_the_map(tmp_path, monkeypatch):
    db = tmp_path / "registry.sqlite3"
    source = tmp_path / "source"
    source.mkdir()
    (source / "package.json").write_text("{}")
    migrate(db)
    monkeypatch.setenv("BATTUTA_ARTIFACT_DB", str(db))
    monkeypatch.setattr("battuta_artifacts.files.allowed_link_root", lambda project: None)
    Registry(db).register(slug="sizing", title="Sizing", description="Guide", source_root=str(source),
                          entry_path="package.json", format="html", files={}, source_files={"package.json": "package.json"},
                          project="procurement", name="sizing", kind="app")
    fetched = []
    monkeypatch.setattr(cli, "fetch_map", lambda map_id: fetched.append(map_id))

    result = add_map()

    assert result.exit_code != 0
    assert "apps" in result.output
    assert fetched == []
