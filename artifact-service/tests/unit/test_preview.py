import http.client
import json
import os
import signal
import socket
import threading
import time
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from click.testing import CliRunner

from battuta_artifacts import cli as cli_module
from battuta_artifacts.cli import main
from battuta_artifacts.models import assemble_files
from battuta_artifacts.preview import STATE_PATH, launch, make_server, serve_preview
from battuta_artifacts.registry import NotFound, Registry, migrate

PROJECT = "site"
NAME = "landing"
PAGE = b"<html><head></head><body><h1>Landing</h1></body></html>"
CSS = b"body { color: teal; }"


@pytest.fixture
def working(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(root))  # A child process must not read the host's project registry.
    monkeypatch.setattr("battuta_artifacts.files.allowed_link_root", lambda project: None)  # No project checkout.
    monkeypatch.setattr("battuta_artifacts.preview.allowed_link_root", lambda project: None)
    source = root / "source"
    source.mkdir()
    (source / "index.html").write_bytes(PAGE)
    (source / "style.css").write_bytes(CSS)
    (source / "extra.png").write_bytes(b"png")
    db = root / "registry.sqlite3"
    migrate(db)
    store = Registry(db)
    store.register(slug=NAME, title="Landing", description="Preview", status="draft", project=PROJECT, name=NAME,
                   **assemble_files(source, "index.html", ("style.css",)))
    monkeypatch.setenv("BATTUTA_ARTIFACT_DB", str(db))
    return SimpleNamespace(root=root, source=source, db=db, store=store)


def fetch(base, path, method="GET"):
    try:
        with urlopen(Request(base + path, method=method), timeout=5) as response:
            return response.status, response.headers, response.read()
    except HTTPError as error:
        return error.code, error.headers, error.read()


@pytest.fixture
def served(working):
    sock = socket.create_server(("127.0.0.1", 0))
    server = make_server(working.store, PROJECT, NAME, sock)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield SimpleNamespace(base=f"http://127.0.0.1:{sock.getsockname()[1]}", server=server)
    server.shutdown()
    server.server_close()
    thread.join(5)


@pytest.fixture
def preview_pids():
    pids = []
    yield pids
    for pid in pids:
        try:
            if os.waitpid(pid, os.WNOHANG) == (0, 0):  # Still running: stop it and reap it.
                os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)
        except ChildProcessError:
            pass  # Already reaped by the test.


