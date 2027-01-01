"""Unit fixtures stay inside battuta_artifacts: the sibling project registry is a contract-faithful fake."""

import json
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import click
import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

from battuta_artifacts.app import create_app
from battuta_artifacts.cli import main
from battuta_artifacts.registry import ArtifactError, Registry, migrate

APP_INIT = ("--vendor", "mermaid", "--kind", "app", "--gateway", "gdrive")
PRIVATE_BASE_URL = "https://artifacts.example.test/artifacts"
PUBLIC_BASE_URL = "https://example.test"
CLOUD_ENV = {"CLOUDFLARE_API_TOKEN": "token-secret-value", "CLOUDFLARE_ACCOUNT_ID": "account-test"}
RUM_TOKEN = "rum-test"


@pytest.fixture
def http(tmp_path):
    """A migrated registry with one published HTML bundle and an unregistered secret beside it."""
    root = tmp_path.resolve()
    db = root / "registry.sqlite3"
    source = root / "source"
    (source / "js").mkdir(parents=True)
    (source / "index.html").write_text('<script src="js/app.js"></script>')
    (source / "js/app.js").write_text("console.log('live')")
    (source / "secret.txt").write_text("private")
    migrate(db)
    registry = Registry(db)
    registry.register(slug="demo", title="Demo", description="Description", source_root=str(source), status="published",
                      entry_path="index.html", format="html",
                      files={"index.html": "text/html", "js/app.js": "text/javascript"})
    clients = []

    def client():
        clients.append(TestClient(create_app(db)))
        return clients[-1]

    def release():
        """Snapshot the working source as a new version and publish it, as build followed by publish."""
        current = registry.get("demo")
        registry.add_version("demo", source_root=current["source_root"], entry_path=current["entry_path"],
                             format=current["format"], files=current["files"], status="published")

    yield SimpleNamespace(root=root, db=db, source=source, registry=registry, client=client, release=release)
    for opened in clients:
        opened.close()


class Bundle:
    """CLI access to the `sizing` artifact of the `procurement` project under a temporary HOME."""

    def __init__(self, home, registry):
        self.home = home
        self.registry = registry
        self.project = home / ".battuta/projects/procurement"
        self.code = self.project / "code"
        self.directory = self.project / "artifacts/sizing"
        self.store = Registry(home / "registry.db")

    def command(self, *args, env=None):
        return CliRunner(env=env).invoke(main, [*args, "--json"])

    def init(self, *args):
        return self.command("init", "sizing", "--project", "procurement", "--title", 'VRAM <sizing> "guide"',
                            "--description", "Evidence & assumptions", *args)

    def build(self, *args):
        return self.command("build", "--project", "procurement", "--artifact", "sizing", *args)

    def publish(self, *args):
        return self.command("publish", "--project", "procurement", "--artifact", "sizing", *args,
                            env={"BATTUTA_PRIVATE_ARTIFACT_BASE_URL": "https://example.test/artifacts"})

    def get(self, path=""):
        with TestClient(create_app(self.store.path)) as client:
            return client.get("/artifacts/a/sizing/" + path)


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    """`procurement` resolves through a fake ProjectRegistry, exposed as `bundle.registry`."""
    home = tmp_path.resolve()
    for name, value in {"HOME": str(home), "BATTUTA_ARTIFACT_DB": str(home / "registry.db"),
                        "BATTUTA_PRIVATE_ARTIFACT_BASE_URL": "", "LINEAR_API_TOKEN": ""}.items():
        monkeypatch.setenv(name, value)
    projects = {"procurement": SimpleNamespace(name="procurement", root=home / ".battuta/projects/procurement",
                                               code=home / ".battuta/projects/procurement/code")}

    def load(name):
        if name not in projects:
            raise click.ClickException(f"Project not found: {name}")
        return projects[name]

    registry = MagicMock(name="ProjectRegistry")
    registry.return_value.load.side_effect = load
    # bundles binds the name at import; files and cli look it up on battuta_project.registry at call time.
    monkeypatch.setattr("battuta_artifacts.bundles.ProjectRegistry", registry)
    monkeypatch.setattr("battuta_project.registry.ProjectRegistry", registry)
    created = Bundle(home, registry)
    created.code.mkdir(parents=True)
    migrate(created.store.path)
    yield created
    # initialize installs the app's pnpm dependencies into its bundle directory; remove only that install.
    shutil.rmtree(created.directory / "node_modules", ignore_errors=True)


def write_build_output(cwd: Path) -> None:
    """What `vite build` leaves in a copy: the resolved worker config the CLI wrote, and two assets."""
    worker = cwd / ".cloudflare/output/v1/workers/default"
    (worker / "assets/assets").mkdir(parents=True)
    shutil.copyfile(cwd / ".battuta/cloudflare.json", worker / "worker.config.json")
    (cwd / ".cloudflare/output/config.json").write_text("{}")
    (worker / "assets/index.html").write_text("<!doctype html><body><div id=root></div></body>")
    (worker / "assets/assets/app.js").write_text("console.log('app')")


def _built_worker(cwd: Path) -> dict | None:
    path = cwd / ".cloudflare/output/v1/workers/default/worker.config.json"
    return json.loads(path.read_text()) if path.is_file() else None


class AppRunner:
    """Stands in for runner.run for app steps: records every call with the files and config its step sees,
    writes the build output at `vite build`, and fails one named step on request."""

    def __init__(self):
        self.calls = []
        self.fail_step = None
        self.fail_text = "boom"

    def reset(self):
        self.calls.clear()

    def __call__(self, args, *, cwd, env=None, step):
        cwd = Path(cwd)
        config = cwd / ".battuta/cloudflare.json"
        self.calls.append({
            "args": list(args), "cwd": cwd, "env": env, "step": step,
            "files": sorted(path.relative_to(cwd).as_posix() for path in cwd.rglob("*") if path.is_file()),
            "config": json.loads(config.read_text()) if config.is_file() else None,
            "worker": _built_worker(cwd),
        })
        if step == self.fail_step:
            raise ArtifactError(f"{step} failed: {self.fail_text}")
        if step == "vite build":
            write_build_output(cwd)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    def steps(self):
        return [call["step"] for call in self.calls]


@pytest.fixture
def app_runner(monkeypatch, tmp_path):
    """Fake pnpm/cf runner; build copies go to a scratch temp directory so tests can check nothing is left."""
    fake = AppRunner()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    fake.scratch = scratch
    with patch("battuta_artifacts.runner.run", side_effect=fake):
        yield fake


@pytest.fixture
def app(bundle, app_runner, monkeypatch, request):
    """The `sizing` app, private by default; parametrize indirectly with True for a public app on `blog`."""
    public = getattr(request, "param", False)
    for name, value in {"BATTUTA_PRIVATE_ARTIFACT_BASE_URL": PRIVATE_BASE_URL,
                        "BATTUTA_PUBLIC_ARTIFACT_BASE_URL": PUBLIC_BASE_URL,
                        "BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN": RUM_TOKEN, **CLOUD_ENV}.items():
        monkeypatch.setenv(name, value)
    settings = SimpleNamespace(domain="example.test")
    extra = ("--subdomain", "blog") if public else ()
    with patch("battuta_artifacts.cli.public_client", return_value=(settings, MagicMock(name="Cloudflare"))), \
            patch("battuta_artifacts.cli.host_taken", return_value=False):
        result = bundle.init(*APP_INIT, *extra)
    assert result.exit_code == 0, result.output
    app_runner.reset()
    return bundle
