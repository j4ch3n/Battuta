"""Exercise the TypeScript capture client against the real memory HTTP and MCP routes."""

import os
import random
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from pytest_bdd import given, scenarios, then, when

from helpers import SnippetEmbedder, make_store, mounted
from memory import server
from memory.config import MemoryConfig

pytestmark = pytest.mark.integration
scenarios("features/ephemeral-http.feature")


@pytest.fixture
def memory_http(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "catalog_from_cli", lambda: None)
    config = MemoryConfig(data_dir=tmp_path / "data")
    store = make_store(tmp_path)
    app = mounted(lambda security: server.memory_mount(config, lambda: store, security, SnippetEmbedder))
    sock = socket.socket()
    ports = list(range(9000, 10000))
    random.shuffle(ports)
    for port in ports:
        try:
            sock.bind(("127.0.0.1", port))
            break
        except OSError:
            continue
    else:
        sock.close()
        pytest.fail("No free loopback port in the 9xxx range")
    sock.listen()
    http = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    thread = threading.Thread(target=http.run, kwargs={"sockets": [sock]})
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not http.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert http.started, "Memory service did not start"
        yield f"http://127.0.0.1:{port}"
    finally:
        http.should_exit = True
        thread.join(timeout=10)
        sock.close()
        assert not thread.is_alive(), "Memory service did not stop"


@given("an isolated memory service with a deterministic embedder")
def running_service(memory_http):
    return memory_http


@when("the TypeScript capture client sends a web result", target_fixture="client_result")
def capture_and_recall(memory_http, tmp_path):
    script = Path(__file__).with_name("ephemeral-http-client.mjs")
    return subprocess.run(
        ["node", "--import", str(script.with_name("typescript-loader.mjs")), str(script)],
        env={**os.environ, "BATTUTA_MEMORY_URL": f"{memory_http}/mcp",
             "AGENT_ROLE": "cos", "TEST_WORKSPACE": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@then("both memory endpoints recall the captured passage")
def recalled(client_result):
    assert client_result.returncode == 0, client_result.stderr
