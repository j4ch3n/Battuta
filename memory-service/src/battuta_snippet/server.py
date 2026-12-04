"""MCP endpoint for snippets, served by the memory process at /snippet/mcp with memory's result envelope."""

import json

import anyio
from mcp import types
from mcp.server.lowlevel import Server

STRING_LIST = {"type": "array", "items": {"type": "string"}}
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
    "snippet_read": ("Read a snippet's source passages, the closest to query first, with its origin for citation.",
                     {"type": "object", "additionalProperties": False, "required": ["id"],
                      "properties": {"id": {"type": "string"}, "query": {"type": "string"},
                                     "limit": {"type": "integer", "minimum": 1, "maximum": 10}}}),
    "snippet_rebuild": ("Rebuild the snippet index from the vault notes.", {"type": "object", "properties": {}, "additionalProperties": False}),
}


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
