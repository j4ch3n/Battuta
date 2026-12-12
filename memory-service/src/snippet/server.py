"""MCP endpoint for snippets, served by the memory process at /snippet/mcp with memory's result envelope."""

import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
from mcp import types
from mcp.server.fastmcp.server import StreamableHTTPASGIApp
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.routing import Route

from .store import SnippetStore

STRING_LIST = {"type": "array", "items": {"type": "string"}}
MAX_FIND_QUERIES = 4
# Lowest vector similarity worth offering without a reranker; test_snippet_retrieval.py calibrates it (match 0.49, near miss 0.35).
FIND_FLOOR = 0.45
TOOLS = {
    "snippet_add": ("Save a reference snippet as an Obsidian note and index it. Saving the same origin again replaces it.",
                    {"type": "object", "additionalProperties": False, "required": ["title", "summary", "useful_when", "origin", "markdown"],
                     "properties": {"title": {"type": "string"}, "summary": {"type": "string"}, "useful_when": STRING_LIST,
                                    "origin": {"type": "string"}, "doc_id": {"type": "string"}, "markdown": {"type": "string"}}}),
    "snippet_search": ("Find saved snippets useful in a situation. Results carry a score, the matched line and the summary. "
                       "exact finds a quote or name in the saved text instead.",
                       {"type": "object", "additionalProperties": False,
                        "properties": {"query": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                                       "kinds": {"type": "array", "items": {"enum": ["useful_when", "summary", "chunk"]}},
                                       "exact": {"type": "string"}}}),
    "snippet_find": ("For CoS's pre-turn recall: snippets for several queries at once, keyword plus vector, with entity names matched by "
                     "keyword. A snippet qualifies on vector similarity or an entity match; exclude drops ids already shown.",
                     {"type": "object", "additionalProperties": False, "required": ["queries"],
                      "properties": {"queries": {**STRING_LIST, "minItems": 1, "maxItems": MAX_FIND_QUERIES},
                                     "entities": {**STRING_LIST, "maxItems": 5}, "exclude": {**STRING_LIST, "maxItems": 50},
                                     "limit": {"type": "integer", "minimum": 1, "maximum": 5}}}),
    "snippet_read": ("Read a snippet's source passages, the closest to query first, with its origin for citation.",
                     {"type": "object", "additionalProperties": False, "required": ["id"],
                      "properties": {"id": {"type": "string"}, "query": {"type": "string"},
                                     "limit": {"type": "integer", "minimum": 1, "maximum": 10}}}),
    "snippet_rebuild": ("Rebuild the snippet index from the vault notes.", {"type": "object", "properties": {}, "additionalProperties": False}),
}


def _strings(value, name, most, least=0) -> list[str]:
    value = [] if value is None else value
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{name} must be a list of strings")
    items = [item.strip() for item in value if item.strip()]
    if not least <= len(items) <= most:
        raise ValueError(f"{name} takes {least} to {most} non-empty strings")
    return items


def _limit(value, most) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= most:
        raise ValueError(f"limit must be 1 to {most}")
    return value


def call(store, name: str, arguments: dict):
    if name == "snippet_add":
        return store.add(arguments.get("title"), arguments.get("summary"), arguments.get("useful_when"), arguments.get("origin"),
                         arguments.get("doc_id"), arguments.get("markdown"))
    if name == "snippet_search":
        try:
            limit = int(arguments.get("limit") or 3)
        except (TypeError, ValueError):
            raise ValueError("limit must be an integer") from None
        return {"results": store.search(str(arguments.get("query") or ""), limit, arguments.get("kinds"), arguments.get("exact"))}
    if name == "snippet_find":
        return {"results": store.find(_strings(arguments.get("queries"), "queries", MAX_FIND_QUERIES, least=1),
                                      _strings(arguments.get("entities"), "entities", 5), _strings(arguments.get("exclude"), "exclude", 50),
                                      _limit(arguments.get("limit", 2), 5), FIND_FLOOR)}
    if name == "snippet_read":
        return store.read(str(arguments.get("id") or ""), arguments.get("query"), int(arguments.get("limit") or 2))
    if name == "snippet_rebuild":
        return store.rebuild()
    raise ValueError("Unknown snippet tool")


def create_snippet_server(get_store) -> Server:
    server = Server("battuta-snippet")

    @server.list_tools()
    async def list_tools():
        return [types.Tool(name=name, description=description, inputSchema=schema) for name, (description, schema) in TOOLS.items()]

    @server.call_tool(validate_input=False)
    async def call_tool(name, arguments):
        try:
            if not isinstance(arguments or {}, dict):
                raise ValueError("arguments must be an object")
            data = await anyio.to_thread.run_sync(call, get_store(), name, arguments or {})
            payload = {"ok": True, "data": data}
        except ValueError as error:
            payload = {"ok": False, "error": {"code": "invalid_request", "message": str(error)[:300]}}
        except Exception:
            payload = {"ok": False, "error": {"code": "backend_unavailable", "message": "Snippet backend unavailable; retry later"}}
        return types.CallToolResult(isError=not payload["ok"], content=[types.TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
                                    structuredContent=payload)

    return server


def snippet_mount(open_store, security):
    """The /snippet/mcp route and the context that runs it. open_store() is called at startup."""
    holder = {}
    manager = StreamableHTTPSessionManager(app=create_snippet_server(lambda: holder["store"]), json_response=True, stateless=True,
                                           security_settings=security)

    @asynccontextmanager
    async def run():
        holder["store"] = open_store()
        try:
            async with manager.run():
                yield
        finally:
            holder.clear()

    return [Route("/snippet/mcp", endpoint=StreamableHTTPASGIApp(manager))], run


def open_snippet_store(embedder, home: Path | None = None, env=os.environ) -> SnippetStore:
    """The index lives under ~/.battuta/snippet and the notes in the vault's snippet folder; no vault means saving fails clearly."""
    vault = (env.get("OBSIDIAN_FOLDER") or "").strip()
    return SnippetStore((home or Path.home()) / ".battuta/snippet", Path(vault) / "snippet" if vault else None, embedder)
