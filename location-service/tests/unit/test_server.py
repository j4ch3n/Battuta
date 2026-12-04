import asyncio

import httpx

from battuta_location.config import LocationError, Settings
from battuta_location.server import create_mcp_app
from battuta_location.store import Store, new_item


async def no_tools(name, arguments):
    raise LocationError("invalid_input", f"unknown tool {name}")


def make_app(tmp_path):
    store = Store(tmp_path / "location.sqlite3", now=lambda: 1_700_000_000.0)
    return store, create_mcp_app(Settings(data_dir=tmp_path), store, [], no_tools)


def get(app, path, headers=None):
    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8904") as client:
            return await client.get(path, headers=headers)
    return asyncio.run(run())


def test_health(tmp_path):
    _, app = make_app(tmp_path)
    response = get(app, "/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_saved_map_is_served_as_json(tmp_path):
    store, app = make_app(tmp_path)
    map_id = store.save_map("route", {"days": []}, [new_item("place-1", "Cafe", "", 1.0, 2.0)])
    response = get(app, f"/maps/{map_id}")
    assert response.status_code == 200
    assert response.json() == {"kind": "route", "days": []}


def test_missing_map_is_404_with_code(tmp_path):
    _, app = make_app(tmp_path)
    response = get(app, "/maps/m_000000000000")
    assert response.status_code == 404
    assert response.json()["code"] == "map_not_found"


def test_rebound_host_cannot_read_a_map(tmp_path):
    store, app = make_app(tmp_path)
    map_id = store.save_map("route", {"days": []}, [])
    response = get(app, f"/maps/{map_id}", headers={"host": "attacker.example:8904"})
    assert response.status_code == 403
