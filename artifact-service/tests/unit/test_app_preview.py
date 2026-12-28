import json
import os
import signal
import socket
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

import pytest

from battuta_artifacts import deploy, preview
from battuta_artifacts.deploy import CloudflareCredentials, base_path
from battuta_artifacts.gateways import load_gateways, resource_path
from battuta_artifacts.preview import (
    app_env,
    free_port,
    launch,
    make_server,
    prepare_app_preview,
    serve_app,
    start_app,
    stop_backend,
    supervise_app,
)
from battuta_artifacts.registry import Registry

APP_OPTIONS = ("--vendor", "mermaid", "--kind", "app", "--gateway", "gdrive")
PROJECT = "procurement"
NAME = "sizing"
CREDENTIAL_VARS = ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN")


def listen_temp() -> socket.socket:
    """Claim a listening socket in the 9xxx range that is reserved for temporary servers."""
    for port in range(9000, 10000):
        try:
            return socket.create_server(("127.0.0.1", port))
        except OSError:
            continue
    raise RuntimeError("no free port in 9000-9999")


def call(base, method, path):
    try:
        with urlopen(Request(base + path, method=method), timeout=5) as response:
            return response.status, response.headers, response.read()
    except HTTPError as error:
        return error.code, error.headers, error.read()


@pytest.fixture
def private(bundle):
    with patch("battuta_artifacts.runner.run", return_value=subprocess.CompletedProcess([], 0, "", "")):
        result = bundle.init(*APP_OPTIONS)
    assert result.exit_code == 0, result.output
    return bundle


@pytest.fixture
def item(private):
    return private.store.project_artifact(PROJECT, NAME)


@pytest.fixture
def clock():
    """Fake monotonic clock; sleeping advances it, so supervision runs without real waiting."""

    class Clock:
        now = 0.0

        def __call__(self):
            return self.now

        def sleep(self, seconds):
            self.now += seconds

    return Clock()


class FakeVite:
    """Stands in for the vite Popen; poll() reports exit once the fake clock reaches exit_at."""

    pid = 4321

    def __init__(self, clock, exit_at=None):
        self.clock, self.exit_at = clock, exit_at

    def poll(self):
        if self.exit_at is not None and self.clock.now >= self.exit_at:
            return 0
        return None

    def wait(self, timeout=None):
        return 0


@pytest.fixture
def group_signals(monkeypatch):
    signals = []
    monkeypatch.setattr(preview.os, "killpg", lambda pid, signum: signals.append((pid, signum)))
    return signals


@pytest.fixture
def start_preview(private):
    servers = []

    def start():
        sock = listen_temp()
        server = make_server(private.store, PROJECT, NAME, sock)
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{sock.getsockname()[1]}"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("gateways", [[], ["gdrive"], ["auth"]])
def test_prepare_writes_dev_config_without_routes(item, gateways):
    item = {**item, "gateways": gateways}

    config, _ = prepare_app_preview(item)

    assert config == Path(item["source_root"]) / ".battuta" / "cloudflare.json"
    data = json.loads(config.read_text())
    assert "triggers" not in data
    assert "domains" not in data
    assert all(binding["props"]["appId"] == f"{NAME}-dev" for binding in data["env"].values())


@pytest.mark.parametrize("gateways", [[], ["gdrive"], ["auth"]])
def test_auxiliary_lists_one_stand_in_per_gateway(item, gateways):
    item = {**item, "gateways": gateways}

    _, auxiliary = prepare_app_preview(item)

    entries = json.loads(auxiliary.read_text())
    assert [entry["config"]["name"] for entry in entries] == [load_gateways()[name].service for name in gateways]
    for name in gateways:
        gateway = load_gateways()[name]
        directory = Path(item["source_root"]) / ".battuta" / "gateways" / name
        assert (directory / "fake.ts").read_bytes() == resource_path(gateway.fake).read_bytes()
        assert (directory / "types.d.ts").read_bytes() == resource_path(gateway.types).read_bytes()
        assert entries[0]["config"]["entrypoint"] == str(directory / "fake.ts")
        assert entries[0]["config"]["compatibilityDate"] == "2025-09-02"


def test_prepare_regenerates_gateway_stand_ins_each_launch(item):
    prepare_app_preview(item)
    stale = Path(item["source_root"]) / ".battuta" / "gateways" / "gdrive" / "stale.ts"
    stale.write_text("old")

    prepare_app_preview(item)

    assert not stale.exists()


