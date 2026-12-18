import json
import os
import sqlite3
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from battuta_artifacts.deploy import collect_backend_sources
from battuta_artifacts.registry import ArtifactError, NotFound

PRIVATE_APP = ("--vendor", "mermaid", "--kind", "private-app", "--gateway", "gdrive")
STEPS = ("pnpm install", "typecheck", "backend tests", "wrangler dry run")
CREDENTIALS = ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID")
GENERATED_CONFIG = ".wrangler-battuta.jsonc"


class Recorder:
    """Stands in for runner.run: records each call and reads the generated config from the call's cwd."""

    def __init__(self):
        self.calls = []
        self.fail_step = None

    def __call__(self, args, *, cwd, env=None, step):
        config = Path(cwd) / GENERATED_CONFIG
        self.calls.append({"args": list(args), "cwd": Path(cwd), "env": env, "step": step,
                           "config": json.loads(config.read_text()) if config.exists() else None,
                           "config_path": config})
        if step == self.fail_step:
            raise ArtifactError(f"{step} failed: boom")
        return subprocess.CompletedProcess(args, 0, "", "")


@pytest.fixture
def recorder():
    fake = Recorder()
    with patch("battuta_artifacts.runner.run", side_effect=fake):
        yield fake


@pytest.fixture
def app(bundle, recorder):
    result = bundle.init(*PRIVATE_APP)
    assert result.exit_code == 0, result.output
    recorder.calls.clear()
    return bundle


def served_and_stored(store, slug, version):
    with sqlite3.connect(store.path) as db:
        return dict(db.execute("SELECT public_path, served FROM artifact_version_files WHERE artifact_id="
                               "(SELECT id FROM artifacts WHERE slug=?) AND version=?", (slug, version)).fetchall())


def test_build_snapshots_backend_sources_unserved_and_skips_generated_and_hidden_paths(app, tmp_path):
    api = app.directory / "api"
    for rel in ("node_modules/pkg/index.js", ".wrangler/tmp/x.js", "dist/out.js", ".env", "src/.secret.ts"):
        (api / rel).parent.mkdir(parents=True, exist_ok=True)
        (api / rel).write_text("x")
    outside = tmp_path / "outside.ts"
    outside.write_text("secret")
    os.symlink(outside, api / "src/linked.ts")

    result = app.build()

    assert result.exit_code == 0, result.output
    version = app.store.version("sizing", 2)
    root = Path(version["root"])
    assert (root / "api/src/index.ts").read_bytes() == (api / "src/index.ts").read_bytes()
    for rel in ("node_modules", ".wrangler", "dist", ".env", "src/.secret.ts", "src/linked.ts"):
        assert not (root / "api" / rel).exists()
    assert not any(path.startswith("api/") for path in version["files"])
    stored = served_and_stored(app.store, "sizing", 2)
    assert stored["api/src/index.ts"] == 0
    assert "api/node_modules/pkg/index.js" not in stored
    assert all(served == 0 for path, served in stored.items() if path.startswith("api/"))


def test_build_runs_checks_in_order_in_a_temporary_copy_without_credentials(app, recorder, monkeypatch):
    for name in CREDENTIALS:
        monkeypatch.setenv(name, "secret")

    result = app.build()

    assert result.exit_code == 0, result.output
    assert [call["step"] for call in recorder.calls] == list(STEPS)
    assert [call["args"] for call in recorder.calls] == [
        ["pnpm", "install", "--frozen-lockfile"],
        ["pnpm", "run", "typecheck"],
        ["pnpm", "run", "test"],
        ["pnpm", "exec", "wrangler", "deploy", "--dry-run", "-c", str(recorder.calls[3]["config_path"])],
    ]
    for call in recorder.calls:
        assert app.directory not in [call["cwd"], *call["cwd"].parents]
        assert call["cwd"].parent.name.startswith("battuta-deploy-")
        assert not call["cwd"].exists()
        assert not any(name in (call["env"] or {}) for name in CREDENTIALS)
    dry_run = recorder.calls[3]
    assert dry_run["env"]["WRANGLER_SEND_METRICS"] == "false"
    assert dry_run["config"]["vars"] == {"ACCESS_MODE": "preview"}
    assert "routes" not in dry_run["config"]
    assert dry_run["config"]["name"] == "battuta-app-sizing-api"


@pytest.mark.parametrize("step", STEPS)
def test_failing_step_discards_the_new_draft_and_keeps_the_previous_version(app, recorder, step):
    previous = app.store.version("sizing", 1)
    recorder.fail_step = step

    result = app.build()

    assert result.exit_code == 2, result.output
    assert step in result.output
    with pytest.raises(NotFound):
        app.store.version("sizing", 2)
    assert app.store.get("sizing")["latest_version"] == 1
    assert not (app.store.path.parent / "versions" / app.store.get("sizing")["id"] / "2").exists()
    assert Path(previous["root"]).is_dir()
    assert (Path(previous["root"]) / "index.html").exists()


def test_api_file_is_refused_before_any_version_is_written(app, recorder):
    result = app.build("--file", "api/src/index.ts")

    assert result.exit_code == 2, result.output
    with pytest.raises(NotFound):
        app.store.version("sizing", 2)
    assert recorder.calls == []


def test_missing_backend_wrangler_config_is_refused_before_any_version_is_written(app, recorder):
    (app.directory / "api/wrangler.jsonc").unlink()

    result = app.build()

    assert result.exit_code == 2, result.output
    assert "api/wrangler.jsonc" in result.output
    with pytest.raises(NotFound):
        app.store.version("sizing", 2)
    assert recorder.calls == []


def test_collector_requires_an_api_directory(tmp_path):
    with pytest.raises(ArtifactError, match="api/"):
        collect_backend_sources(tmp_path)
