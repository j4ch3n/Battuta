import html
import json
import os
import re
import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest

from battuta_artifacts import deploy
from battuta_artifacts.registry import NotFound

VISIBILITY = pytest.mark.parametrize("app", [False, True], indirect=True, ids=["private", "public"])
STEPS = ("pnpm install", "typecheck", "app tests", "vite build", "cf dry run")
CREDENTIALS = ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID")
RUM_TOKEN = "rum-test"  # the app fixture's token


def served_and_stored(store, slug, version):
    with sqlite3.connect(store.path) as db:
        return dict(db.execute("SELECT public_path, served FROM artifact_version_files WHERE artifact_id="
                               "(SELECT id FROM artifacts WHERE slug=?) AND version=?", (slug, version)).fetchall())


def working_rows(store, slug):
    with sqlite3.connect(store.path) as db:
        return [row[0] for row in db.execute("SELECT public_path FROM artifact_files WHERE artifact_id="
                                             "(SELECT id FROM artifacts WHERE slug=?) ORDER BY public_path", (slug,))]


@VISIBILITY
def test_build_runs_the_checks_in_order_in_a_copy_of_the_folder(app, app_runner):
    result = app.build()

    assert result.exit_code == 0, result.output
    assert app_runner.calls[0]["args"] == ["pnpm", "install", "--frozen-lockfile"]
    assert app_runner.steps() == list(STEPS)
    assert app_runner.calls[1]["args"] == ["pnpm", "run", "typecheck"]
    assert app_runner.calls[3]["args"] == ["pnpm", "run", "build"]
    assert app_runner.calls[4]["args"] == ["pnpm", "exec", "cf", "deploy", "--prebuilt", "--dry-run", "--provision=false"]
    for call in app_runner.calls:
        assert call["cwd"] != app.directory
        assert not call["cwd"].exists()
    assert list(app_runner.scratch.iterdir()) == []


@VISIBILITY
def test_build_env_strips_credentials_and_sets_the_battuta_values(app, app_runner):
    result = app.build()

    assert result.exit_code == 0, result.output
    env = app_runner.calls[0]["env"]
    assert not any(name in env for name in CREDENTIALS)
    assert env["CI"] == "true"
    assert env["BATTUTA_BASE_PATH"] == ("/" if app.store.get("sizing")["is_public"] else "/artifacts/a/sizing/")
    assert Path(env["BATTUTA_CLOUDFLARE_CONFIG"]).name == "cloudflare.json"
    assert app_runner.calls[0]["config"]["name"] == "battuta-app-sizing"


@pytest.mark.parametrize(("app", "expected"), [
    (False, {"triggers": [{"type": "fetch", "pattern": "artifacts.example.test/artifacts/a/sizing/_serverFn/*"}]}),
    (True, {"domains": ["blog.example.test"]}),
], indirect=["app"], ids=["private", "public"])
def test_build_config_routes_the_app_by_visibility(app, app_runner, expected):
    result = app.build()

    assert result.exit_code == 0, result.output
    config = app_runner.calls[0]["config"]
    assert {key: config[key] for key in expected} == expected
    assert config["env"]["GDRIVE"]["props"]["appId"] == "sizing"
    assert config["workersDev"] is False


def test_build_copies_only_source_files_outside_generated_hidden_and_linked_paths(app, app_runner, tmp_path):
    source = app.directory
    for rel in ("node_modules/pkg/index.js", "dist/out.js", ".env", "src/.secret.ts", "src/keep.ts"):
        (source / rel).parent.mkdir(parents=True, exist_ok=True)
        (source / rel).write_text("x")
    outside = tmp_path / "outside.ts"
    outside.write_text("secret")
    os.symlink(outside, source / "src/linked.ts")

    result = app.build()

    assert result.exit_code == 0, result.output
    seen = app_runner.calls[0]["files"]
    assert "src/keep.ts" in seen
    assert not any(path.startswith(("node_modules/", "dist/", ".env", "src/.secret", "src/linked")) for path in seen)
    stored = served_and_stored(app.store, "sizing", 2)
    assert "src/keep.ts" in stored
    assert not any(path.startswith(("node_modules/", "dist/", ".env", "src/.secret", "src/linked")) for path in stored)


def test_existing_build_folder_is_refused_before_anything_runs(app, app_runner):
    (app.directory / "_build").mkdir()

    result = app.build()

    assert result.exit_code == 2, result.output
    assert "_build" in result.output
    assert app_runner.calls == []
    with pytest.raises(NotFound):
        app.store.version("sizing", 2)


def test_file_option_is_refused_for_apps(app, app_runner):
    result = app.build("--file", "src/index.ts")

    assert result.exit_code == 2, result.output
    assert app_runner.calls == []
    assert app.store.get("sizing")["latest_version"] == 1


