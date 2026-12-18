import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from battuta_artifacts.gateways import load_gateways, resource_path
from battuta_artifacts.registry import ArtifactError

STARTER = Path(__file__).parents[2] / "src/battuta_artifacts/starters/private-app"
APP_INDEX = STARTER / "index.js"
PRIVATE_APP = ("--vendor", "mermaid", "--kind", "private-app", "--gateway", "gdrive")


@pytest.fixture
def install():
    with patch("battuta_artifacts.runner.run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run:
        yield run


def test_private_app_init_creates_api_records_app_row_and_installs_frozen_lockfile(bundle, install):
    result = bundle.init(*PRIVATE_APP)

    assert result.exit_code == 0, result.output
    api = bundle.directory / "api"
    payload = json.loads(result.output)
    assert payload["worker_name"] == "battuta-app-sizing-api"
    assert payload["api_directory"] == str(api)
    assert payload["kind"] == "private-app"
    assert payload["gateways"] == ["gdrive"]
    assert (api / "package.json").read_bytes() == (STARTER / "api/package.json").read_bytes()
    assert (api / "src/gateways/gdrive.d.ts").read_bytes() == resource_path(load_gateways()["gdrive"].types).read_bytes()
    assert (bundle.directory / "index.js").read_bytes() == APP_INDEX.read_bytes()
    row = bundle.store.get("sizing")
    assert (row["kind"], row["gateways"], row["worker_name"]) == ("private-app", ["gdrive"], "battuta-app-sizing-api")
    install.assert_called_once_with(["pnpm", "install", "--frozen-lockfile"], cwd=api, step="pnpm install")


def test_static_init_keeps_static_kind_and_skips_the_runner(bundle, install):
    result = bundle.init("--vendor", "mermaid")

    assert result.exit_code == 0, result.output
    assert bundle.store.get("sizing")["kind"] == "static"
    assert not (bundle.directory / "api").exists()
    install.assert_not_called()


@pytest.mark.parametrize(
    "args",
    [("--vendor", "mermaid", "--gateway", "gdrive"), ("--vendor", "mermaid", "--kind", "static", "--gateway", "gdrive")],
    ids=["default-kind", "explicit-static"],
)
def test_gateway_is_refused_for_static_apps(bundle, install, args):
    result = bundle.init(*args)

    assert result.exit_code == 2, result.output
    assert not bundle.directory.exists()
    install.assert_not_called()


def test_private_app_without_gdrive_is_refused(bundle, install):
    result = bundle.init("--vendor", "mermaid", "--kind", "private-app")

    assert result.exit_code == 2, result.output
    assert not bundle.directory.exists()
    install.assert_not_called()


def test_runner_failure_removes_draft_and_registry_row(bundle, install):
    install.side_effect = ArtifactError("pnpm install failed: lockfile is out of date")

    result = bundle.init(*PRIVATE_APP)

    assert result.exit_code == 2, result.output
    assert not bundle.directory.exists()
    assert bundle.store.list() == []


def test_too_long_worker_name_is_refused_before_creating_a_draft(bundle, install):
    result = bundle.init(*PRIVATE_APP, "--slug", "a" * 48)

    assert result.exit_code == 2, result.output
    assert not bundle.directory.exists()
    assert bundle.store.list() == []
    install.assert_not_called()