def raw_get(port, path, host):
    """Send a request with exactly the given Host header, or none at all."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.putrequest("GET", path, skip_host=True)
    if host is not None:
        connection.putheader("Host", host)
    connection.endheaders()
    response = connection.getresponse()
    body = response.read()
    connection.close()
    return response.status, body


@pytest.mark.parametrize("path", ["/", STATE_PATH])
@pytest.mark.parametrize("host", ["evil.example:{port}", "127.0.0.1.evil.example:{port}", None])
def test_requests_for_foreign_or_missing_host_are_refused(served, path, host):
    port = int(served.base.rsplit(":", 1)[1])
    status, body = raw_get(port, path, host and host.format(port=port))

    assert status == 403
    assert STATE_PATH.encode() not in body


@pytest.mark.parametrize("host", ["127.0.0.1:{port}", "localhost:{port}"])
def test_loopback_host_names_are_served(served, host):
    port = int(served.base.rsplit(":", 1)[1])

    status, body = raw_get(port, "/style.css", host.format(port=port))

    assert (status, body) == (200, CSS)


def test_deregistered_artifact_mid_preview_is_404(served, working):
    working.store.deregister(NAME)

    status, _, body = fetch(served.base, "/")

    assert status == 404


def test_entry_is_served_with_reload_script_and_no_store(served):
    status, headers, body = fetch(served.base, "/")

    assert status == 200
    assert headers["Content-Type"] == "text/html"
    assert headers["Cache-Control"] == "no-store"
    assert STATE_PATH.encode() in body
    assert body.index(b"<script") < body.index(b"</body>")


def test_css_is_served_byte_for_byte_without_script(served):
    status, headers, body = fetch(served.base, "/style.css")

    assert (status, body) == (200, CSS)
    assert headers["Content-Type"] == "text/css"
    assert headers["Cache-Control"] == "no-store"
    assert STATE_PATH.encode() not in body


def test_editing_a_listed_file_changes_the_next_response_and_state(served, working):
    _, _, before = fetch(served.base, STATE_PATH)

    (working.source / "style.css").write_bytes(b"body { color: coral; }")

    _, _, body = fetch(served.base, "/style.css")
    _, _, after = fetch(served.base, STATE_PATH)
    assert body == b"body { color: coral; }"
    assert after != before


def test_file_added_to_the_list_is_served_without_restart(served, working):
    (working.source / "new.css").write_bytes(b"p{}")
    working.store.replace_files(NAME, **assemble_files(working.source, "index.html", ("style.css", "new.css")))

    status, _, body = fetch(served.base, "/new.css")

    assert (status, body) == (200, b"p{}")


def test_unlisted_file_is_404_naming_the_fix(served):
    status, headers, body = fetch(served.base, "/extra.png")

    assert status == 404
    assert headers["Content-Type"].startswith("text/plain")
    assert b"--file extra.png" in body


@pytest.mark.parametrize("path", ["/../registry.sqlite3", "/%2e%2e/registry.sqlite3", "/%2e%2e%2fregistry.sqlite3"])
def test_paths_outside_the_file_list_are_not_served(served, working, path):
    status, _, body = fetch(served.base, path)

    assert status == 404
    assert b"SQLite format" not in body


@pytest.mark.parametrize("damage", ["deleted", "symlinked"])
def test_listed_file_that_cannot_be_read_is_404_and_changes_state(served, working, damage):
    _, _, before = fetch(served.base, STATE_PATH)
    listed = working.source / "style.css"
    listed.unlink()
    if damage == "symlinked":
        secret = working.root / "secret.css"
        secret.write_bytes(b"secret")
        listed.symlink_to(secret)

    status, _, body = fetch(served.base, "/style.css")

    assert status == 404
    assert b"style.css" in body
    assert b"secret" not in body
    assert fetch(served.base, STATE_PATH)[2] != before


def test_serving_never_writes_source_files(served, working):
    before = {path.name: path.read_bytes() for path in working.source.iterdir()}

    for path in ["/", "/style.css", "/extra.png"]:
        fetch(served.base, path)

    assert {path.name: path.read_bytes() for path in working.source.iterdir()} == before


def test_head_returns_headers_without_body(served):
    status, headers, body = fetch(served.base, "/style.css", method="HEAD")

    assert (status, body) == (200, b"")
    assert headers["Content-Length"] == str(len(CSS))


def test_other_methods_are_refused(served):
    status, _, _ = fetch(served.base, "/", method="POST")

    assert status == 501


def test_serve_preview_exits_after_idle_even_while_state_is_polled(working):
    sock = socket.create_server(("127.0.0.1", 0))
    base = f"http://127.0.0.1:{sock.getsockname()[1]}"
    server = make_server(working.store, PROJECT, NAME, sock)
    worker = threading.Thread(target=serve_preview, args=(server, 0.2), daemon=True)
    worker.start()
    polls = 0
    deadline = time.monotonic() + 5
    while worker.is_alive() and time.monotonic() < deadline:
        try:
            fetch(base, STATE_PATH)
            polls += 1
        except OSError:
            pass
        time.sleep(0.02)

    worker.join(5)
    assert polls > 0
    assert not worker.is_alive()


def test_launch_rejects_an_unknown_artifact(working):
    with pytest.raises(NotFound):
        launch(PROJECT, "missing")


def test_launch_returns_at_once_with_a_detached_server(working, preview_pids):
    started = time.monotonic()
    info = launch(PROJECT, NAME, idle_seconds=2)
    preview_pids.append(info["pid"])

    assert time.monotonic() - started < 5
    assert info["pid"] != os.getpid()
    assert os.getsid(info["pid"]) == info["pid"] != os.getsid(0)
    status, _, body = fetch(info["url"], "")
    assert status == 200
    assert STATE_PATH.encode() in body


def test_launched_server_exits_after_idling(working, preview_pids):
    info = launch(PROJECT, NAME, idle_seconds=1)
    preview_pids.append(info["pid"])
    fetch(info["url"], "")

    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if os.waitpid(info["pid"], os.WNOHANG)[0] == info["pid"]:
            return
        time.sleep(0.1)
    pytest.fail("preview process was still running after it should have idled out")


@pytest.mark.parametrize("json_output", [True, False])
def test_preview_command_reports_the_started_server(monkeypatch, json_output):
    monkeypatch.setattr(cli_module, "launch", lambda project, artifact, port=0: {"url": "http://127.0.0.1:9/", "pid": 4242})
    args = ["preview", "--project", PROJECT, "--artifact", NAME, *(["--json"] if json_output else [])]

    result = CliRunner().invoke(main, args)

    assert result.exit_code == 0, result.output
    if json_output:
        assert json.loads(result.output) == {"ok": True, "url": "http://127.0.0.1:9/", "pid": 4242}
    else:
        assert result.output.strip() == "Preview: http://127.0.0.1:9/ (pid 4242)"


@pytest.mark.parametrize("name", ["CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN"])
def test_preview_child_does_not_inherit_public_credentials(working, monkeypatch, name):
    monkeypatch.setenv(name, "secret")
    spawned = {}

    def popen(args, **kwargs):
        spawned.update(kwargs)
        return SimpleNamespace(pid=1)

    monkeypatch.setattr("battuta_artifacts.preview.subprocess.Popen", popen)

    launch(PROJECT, NAME)

    assert name not in spawned["env"]
    assert "PATH" in spawned["env"]
