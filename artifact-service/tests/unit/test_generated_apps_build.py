import json
import os
import shutil
import subprocess

import pytest

from battuta_artifacts.bundles import initialize

CASES = [
    pytest.param((), False, id="storage"),
    pytest.param((), True, id="storage-database"),
    pytest.param(("auth",), False, id="storage-auth"),
    pytest.param(("auth",), True, id="storage-auth-database"),
]
STEPS = [
    ["pnpm", "install", "--frozen-lockfile"],
    ["pnpm", "run", "typecheck"],
    ["pnpm", "run", "test"],
    ["pnpm", "run", "build"],
]


@pytest.fixture
def app_install_removed(tmp_path):
    """Remove the copied app's pnpm install after the test, pass or fail; its sources stay in tmp_path."""
    yield
    shutil.rmtree(tmp_path / "app/node_modules", ignore_errors=True)


@pytest.mark.usefixtures("app_install_removed")
@pytest.mark.parametrize(("gateways", "database"), CASES)
def test_fresh_storage_app_installs_typechecks_tests_and_builds(bundle, tmp_path, gateways, database):
    if shutil.which("pnpm") is None:
        pytest.fail("pnpm is required for the generated-app build check")
    initialize(bundle.store, project="procurement", name="sizing", slug="sizing", title="VRAM sizing",
               description="Evidence and assumptions", vendors=(), kind="app", gateways=gateways,
               subdomain="sizing" if gateways else None, database=database, storage=True)

    app = tmp_path / "app"
    shutil.copytree(bundle.directory, app, ignore=shutil.ignore_patterns("node_modules"))
    config = tmp_path / "cloudflare.json"
    config.write_text(json.dumps({"name": "battuta-app-sizing", "workersDev": False, "previewUrls": False}))
    env = {name: value for name, value in os.environ.items() if not name.startswith("CLOUDFLARE_")}
    env |= {"CI": "true", "BATTUTA_CLOUDFLARE_CONFIG": str(config), "BATTUTA_BASE_PATH": "/artifacts/a/sizing/"}

    for args in STEPS:
        result = subprocess.run(args, cwd=app, env=env, check=False, capture_output=True, text=True)
        tail = "\n".join((result.stdout + result.stderr).splitlines()[-40:])
        assert result.returncode == 0, f"{' '.join(args)} failed:\n{tail}"
    assert (app / ".cloudflare/output/v1/workers/default/assets/index.html").is_file()
