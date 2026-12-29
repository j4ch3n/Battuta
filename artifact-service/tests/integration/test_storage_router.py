"""The generated storage app's file API, through the real app router.

A storage app is made with the real `init` (installs stubbed, as in test_preview_isolation). The test then runs
`pnpm install --frozen-lockfile` in that generated app folder, builds it, and serves it with `vite preview` (workerd,
simulated R2). It installs its own dependencies, so it needs no pre-installed starter node_modules. Requests go over
HTTP through the TanStack files/$ route, so the router's own rewriting of the key is part of what is tested.

No Cloudflare API is called: CI=true, the R2 binding and visibility variable are local, and every CLOUDFLARE_*, CF_*
and token variable is removed from the environment the child processes receive (including pnpm's).
"""

import json
import os
import socket
import subprocess
import time
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from click.testing import CliRunner

import battuta_artifacts
from battuta_artifacts.cli import main
from battuta_artifacts.registry import Registry, migrate

pytestmark = pytest.mark.integration

STARTER = Path(battuta_artifacts.__file__).parent / "starters" / "app"
PROJECT, ARTIFACT = "procurement", "sizing"
SAME_ORIGIN = {"Sec-Fetch-Site": "same-origin"}
# Every path here names an empty segment somewhere; the router drops or keeps the slash, and each must be refused.
REFUSED = ["files/reports/", "files/reports//", "files//a", "files/a//b", "files/a/", "files/reports%2F",
           "files/reports/%2F", "files/reports/.", "files/reports/%2e"]


def child_environment(home):
    """The environment for build and preview: no Cloudflare variable and no token, only a local LINEAR placeholder."""
    kept = {name: value for name, value in os.environ.items()
            if not name.startswith(("CLOUDFLARE_", "CF_")) and "TOKEN" not in name}
    return {**kept, "HOME": str(home), "CI": "true", "LINEAR_API_TOKEN": "",
            "BATTUTA_PRIVATE_ARTIFACT_BASE_URL": "https://example.test/artifacts"}


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def wait_ready(base, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urlopen(base + "/", timeout=5) as response:
                if response.status == 200:
                    return
        except OSError:
            pass
        time.sleep(1)
    pytest.fail(f"vite preview did not answer at {base} within {timeout}s")


def send(base, method, path, body=None):
    """(status, body text) for one request; a 4xx or 5xx reply is returned, not raised."""
    request = Request(base + "/" + path, data=body, method=method, headers=SAME_ORIGIN)
    try:
        with urlopen(request, timeout=30) as response:
            return response.status, response.read().decode(errors="replace")
    except HTTPError as error:
        return error.code, error.read().decode(errors="replace")


@pytest.fixture(scope="module")
def preview(tmp_path_factory):
    home = tmp_path_factory.mktemp("router").resolve()
    database = home / "registry.sqlite3"
    project = home / ".battuta/projects" / PROJECT
    (project / "code").mkdir(parents=True)
    (project / "project.yaml").write_text(
        json.dumps({"version": 1, "linear": {"project_id": None, "team_id": None}, "github": {"repository": None}}))
    env = {"HOME": str(home), "BATTUTA_ARTIFACT_DB": str(database), "LINEAR_API_TOKEN": "",
           "BATTUTA_PRIVATE_ARTIFACT_BASE_URL": "https://example.test/artifacts"}
    with pytest.MonkeyPatch.context() as patcher:
        for name, value in env.items():
            patcher.setenv(name, value)
        migrate(database)
        with patch("battuta_artifacts.runner.run"):  # No pnpm install here: dependencies are installed below.
            result = CliRunner().invoke(main, ["init", ARTIFACT, "--project", PROJECT, "--title", "Sizing",
                                               "--description", "Evidence", "--kind", "app", "--storage", "--json"])
        assert result.exit_code == 0, result.output
        item = Registry(database).project_artifact(PROJECT, ARTIFACT)
    assert item["has_storage"]
    folder = Path(item["source_root"])

    # Local bindings only: an R2 bucket with no name (simulated by workerd) and the private-app visibility marker.
    config = home / "cloudflare.json"
    config.write_text(json.dumps({"name": "router-test", "workersDev": False, "previewUrls": False,
                                  "env": {"FILES": {"type": "r2"},
                                          "BATTUTA_APP_VISIBILITY": {"type": "text", "value": "private"}}}))
    child = {**child_environment(home), "BATTUTA_CLOUDFLARE_CONFIG": str(config), "BATTUTA_BASE_PATH": "/"}

    # The generated app installs its own dependencies from its frozen lockfile, with the same cleaned environment.
    install = subprocess.run(["pnpm", "install", "--frozen-lockfile"], cwd=folder, env=child, capture_output=True,
                             text=True, timeout=900)
    if install.returncode:
        pytest.fail("pnpm install --frozen-lockfile failed in the generated app:\n"
                    + (install.stdout + install.stderr)[-3000:])
    vite = str(folder / "node_modules" / ".bin" / "vite")
    build = subprocess.run([vite, "build"], cwd=folder, env=child, capture_output=True, text=True, timeout=600)
    assert build.returncode == 0, (build.stdout + build.stderr)[-3000:]

    base = f"http://localhost:{free_port()}"
    log = (home / "preview.log").open("w")
    server = subprocess.Popen([vite, "preview", "--port", base.rsplit(":", 1)[1], "--strictPort"], cwd=folder,
                              env=child, stdout=log, stderr=subprocess.STDOUT)
    try:
        wait_ready(base)
        yield base
    finally:
        server.terminate()
        server.wait(timeout=30)
        log.close()


@pytest.fixture
def reports(preview):
    """A fresh 'reports' file with the content 'hello', so every case starts from the same file."""
    assert send(preview, "PUT", "files/reports", b"hello")[0] == 201
    return preview


@pytest.mark.parametrize("path", REFUSED)
@pytest.mark.parametrize("method", ["PUT", "GET", "DELETE"])
def test_empty_segment_is_refused_and_reports_is_unchanged(reports, method, path):
    body = b"X" if method == "PUT" else None
    status, text = send(reports, method, path, body)
    assert status == 400, (method, path, status, text[:200])
    assert json.loads(text) == {"error": "Invalid file key."}
    assert send(reports, "GET", "files/reports") == (200, "hello")
    assert send(reports, "GET", "files/a")[0] == 404  # Nothing was written under the name the slashes would give.


@pytest.mark.parametrize("key", ["a%20b", "my%25file", "u1/nested/key.txt", "files/a.txt"])
def test_normal_keys_round_trip(preview, key):
    assert send(preview, "PUT", "files/" + key, b"X")[0] == 201
    assert send(preview, "GET", "files/" + key) == (200, "X")
    assert send(preview, "DELETE", "files/" + key)[0] == 200
    assert send(preview, "GET", "files/" + key)[0] == 404


@pytest.mark.parametrize("path", ["files/", "files/?limit=2", "files"])
def test_list_forms_still_list(preview, path):
    status, text = send(preview, "GET", path)
    assert status == 200
    assert "files" in json.loads(text)
