"""Host-local Streamable HTTP MCP server and the map JSON endpoint."""

from contextlib import asynccontextmanager
import json
import os
import time
from typing import Awaitable, Callable

import click
import httpx
from mcp import types
from mcp.server.fastmcp.server import StreamableHTTPASGIApp
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
import uvicorn

from . import tools
from .config import LocationError, Settings
from .google import Google
from .overpass import Overpass
from .store import Store

Dispatch = Callable[[str, dict], Awaitable[list[types.TextContent]]]


def create_mcp_app(settings: Settings, store: Store, tools: list[types.Tool], dispatch: Dispatch) -> Starlette:
    protocol = Server("battuta-location")

    @protocol.list_tools()
    async def list_tools():
        return tools

    @protocol.call_tool(validate_input=False)
    async def call_tool(name, arguments):
        try:
            return types.CallToolResult(content=await dispatch(name, arguments or {}))
        except LocationError as error:
            body = {"code": error.code, "message": error.message}
        except Exception:
            body = {"code": "internal_error", "message": "location service failed; retry later"}
        return types.CallToolResult(isError=True, content=[types.TextContent(type="text", text=json.dumps(body))])

    manager = StreamableHTTPSessionManager(
        app=protocol, json_response=False,
        security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=True,
            allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*"], allowed_origins=[]),
    )

    @asynccontextmanager
    async def lifespan(app):
        async with manager.run():
            yield

    async def health(request):
        return JSONResponse({"status": "ok"})

    async def maps(request):
        try:
            payload = store.load_map(request.path_params["map_id"])
        except LocationError as error:
            return JSONResponse({"code": error.code, "message": error.message}, status_code=404)
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    return Starlette(lifespan=lifespan, routes=[
        Route("/mcp", endpoint=StreamableHTTPASGIApp(manager)),
        Route("/health", endpoint=health),
        Route("/maps/{map_id}", endpoint=maps),
    ])


@click.command()
def main():
    """Run the local location MCP service."""
    os.umask(0o077)
    settings = Settings.from_env()
    store = Store(settings.store_path, now=time.time)
    google = Google(httpx.AsyncClient(timeout=30), settings.server_key, store) if settings.server_key else None

    overpass = Overpass(httpx.AsyncClient(timeout=30), store)

    async def dispatch(name: str, arguments: dict) -> list[types.TextContent]:
        return await tools.dispatch(name, arguments, google=google, store=store, overpass=overpass,
                                    export_dir=settings.data_dir / "exports")

    app = create_mcp_app(settings, store, tools.TOOLS, dispatch)
    uvicorn.run(app, host="127.0.0.1", port=settings.port, access_log=False)