@pytest.mark.parametrize("step", STEPS)
def test_failing_step_is_named_and_adds_no_version(app, app_runner, step):
    app_runner.fail_step = step

    result = app.build()

    assert result.exit_code == 2, result.output
    assert step in result.output
    assert app.store.get("sizing")["latest_version"] == 1
    assert not (app.store.path.parent / "versions" / app.store.get("sizing")["id"] / "2").exists()
    assert list(app_runner.scratch.iterdir()) == []


@VISIBILITY
def test_version_layout_and_served_files_follow_visibility(app, app_runner):
    result = app.build()

    assert result.exit_code == 0, result.output
    version = app.store.version("sizing", 2)
    root = Path(version["root"])
    public = app.store.get("sizing")["is_public"]
    assert (root / "package.json").is_file()
    assert (root / "_build/site/index.html").is_file()
    assert (root / "_build/site/assets/app.js").is_file()
    assert (root / "_build/output/v1/workers/default/worker.config.json").is_file()
    assert (version["entry_path"], version["format"]) == ("package.json", "html")
    stored = served_and_stored(app.store, "sizing", 2)
    assert stored["package.json"] == 0
    assert stored["_build/output/v1/workers/default/worker.config.json"] == 0
    assert stored["_build/site/index.html"] == (0 if public else 1)
    assert version["files"] == ({} if public else {"_build/site/assets/app.js": "text/javascript",
                                                   "_build/site/index.html": "text/html"})


@VISIBILITY
def test_working_source_and_its_rows_are_unchanged(app, app_runner):
    before = sorted(path.relative_to(app.directory) for path in app.directory.rglob("*"))

    result = app.build()

    assert result.exit_code == 0, result.output
    assert sorted(path.relative_to(app.directory) for path in app.directory.rglob("*")) == before
    item = app.store.get("sizing")
    assert item["source_root"] == str(app.directory)
    assert working_rows(app.store, "sizing") == ["package.json"]


@pytest.mark.parametrize(("budget", "expected"), [(20 * 1024 * 1024, 0), (1, 1)], ids=["within", "above"])
def test_build_warns_above_the_static_budget_without_failing(app, app_runner, monkeypatch, budget, expected):
    monkeypatch.setattr(deploy, "STATIC_BUDGET_BYTES", budget)

    result = app.build("--json")

    assert result.exit_code == 0, result.output
    assert len(json.loads(result.output)["warnings"]) == expected
    assert app.store.get("sizing")["latest_version"] == 2


def beacon_tokens(page: str) -> list[str]:
    return [json.loads(html.unescape(value))["token"] for value in re.findall(r"data-cf-beacon='([^']*)'", page)]


@pytest.mark.parametrize(("app", "expected"), [(False, []), (True, [RUM_TOKEN])], indirect=["app"],
                         ids=["private", "public"])
def test_public_app_pages_carry_the_analytics_beacon(app, app_runner, expected):
    result = app.build()

    assert result.exit_code == 0, result.output
    root = Path(app.store.version("sizing", 2)["root"])
    for page in ("_build/site/index.html", "_build/output/v1/workers/default/assets/index.html"):
        text = (root / page).read_text()
        assert beacon_tokens(text) == expected
        assert text.endswith("</body>")


@pytest.mark.parametrize("app", [True], indirect=True, ids=["public"])
@pytest.mark.parametrize("token", ["", "  "], ids=["unset", "blank"])
def test_public_app_build_needs_the_analytics_token(app, app_runner, monkeypatch, token):
    monkeypatch.setenv("BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN", token)

    result = app.build()

    assert result.exit_code == 2, result.output
    assert "BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN" in result.output
    assert app_runner.calls == []
    assert app.store.get("sizing")["latest_version"] == 1


def test_private_app_build_does_not_need_an_analytics_token(app, app_runner, monkeypatch):
    monkeypatch.delenv("BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN", raising=False)

    assert app.build().exit_code == 0


@pytest.mark.parametrize("app", [True], indirect=True, ids=["public"])
def test_public_app_page_without_a_body_end_fails_the_build(app, app_runner):
    def run(args, *, cwd, env=None, step):
        done = app_runner(args, cwd=cwd, env=env, step=step)
        if step == "vite build":
            (Path(cwd) / ".cloudflare/output/v1/workers/default/assets/index.html").write_text("<div id=root></div>")
        return done

    with patch("battuta_artifacts.runner.run", side_effect=run):
        result = app.build()

    assert result.exit_code == 2, result.output
    assert "closing body tag" in result.output
    assert app.store.get("sizing")["latest_version"] == 1
