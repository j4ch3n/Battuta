import http.client
import json
import os
import signal
import socket
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from battuta_artifacts import preview
from battuta_artifacts.gateways import load_gateways, resource_path
from battuta_artifacts.preview import (
    backend_env,
    free_port,
    launch,
    make_server,
    prepare_app_preview,
    serve_with_backend,
    start_backend,
    stop_backend,
)
from battuta_artifacts.registry import Registry

PRIVATE_APP = ("--vendor", "mermaid", "--kind", "private-app", "--gateway", "gdrive")
PROJECT = "procurement"
NAME = "sizing"
ACCESS_VARS = ("BATTUTA_PRIVATE_ARTIFACT_ACCESS_TEAM_DOMAIN", "BATTUTA_PRIVATE_ARTIFACT_ACCESS_AUD")
CREDENTIAL_VARS = ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN")


def listen_temp() -> socket.socket:
    """Claim a listening socket in the 9xxx range that is reserved for temporary servers."""
    for port in range(9000, 10000):
        try:
            return socket.create_server(("127.0.0.1", port))
        except OSError:
            continue
    raise RuntimeError("no free port in 9000-9999")


def serve_on(sock, handler):
    server = ThreadingHTTPServer(sock.getsockname(), handler, bind_and_activate=False)
    server.socket.close()
    server.socket = sock
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def call(base, method, path, body=None, headers=None):
    try:
        with urlopen(Request(base + path, data=body, method=method, headers=headers or {}), timeout=5) as response:
            return response.status, response.headers, response.read()
    except HTTPError as error:
        return error.code, error.headers, error.read()


@pytest.fixture
def private(bundle):
    with patch("battuta_artifacts.runner.run", return_value=subprocess.CompletedProcess([], 0, "", "")):
        result = bundle.init(*PRIVATE_APP)
    assert result.exit_code == 0, result.output
    return bundle


@pytest.fixture
def item(private):
    return private.store.project_artifact(PROJECT, NAME)


