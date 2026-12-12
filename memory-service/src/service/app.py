from contextlib import asynccontextmanager

from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette

from memory.server import memory_mount, open_memory_store
from snippet.server import open_snippet_store, snippet_mount


def create_app(config, load_embedder, open_memory=open_memory_store, open_snippets=open_snippet_store, load_reranker=lambda: None):
    """load_embedder() and load_reranker() run once at startup; both stores share the embedder. Injected so tests run without the models."""
    holder = {}
    security = TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*"],
                                         allowed_origins=[])
    memory_routes, run_memory = memory_mount(config, lambda: open_memory(config, holder["embedder"]), security, lambda: holder["embedder"],
                                             lambda: holder.get("reranker"), lambda: holder.get("snippets"))
    snippet_routes, run_snippets = snippet_mount(lambda: holder["snippets"], security)

    @asynccontextmanager
    async def lifespan(_app):
        holder["embedder"] = load_embedder()
        holder["reranker"] = load_reranker()
        # One snippet store serves both the /snippet/mcp route and memory_search, so both see the same index.
        holder["snippets"] = open_snippets(holder["embedder"])
        try:
            async with run_memory(), run_snippets():
                yield
        finally:
            holder.clear()

    return Starlette(routes=memory_routes + snippet_routes, lifespan=lifespan)
