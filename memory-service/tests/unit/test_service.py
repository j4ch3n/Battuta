import ast
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from memory import server as memory_server
from memory.config import MemoryConfig
from service.app import create_app
from snippet.store import SnippetStore
from helpers import SnippetEmbedder

MCP_HEADERS = {"accept": "application/json, text/event-stream", "mcp-protocol-version": "2025-06-18"}
SRC = Path(__file__).resolve().parents[2] / "src"


def tools(client, path):
    reply = client.post(path, headers=MCP_HEADERS, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    return {tool["name"] for tool in reply.json()["result"]["tools"]}


def test_one_model_load_serves_both_parts(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_server, "catalog_from_cli", lambda *args, **kwargs: None)
    loaded, opened = [], {}

    def load():
        loaded.append(SnippetEmbedder())
        return loaded[-1]

    def open_snippets(embedder):
        opened["snippets"] = embedder
        return SnippetStore(tmp_path / "snippet", None, embedder)

    app = create_app(MemoryConfig(data_dir=tmp_path / "data"), load, open_snippets=open_snippets)
    with TestClient(app, base_url="http://127.0.0.1:8901") as client:
        memory, snippets = tools(client, "/mcp/read"), tools(client, "/snippet/mcp")
    assert len(loaded) == 1 and opened["snippets"] is loaded[0]
    assert "memory_recall" in memory and not any(name.startswith("snippet_") for name in memory)
    assert snippets == {"snippet_add", "snippet_search", "snippet_find", "snippet_read", "snippet_rebuild"}


@pytest.mark.parametrize("package,forbidden", [
    ("memory", {"snippet", "service"}),
    ("snippet", {"memory", "service"}),
    ("embedding", {"memory", "snippet", "service"}),
    ("retrieval", {"memory", "snippet", "service"}),
])
def test_parts_do_not_import_each_other_or_the_parent(package, forbidden):
    imported = set()
    for path in (SRC / package).rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported.add(node.module.split(".")[0])
    assert not imported & forbidden
