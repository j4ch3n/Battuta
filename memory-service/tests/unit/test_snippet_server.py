import pytest
from starlette.testclient import TestClient

from battuta_memory import server
from battuta_memory.config import MemoryConfig
from battuta_snippet.store import SnippetStore
from helpers import SnippetEmbedder

MCP_HEADERS = {"accept": "application/json, text/event-stream", "mcp-protocol-version": "2025-06-18"}
ADD = {"title": "Small steps", "summary": "Break agent work into small steps.", "useful_when": ["an agent keeps breaking the build"],
       "origin": "https://x.test/a", "doc_id": "0123456789abcdef", "markdown": "Keep each agent step small and verified."}


@pytest.fixture
def client(store, tmp_path, monkeypatch):
    monkeypatch.setattr(server, "catalog_from_cli", lambda *args, **kwargs: None)
    snippets = SnippetStore(tmp_path / "snippet", tmp_path / "vault/snippet", SnippetEmbedder())
    app = server.create_app(MemoryConfig(data_dir=tmp_path / "data"), lambda: store, open_snippets=lambda _store: snippets)
    with TestClient(app, base_url="http://127.0.0.1:8901") as client:
        yield client


def call(client, name, arguments):
    reply = client.post("/snippet/mcp", headers=MCP_HEADERS,
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}})
    return reply.json()["result"]["structuredContent"]


def test_lists_only_snippet_tools(client):
    reply = client.post("/snippet/mcp", headers=MCP_HEADERS, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    assert {tool["name"] for tool in reply.json()["result"]["tools"]} == {"snippet_add", "snippet_search", "snippet_read", "snippet_rebuild"}


def test_add_search_read_rebuild_round_trip(client):
    added = call(client, "snippet_add", ADD)["data"]
    [hit] = call(client, "snippet_search", {"query": "the agent keeps breaking the build", "limit": 1})["data"]["results"]
    assert hit["id"] == added["id"] and hit["matched"]["kind"] == "useful_when"
    assert call(client, "snippet_read", {"id": added["id"]})["data"]["passages"] == [ADD["markdown"]]
    assert call(client, "snippet_rebuild", {})["data"] == {"indexed": 1, "skipped": []}


@pytest.mark.parametrize("name,arguments", [
    ("snippet_add", {**ADD, "useful_when": []}),
    ("snippet_read", {"id": "missing"}),
    ("snippet_search", {"query": "x", "limit": "many"}),
    ("memory_recall", {"query": "x"}),
], ids=["add-invalid", "read-unknown", "search-bad-limit", "memory-tool-not-served"])
def test_errors_use_the_memory_envelope(client, name, arguments):
    result = call(client, name, arguments)
    assert result["ok"] is False and result["error"]["code"] == "invalid_request" and result["error"]["message"]


def test_memory_endpoint_does_not_serve_snippet_tools(client):
    reply = client.post("/mcp/read", headers=MCP_HEADERS, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    assert not {tool["name"] for tool in reply.json()["result"]["tools"]} & {"snippet_add", "snippet_search"}