@pytest.fixture
def start_upstream():
    """Echo upstream: reports method, path, body and X-Probe; answers 404 for paths containing `missing`."""

    class Echo(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            """Quiet test output."""

        def _echo(self):
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.dumps({"method": self.command, "path": self.path, "body": self.rfile.read(length).decode(),
                                  "probe": self.headers.get("X-Probe")}).encode()
            self.send_response(404 if "missing" in self.path else 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_PUT = do_POST = do_PATCH = do_DELETE = _echo

    servers = []

    def start():
        sock = listen_temp()
        servers.append(serve_on(sock, Echo))
        return sock.getsockname()[1]

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture
def start_preview(private):
    servers = []

    def start(backend_port=None):
        sock = listen_temp()
        server = make_server(private.store, PROJECT, NAME, sock, backend_port=backend_port)
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{sock.getsockname()[1]}"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_api_requests_round_trip_through_the_backend(start_preview, start_upstream, method):
    base = start_preview(backend_port=start_upstream())
    body = b'{"x":1}' if method == "PUT" else None

    status, headers, data = call(base, method, "/api/items?limit=2", body, headers={"X-Probe": "1"})

    assert status == 200
    assert headers["Content-Type"] == "application/json"
    assert headers["Cache-Control"] == "no-store"
    assert json.loads(data) == {"method": method, "path": "/api/items?limit=2",
                                "body": body.decode() if body else "", "probe": "1"}


def test_upstream_error_status_and_body_pass_through(start_preview, start_upstream):
    base = start_preview(backend_port=start_upstream())

    status, headers, data = call(base, "GET", "/api/missing")

    assert status == 404
    assert json.loads(data)["path"] == "/api/missing"


@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_unreachable_backend_is_502(start_preview, method):
    base = start_preview(backend_port=free_port())

    status, _, data = call(base, method, "/api/items", b"{}" if method == "PUT" else None)

    assert (status, data) == (502, b"backend is not running\n")


@pytest.mark.parametrize("path", ["/", "/index.html"])
def test_writes_outside_api_are_405(start_preview, start_upstream, path):
    base = start_preview(backend_port=start_upstream())

    status, _, _ = call(base, "PUT", path, b"x")

    assert status == 405


def test_write_with_foreign_host_is_403(start_preview, start_upstream):
    base = start_preview(backend_port=start_upstream())
    port = int(base.rsplit(":", 1)[1])
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request("PUT", "/api/items", body=b"{}", headers={"Host": f"evil.example:{port}"})

    assert connection.getresponse().status == 403
    connection.close()


@pytest.mark.parametrize("method", ["PUT", "POST"])
def test_static_preview_still_refuses_writes(start_preview, method):
    base = start_preview(backend_port=None)

    status, _, _ = call(base, method, "/api/items", b"{}")

    assert status == 501


def test_static_preview_treats_api_paths_as_plain_files(start_preview):
    base = start_preview(backend_port=None)

    status, _, data = call(base, "GET", "/api/items")

    assert status == 404
    assert b"not in the artifact's file list" in data


def test_prepare_writes_hidden_app_config_without_routes(private, item):
    configs = prepare_app_preview(item)

    api = private.directory / "api"
    app_config = json.loads((api / ".wrangler-battuta.jsonc").read_text())
    assert configs[0] == api / ".wrangler-battuta.jsonc"
    assert configs[0].name.startswith(".")  # Hidden, so builds never collect it.
    assert "routes" not in app_config
    assert app_config["vars"]["ACCESS_MODE"] == "preview"
    assert {service["props"]["appId"] for service in app_config["services"]} == {f"{NAME}-dev"}


def test_prepare_writes_gateway_stand_in_beside_its_types(private, item):
    configs = prepare_app_preview(item)

    gateway = load_gateways()["gdrive"]
    gateway_dir = private.directory / "api" / ".battuta-preview" / "gdrive"
    assert configs[1:] == [gateway_dir / "wrangler.jsonc"]
    assert (gateway_dir / "fake.ts").read_bytes() == resource_path(gateway.fake).read_bytes()
    assert (gateway_dir / "types.d.ts").read_bytes() == resource_path(gateway.types).read_bytes()
    stand_in = json.loads((gateway_dir / "wrangler.jsonc").read_text())
    assert (stand_in["name"], stand_in["main"]) == (gateway.service, "fake.ts")


def test_prepare_regenerates_gateway_directory_each_launch(private, item):
    prepare_app_preview(item)
    stale = private.directory / "api" / ".battuta-preview" / "gdrive" / "stale.ts"
    stale.write_text("old")

    prepare_app_preview(item)

    assert not stale.exists()


def test_backend_command_loads_every_config_on_loopback(private, item, monkeypatch):
    spawned = {}

    def popen(command, **kwargs):
        spawned.update(command=command, **kwargs)
        return SimpleNamespace(pid=1)

    monkeypatch.setattr("battuta_artifacts.preview.subprocess.Popen", popen)
    for name in CREDENTIAL_VARS + ACCESS_VARS:
        monkeypatch.setenv(name, "secret")
    configs = prepare_app_preview(item)

    start_backend(private.directory / "api", configs, 9123, backend_env())

    command = spawned["command"]
    assert command[:4] == ["pnpm", "exec", "wrangler", "dev"]
    assert [command[i + 1] for i, arg in enumerate(command) if arg == "-c"] == [str(path) for path in configs]
    assert command[command.index("--ip") + 1] == "127.0.0.1"
    assert command[command.index("--port") + 1] == "9123"
    assert spawned["cwd"] == private.directory / "api"
    assert not set(CREDENTIAL_VARS + ACCESS_VARS) & set(spawned["env"])
    assert spawned["env"]["WRANGLER_SEND_METRICS"] == "false"


def test_serve_with_backend_starts_on_a_9xxx_port_and_stops_it_when_idle(private, monkeypatch):
    started = {}
    signals = []

    class Backend:
        pid = 4321

        def wait(self, timeout=None):
            return 0

    backend = Backend()
    monkeypatch.setattr(preview.os, "killpg", lambda pid, signum: signals.append((pid, signum)))

    def fake_start(api, configs, port, env):
        started.update(port=port, configs=configs, env=env)
        return backend

    monkeypatch.setattr(preview, "start_backend", fake_start)
    for name in CREDENTIAL_VARS + ACCESS_VARS:
        monkeypatch.setenv(name, "secret")

    serve_with_backend(private.store, PROJECT, NAME, listen_temp(), idle_seconds=0.2)

    assert 9000 <= started["port"] <= 9999
    assert started["configs"][0].name == ".wrangler-battuta.jsonc"
    assert not set(CREDENTIAL_VARS + ACCESS_VARS) & set(started["env"])
    assert signals == [(4321, signal.SIGTERM)]


def test_stop_backend_kills_the_group_when_it_ignores_terminate(monkeypatch):
    signals = []
    monkeypatch.setattr(preview.os, "killpg", lambda pid, signum: signals.append((pid, signum)))

    class Stubborn:
        pid = 4321

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired("wrangler", timeout)

    stop_backend(Stubborn())

    assert signals == [(4321, signal.SIGTERM), (4321, signal.SIGKILL)]


def test_stop_backend_ignores_a_group_that_already_exited(monkeypatch):
    def gone(pid, signum):
        raise ProcessLookupError

    monkeypatch.setattr(preview.os, "killpg", gone)

    class Exited:
        pid = 4321

        def wait(self, timeout=None):
            return 0

    stop_backend(Exited())


def test_backend_runs_in_its_own_process_group(private, item, monkeypatch):
    spawned = {}
    monkeypatch.setattr("battuta_artifacts.preview.subprocess.Popen", lambda command, **kwargs: spawned.update(kwargs))

    start_backend(private.directory / "api", prepare_app_preview(item), 9123, backend_env())

    assert spawned["start_new_session"] is True


def test_launch_strips_access_vars_and_reports_the_api_url(private, monkeypatch):
    for name in CREDENTIAL_VARS + ACCESS_VARS:
        monkeypatch.setenv(name, "secret")
    spawned = {}

    def popen(args, **kwargs):
        spawned.update(kwargs)
        return SimpleNamespace(pid=1)

    monkeypatch.setattr("battuta_artifacts.preview.subprocess.Popen", popen)

    info = launch(PROJECT, NAME)

    assert info["api_url"] == f"{info['url']}api/"
    assert not set(CREDENTIAL_VARS + ACCESS_VARS) & set(spawned["env"])
    assert spawned["env"].get("PATH") == os.environ.get("PATH")
