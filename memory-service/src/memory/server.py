import json
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import anyio
from mcp import types
from mcp.server.fastmcp.server import StreamableHTTPASGIApp
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.responses import JSONResponse
from starlette.routing import Route

from .archive import ingest
from .dream import DreamState, catalog_from_cli, start_dream
from .ephemeral import EphemeralStore
from .forget import SOFT_MAX_FORGET, forget
from .reads import Reads
from .search import Search

MAX_ARCHIVE_BYTES = 8 * 1024 * 1024
MAX_DOCUMENT_REQUEST_BYTES = 9 * 1024 * 1024
MAX_INFLIGHT_CAPTURES = 4
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
STRING_LIST = {"type": "array", "items": {"type": "string"}}
EMPTY = {"type": "object", "properties": {}, "additionalProperties": False}

TOOLS = {
    "recall": ("Recall memories. Pick projects from the project list (global is the owner's personal scope; add it only when relevant) and types from memory_types. "
               "projects only: each project's overview. projects + query: search within those projects, optionally narrowed by types. query only: search everything.",
               {"type": "object", "properties": {"projects": STRING_LIST, "types": STRING_LIST, "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 30}, "rerank": {"type": "boolean"}}, "additionalProperties": False}),
    "rerank": ("Score passages against a query with the reranker, within a time budget. Returns one score per document in order; null where the budget ran out "
               "or no reranker runs. Scores are relevance probabilities. Used by the CoS pre-turn context.",
               {"type": "object", "properties": {"query": {"type": "string", "minLength": 1}, "documents": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
                "budget_ms": {"type": "integer", "minimum": 1, "maximum": 10000}}, "required": ["query", "documents", "budget_ms"], "additionalProperties": False}),
    "search": ("Search long-term memory and web passages for one intent with up to 3 queries, an optional hypothetical memory note "
               "and entity names (keyword match only). project boosts that project's memories without excluding others; exclude drops "
               "ids already returned. Returns at most limit memories (the best as retrieved, then reranked extras) and up to 2 web "
               "passages ranked by keyword and vector search without reranking. "
               "Status ok, or no_match when every source answered and nothing matched. Used by the CoS pre-turn recall.",
               {"type": "object", "required": ["intent", "queries"], "additionalProperties": False,
                "properties": {"intent": {"type": "string", "minLength": 1}, "queries": {**STRING_LIST, "minItems": 1, "maxItems": 3},
                               "hypothetical_note": {"type": "string"}, "entities": {**STRING_LIST, "maxItems": 5},
                               "project": {"type": "string"}, "exclude": {**STRING_LIST, "maxItems": 50},
                               "limit": {"type": "integer", "minimum": 1, "maximum": 8}}}),
    "types": ("List the memory types and when each is written, for choosing recall types.", EMPTY),
    "project_overview": ("Read one project's overview. Status ok, not_written, or unknown_project with the valid projects.",
                         {"type": "object", "properties": {"project": {"type": "string"}}, "required": ["project"], "additionalProperties": False}),
    "project_descriptions": ("One-line descriptions for the requested (or all) projects; null when no overview exists yet.",
                             {"type": "object", "properties": {"projects": STRING_LIST}, "additionalProperties": False}),
    "profile": ("Read the owner card body (the global overview).", EMPTY),
    "dream_start": ("Start the nightly memory dream in the background after conversation was uploaded.", EMPTY),
    "dream_status": ("Report the current or last dream run, including last_success_at.", EMPTY),
    "health": ("Check that the memory store is ready.", EMPTY),
    "forget": ("CoS only, and only on the owner's confirmation or instruction: mark memories obsolete (end their validity; the file is kept). "
               "Optional successor supersedes the entry with an active memory. All-or-nothing validation; each forget is logged in the decisions ledger. "
               f"Keep batches to {SOFT_MAX_FORGET} entries or fewer.",
               {"type": "object", "required": ["entries", "reason", "owner_confirmation"], "additionalProperties": False,
                "properties": {"entries": {"type": "array", "minItems": 1,
                                           "items": {"type": "object", "required": ["slug"], "additionalProperties": False,
                                                     "properties": {"slug": {"type": "string", "minLength": 1},
                                                                    "successor": {"type": "string", "minLength": 1}}}},
                               "reason": {"type": "string", "minLength": 1}, "owner_confirmation": {"type": "string", "minLength": 1}}}),
}
READ_TOOLS = ("recall", "search", "types", "project_overview", "project_descriptions")


class MemoryApi:
    def __init__(self, config, store, ephemeral=None, reranker=None, snippets=None):
        self.config, self.store, self.reads = config, store, Reads(store, ephemeral, reranker, snippets)
        self.ephemeral = ephemeral

    def refresh_catalog(self):
        from .store import write_catalog
        projects = catalog_from_cli()
        if projects is not None:
            write_catalog(self.store.root, [name for name in projects if name != "global"])

    def call(self, name: str, arguments: dict):
        if name == "recall":
            return self.reads.recall(arguments.get("projects"), arguments.get("types"), arguments.get("query"), int(arguments.get("limit") or 10),
                                     arguments.get("rerank", True) is not False)
        if name == "rerank":
            return self.reads.rerank(str(arguments.get("query") or ""), arguments.get("documents"), int(arguments.get("budget_ms") or 0))
        if name == "search":
            return Search(self.reads).search(arguments)
        if name == "types":
            return {"types": self.reads.types()}
        if name == "project_overview":
            result = self.reads.project_overview(str(arguments.get("project") or ""))
            if result["status"] == "unknown_project":
                self.refresh_catalog()
                result = self.reads.project_overview(str(arguments.get("project") or ""))
            return result
        if name == "project_descriptions":
            return self.reads.project_descriptions(arguments.get("projects"))
        if name == "profile":
            return self.reads.profile()
        if name == "dream_start":
            return start_dream(self.config, self.ephemeral) if self.ephemeral else start_dream(self.config)
        if name == "dream_status":
            return DreamState(self.store.root).read()
        if name == "health":
            return {"ready": True, "projects": len(self.store.catalog())}
        if name == "forget":
            return forget(self.store, arguments)
        raise ValueError("Unknown memory tool")


def create_protocol_server(get_api, names=tuple(TOOLS)):
    server = Server("battuta-memory")

    @server.list_tools()
    async def list_tools():
        return [types.Tool(name="memory_" + name, description=TOOLS[name][0], inputSchema=TOOLS[name][1]) for name in names]

    @server.call_tool(validate_input=False)
    async def call_tool(name, arguments):
        short = name.removeprefix("memory_")
        try:
            if name != "memory_" + short or short not in names or not isinstance(arguments or {}, dict):
                raise ValueError("Unknown memory tool")
            data = await anyio.to_thread.run_sync(get_api().call, short, arguments or {})
            payload = {"ok": True, "data": data}
        except ValueError as error:
            payload = {"ok": False, "error": {"code": "invalid_request", "message": str(error)[:300]}}
        except Exception:
            payload = {"ok": False, "error": {"code": "backend_unavailable", "message": "Memory backend unavailable; retry later"}}
        return types.CallToolResult(isError=not payload["ok"], content=[types.TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
                                    structuredContent=payload)

    return server


def loopback_request(request) -> bool:
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
    origin = request.headers.get("origin")
    return host in LOOPBACK and (origin is None or urlsplit(origin).hostname in LOOPBACK)


def memory_mount(config, open_store, security, get_embedder, get_reranker=lambda: None, get_snippets=lambda: None):
    """Memory's routes and the context that runs them. open_store() is called at startup, after the parent loads the model."""
    holder = {}
    capture_limit = anyio.CapacityLimiter(MAX_INFLIGHT_CAPTURES)
    full = StreamableHTTPSessionManager(app=create_protocol_server(lambda: holder["api"]), json_response=True, security_settings=security)
    read = StreamableHTTPSessionManager(app=create_protocol_server(lambda: holder["api"], READ_TOOLS), json_response=True, stateless=True,
                                        security_settings=security)

    async def archive(request):
        if not loopback_request(request):
            return JSONResponse({"ok": False, "error": {"code": "forbidden", "message": "Loopback only"}}, status_code=403)
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/x-ndjson":
            return JSONResponse({"ok": False, "error": {"code": "invalid_request", "message": "Use application/x-ndjson"}}, status_code=415)
        body = await request.body()
        if len(body) > MAX_ARCHIVE_BYTES:
            return JSONResponse({"ok": False, "error": {"code": "invalid_request", "message": "Upload too large"}}, status_code=413)
        try:
            result = await anyio.to_thread.run_sync(ingest, holder["api"].store, body)
        except ValueError as error:
            return JSONResponse({"ok": False, "error": {"code": "invalid_request", "message": str(error)}}, status_code=400)
        return JSONResponse({"ok": True, "data": result})

    async def capture(request):
        if not loopback_request(request):
            return JSONResponse({"ok": False, "error": {"code": "forbidden", "message": "Loopback only"}}, status_code=403)
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return JSONResponse({"ok": False, "error": {"code": "invalid_request", "message": "Use application/json"}}, status_code=415)
        try:
            capture_limit.acquire_nowait()
        except anyio.WouldBlock:
            return JSONResponse({"ok": False, "error": {"code": "backend_unavailable", "message": "Memory backend busy"}}, status_code=503)
        try:
            return await capture_document(request)
        finally:
            capture_limit.release()

    async def capture_document(request):
        body = bytearray()
        async for part in request.stream():
            body.extend(part)
            if len(body) > MAX_DOCUMENT_REQUEST_BYTES:
                return JSONResponse({"ok": False, "error": {"code": "invalid_request", "message": "Upload too large"}}, status_code=413)
        try:
            document = json.loads(body)
            result = await anyio.to_thread.run_sync(holder["api"].ephemeral.put, document)
        except (ValueError, UnicodeError):
            return JSONResponse({"ok": False, "error": {"code": "invalid_request", "message": "Invalid document"}}, status_code=400)
        except Exception:
            return JSONResponse({"ok": False, "error": {"code": "backend_unavailable", "message": "Memory backend unavailable"}}, status_code=503)
        return JSONResponse({"ok": True, "data": result})

    @asynccontextmanager
    async def run():
        ephemeral = await anyio.to_thread.run_sync(EphemeralStore, config.data_dir / "ephemeral", get_embedder())
        api = MemoryApi(config, open_store(), ephemeral, get_reranker(), get_snippets())
        await anyio.to_thread.run_sync(api.refresh_catalog)
        holder["api"] = api
        try:
            async with full.run(), read.run():
                yield
        finally:
            holder.clear()

    routes = [Route("/mcp", endpoint=StreamableHTTPASGIApp(full)), Route("/mcp/read", endpoint=StreamableHTTPASGIApp(read)),
              Route("/archive", endpoint=archive, methods=["POST"]), Route("/ephemeral/documents", endpoint=capture, methods=["POST"])]
    return routes, run


def open_memory_store(config, embedder):
    """Open the memory store on a loaded embedder, binding memory's query task."""
    from .embedding import TaskEmbedder
    from .layout import initialize_store
    from .store import BattutaStore
    initialize_store(config.store_dir)
    store = BattutaStore(config.store_dir, embedder=TaskEmbedder(embedder))
    store.init()
    return store