@pytest.mark.parametrize("public, base", [(False, "/artifacts/a/sizing/"), (True, "/")])
def test_app_env_strips_credentials_and_sets_preview_variables(monkeypatch, public, base):
    for name in CREDENTIAL_VARS:
        monkeypatch.setenv(name, "secret")

    env = app_env(Path("/work/.battuta/cloudflare.json"), Path("/work/.battuta/auxiliary.json"), base,
                  Path("/fresh-home"))

    assert not set(CREDENTIAL_VARS) & set(env)
    assert env["BATTUTA_CLOUDFLARE_CONFIG"] == "/work/.battuta/cloudflare.json"
    assert env["BATTUTA_AUXILIARY_WORKERS"] == "/work/.battuta/auxiliary.json"
    assert env["BATTUTA_BASE_PATH"] == base
    assert env["CI"] == "true"


def test_cf_fetch_switch_is_set_for_the_preview_vite_process_only(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_CF_FETCH_ENABLED", "true")  # Stripped by the filter, then set again for vite.
    credentials = CloudflareCredentials(account_id="account", api_token="token")

    preview_env = app_env(Path("/work/c.json"), Path("/work/a.json"), "/", Path("/fresh-home"))
    monkeypatch.delenv("CLOUDFLARE_CF_FETCH_ENABLED")
    build_env = deploy._build_env()
    publish_env = deploy._cloud_env(credentials)

    assert preview_env["CLOUDFLARE_CF_FETCH_ENABLED"] == "false"
    assert "CLOUDFLARE_CF_FETCH_ENABLED" not in build_env
    assert "CLOUDFLARE_CF_FETCH_ENABLED" not in publish_env
    assert "CLOUDFLARE_CF_FETCH_ENABLED" not in os.environ  # The host process is untouched.


def test_start_app_runs_vite_on_loopback_in_its_own_group(monkeypatch, tmp_path):
    spawned = {}

    def popen(command, **kwargs):
        spawned.update(command=command, **kwargs)
        return SimpleNamespace(pid=1)

    monkeypatch.setattr("battuta_artifacts.preview.subprocess.Popen", popen)

    start_app(tmp_path, 9123, {"CI": "true"})

    assert spawned["command"] == ["pnpm", "exec", "vite", "dev", "--host", "127.0.0.1", "--port", "9123",
                                  "--strictPort"]
    assert spawned["cwd"] == tmp_path
    assert spawned["env"] == {"CI": "true"}
    assert spawned["start_new_session"] is True


def test_start_app_keeps_vite_output_in_a_log_the_preview_reports(monkeypatch, tmp_path):
    seen = {}

    def popen(command, **kwargs):
        seen.update(kwargs)
        seen["log_during_start"] = kwargs["stdout"].name
        return SimpleNamespace(pid=1)

    monkeypatch.setattr("battuta_artifacts.preview.subprocess.Popen", popen)

    start_app(tmp_path, 9123, {"CI": "true"})

    assert seen["stderr"] == subprocess.STDOUT
    assert seen["log_during_start"] == str(tmp_path / ".battuta" / "preview" / "vite.log")
    assert (tmp_path / ".battuta" / "preview" / "vite.log").exists()


def test_launch_app_reports_the_vite_log_path(private, monkeypatch):
    monkeypatch.setattr("battuta_artifacts.preview.subprocess.Popen",
                        lambda args, **kwargs: SimpleNamespace(pid=1))

    info = launch(PROJECT, NAME)

    assert info["log"] == str(Path(private.store.project_artifact(PROJECT, NAME)["source_root"])
                              / ".battuta" / "preview" / "vite.log")


def test_supervise_stops_the_group_when_the_lifetime_passes(clock, group_signals):
    process = FakeVite(clock)

    supervise_app(process, lifetime=10, clock=clock, sleep=clock.sleep)

    assert clock.now >= 10
    assert group_signals == [(4321, signal.SIGTERM)]


def test_supervise_returns_when_vite_exits_first(clock, group_signals):
    process = FakeVite(clock, exit_at=3)

    supervise_app(process, lifetime=1800, clock=clock, sleep=clock.sleep)

    assert clock.now == 3
    assert group_signals == [(4321, signal.SIGTERM)]


def test_serve_app_starts_vite_with_the_app_base_path(private, monkeypatch, clock, group_signals):
    started = {}

    def fake_start(folder, port, env):
        started.update(folder=folder, port=port, env=env)
        return FakeVite(clock, exit_at=0)

    monkeypatch.setattr(preview, "start_app", fake_start)

    serve_app(private.store, PROJECT, NAME, 9123, lifetime=1800)

    assert started["port"] == 9123
    assert started["folder"] == Path(private.store.project_artifact(PROJECT, NAME)["source_root"])
    assert started["env"]["BATTUTA_BASE_PATH"] == base_path(NAME, public=False)


def test_serve_app_starts_vite_with_a_fresh_config_directory_and_no_saved_login(
        private, monkeypatch, tmp_path, clock, group_signals):
    saved_token = "saved-login-token"
    home = tmp_path / "saved-home"
    for login in (home / ".wrangler" / "config" / "default.toml",
                  home / ".config" / ".wrangler" / "config" / "default.toml"):
        login.parent.mkdir(parents=True)
        login.write_text(f'oauth_token = "{saved_token}"\n')
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    for name in ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_AUTH_PROFILE", "WRANGLER_API_TOKEN", "CF_API_TOKEN"):
        monkeypatch.setenv(name, saved_token)
    started = {}

    def fake_start(folder, port, env):
        fresh = Path(env["HOME"])
        started.update(env=env, fresh=fresh, files=[p for p in fresh.rglob("*") if p.is_file()])
        return FakeVite(clock, exit_at=0)

    monkeypatch.setattr(preview, "start_app", fake_start)

    serve_app(private.store, PROJECT, NAME, 9123, lifetime=1800)

    env, fresh = started["env"], started["fresh"]
    assert fresh != home and not fresh.is_relative_to(home)
    assert Path(env["XDG_CONFIG_HOME"]).is_relative_to(fresh)
    assert started["files"] == []  # The saved login files are not there to read.
    assert saved_token not in env.values()
    tooling = [name for name in env if name.startswith(("CLOUDFLARE_", "WRANGLER_", "CF_"))]
    assert tooling == ["CLOUDFLARE_CF_FETCH_ENABLED"]  # Only the switch that turns the Request.cf fetch off.
    assert not fresh.exists()  # Removed once the preview ends.


@pytest.mark.parametrize("public, base", [(False, "/artifacts/a/sizing/"), (True, "/")])
def test_launch_app_returns_a_9xxx_vite_url_with_the_base_path(private, monkeypatch, public, base):
    original = Registry.project_artifact
    monkeypatch.setattr(Registry, "project_artifact",
                        lambda self, project, artifact: {**original(self, project, artifact), "is_public": public})
    for name in CREDENTIAL_VARS:
        monkeypatch.setenv(name, "secret")
    spawned = {}

    def popen(args, **kwargs):
        spawned.update(args=args, **kwargs)
        return SimpleNamespace(pid=1)

    monkeypatch.setattr("battuta_artifacts.preview.subprocess.Popen", popen)

    info = launch(PROJECT, NAME)

    parts = urlsplit(info["url"])
    assert 9000 <= parts.port <= 9999
    assert info["url"] == f"http://127.0.0.1:{parts.port}{base}"
    assert spawned["args"][spawned["args"].index("--vite-port") + 1] == str(parts.port)
    assert info["pid"] == 1
    assert not set(CREDENTIAL_VARS) & set(spawned["env"])


def test_stop_backend_kills_the_group_when_it_ignores_terminate(monkeypatch):
    signals = []
    monkeypatch.setattr(preview.os, "killpg", lambda pid, signum: signals.append((pid, signum)))

    class Stubborn:
        pid = 4321

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired("vite", timeout)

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


def test_free_port_is_inside_the_preview_range():
    assert 9000 <= free_port() <= 9999


@pytest.mark.parametrize("method", ["PUT", "POST"])
def test_static_preview_still_refuses_writes(start_preview, method):
    base = start_preview()

    status, _, _ = call(base, method, "/api/items")

    assert status == 501


def test_static_preview_treats_api_paths_as_plain_files(start_preview):
    base = start_preview()

    status, _, data = call(base, "GET", "/api/items")

    assert status == 404
    assert b"not in the artifact's file list" in data


@pytest.mark.parametrize("database", [False, True], ids=["no-database", "database"])
def test_prepare_binds_the_local_database_only_for_apps_with_one(item, database):
    item = {**item, "gateways": [], "has_database": database}

    config, _ = prepare_app_preview(item)

    assert ("DB" in json.loads(config.read_text())["env"]) == database


@pytest.mark.parametrize("storage", [False, True], ids=["no-storage", "storage"])
def test_prepare_binds_a_nameless_local_bucket_only_for_apps_with_storage(item, storage, monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError("preview made a cloud call")

    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket.socket, "connect", no_network)
    for name in CREDENTIAL_VARS:
        monkeypatch.delenv(name, raising=False)
    item = {**item, "gateways": [], "has_storage": storage}

    config, _ = prepare_app_preview(item)

    env = json.loads(config.read_text())["env"]
    assert ("FILES" in env) == storage
    if storage:
        assert env["FILES"] == {"type": "r2"}
