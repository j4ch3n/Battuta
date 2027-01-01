"""The real battuta-project from this branch, run by the marketing read, so the `ads show --json` shape cannot drift from
what the read expects. The project is a temporary one in a temporary home. The artifact command and D1 are fakes. The
test skips when the project-context-cli environment is not installed."""

import os
from pathlib import Path

import pytest
from fakes import FakeCommand, FakeD1, make_app_database, write_settings_file

from battuta_marketing import env_file, landing

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_sockets")]

REPO = Path(__file__).resolve().parents[3]
REAL_PROJECT_CLI = REPO / "project-context-cli" / ".venv" / "bin" / "battuta-project"
PROJECT = "sample-shop"
SLUG = "sample-landing"


@pytest.fixture
def real_project_cli(cli_bin, monkeypatch):
    if not REAL_PROJECT_CLI.exists():
        pytest.skip("project-context-cli is not installed in its locked environment")
    # Literal dummy: the ads/landing read path makes no Linear call, so it never reaches the network.
    monkeypatch.setenv("LINEAR_API_TOKEN", "test-token")
    (cli_bin / "battuta-project").symlink_to(REAL_PROJECT_CLI)
    return cli_bin


def test_the_real_project_cli_gives_the_landing_slug_the_read_expects(real_project_cli, d1_database, tmp_path, monkeypatch):
    home = Path(os.environ["HOME"])
    folder = home / ".battuta" / "projects" / PROJECT
    (folder / "code").mkdir(parents=True)
    (folder / "project.yaml").write_text(
        f"version: 1\nads:\n  customer_id: '123-456-7890'\n  landing_slug: {SLUG}\n", encoding="utf-8"
    )
    write_settings_file(["BATTUTA_CLOUDFLARE_ACCOUNT_ID=acct-test-0001", "BATTUTA_CLOUDFLARE_D1_READ_TOKEN=read-only-token-test"])
    env_file.load()
    artifact = FakeCommand(real_project_cli, "battuta-artifact")
    artifact.answer(f"show --json -- {SLUG}", stdout='{"ok": true, "artifact": {"d1_database_id": "db-sample"}}')
    d1_database.databases["db-sample"] = make_app_database(tmp_path / "sample.sqlite3", ["ann@x.test", "bob@x.test"])

    result = landing.read_sign_ups(PROJECT, None)

    assert result.status == "READ"
    assert result.sign_ups == 2
    assert result.read_error is None
