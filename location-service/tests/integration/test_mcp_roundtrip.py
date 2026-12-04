import asyncio
import json
import socket
from pathlib import Path

import httpx
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from battuta_location.config import Settings
from battuta_location.server import build_app

pytestmark = pytest.mark.integration

PLACES = [
    {"id": "p-a", "displayName": {"text": "Cafe A"}, "shortFormattedAddress": "1 High St",
     "location": {"latitude": 55.951, "longitude": -3.188}, "rating": 4.6, "userRatingCount": 300},
    {"id": "p-b", "displayName": {"text": "Cafe B"}, "shortFormattedAddress": "2 High St",
     "location": {"latitude": 55.955, "longitude": -3.185}, "rating": 4.4, "userRatingCount": 120},
]


def google_upstream(request: httpx.Request) -> httpx.Response:
    assert request.url.host == "places.googleapis.com"
    return httpx.Response(200, json={"places": PLACES})


def body_of(result) -> dict:
    assert not result.isError, result.content[0].text
    return json.loads(result.content[0].text)


def serve(app, body):
    async def run():
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(15):
                while not server.started:
                    await asyncio.sleep(0.01)
                return await body(port)
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 10)
            sock.close()

    return asyncio.run(run())


def test_find_then_route_then_export_over_mcp(tmp_path: Path):
    settings = Settings(data_dir=tmp_path, server_key="test-key")
    app = build_app(settings, httpx.AsyncClient(transport=httpx.MockTransport(google_upstream)))

    async def body(port):
        async with streamable_http_client(f"http://127.0.0.1:{port}/mcp") as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                found = body_of(await session.call_tool("location_find", {
                    "kind": "places", "query": "coffee", "origin": {"lat": 55.95, "lng": -3.19}}))
                item_ids = [item["item_id"] for item in found["items"]]
                routed = body_of(await session.call_tool("location_route", {"stops": item_ids, "per_day_max": 9}))
                exported = body_of(await session.call_tool("location_export", {
                    "map_id": routed["map_id"], "format": "kml"}))
            async with httpx.AsyncClient() as client:
                served = await client.get(f"http://127.0.0.1:{port}/maps/{routed['map_id']}")
        return found, routed, exported, served

    found, routed, exported, served = serve(app, body)
    assert {"map_id", "items", "maps_url", "attribution", "warnings"} <= found.keys()
    assert {"map_id", "days", "summary"} <= routed.keys()
    assert routed["summary"] == {"stops": 2, "days": 1}
    assert set(exported) == {"path"} and exported["path"].endswith(".kml")
    assert Path(exported["path"]).is_file()
    assert served.status_code == 200
    assert served.json()["kind"] == "route"
