"""Staged bundles from the real bot setup are complete, private-free and relocatable."""

import json
import shutil
import subprocess
import tarfile
import tomllib
from pathlib import Path
from types import SimpleNamespace

import click
import pytest

from battuta_packaging import bundle, runtime
from bot_setup.manifest import load_manifest
from skill_fixtures import manifest_text, write_delegate_templates, write_manifest

PROFILES = ("cos-bot", "manager-bot", "worker-coder", "worker-influencer", "worker-ml", "worker-researcher")
DELEGATING = ("worker-coder", "worker-ml", "worker-researcher")

pytestmark = pytest.mark.integration

REPO = Path(__file__).parents[4]
CARAVAN_NODE_MODULES = REPO / "battuta-caravan/node_modules"
# Runs in its own directory, outside the extracted release. It starts Caravan from the installed root on an ephemeral
# port, routes through the repository's loopback stub proxy helper, and prints what the proxy saw.
CARAVAN_DRIVER = """
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const [root, stubHelpers] = process.argv.slice(2);
const { startStubProxy } = await import(pathToFileURL(stubHelpers).href);
const { startCaravan } = await import(pathToFileURL(join(root, "battuta-caravan/src/startup.ts")).href);

const proxy = await startStubProxy();
const running = await startCaravan({ env: { BATTUTA_CARAVAN_PROXY_URL: proxy.url }, port: 0, log: () => {} });

async function read(url) {
  const response = await fetch(`http://127.0.0.1:${running.port}/read`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ url }),
  });
  return { status: response.status, body: await response.json() };
}

const listed = await read("https://x.com/example/status/1");
const before = proxy.seen.length;
const unlisted = await read("https://notx.com/example");
const unlistedRequests = proxy.seen.length - before;
const seen = [...proxy.seen];
await running.close();
await proxy.close();
process.stdout.write(JSON.stringify({ port: running.port, listed, unlisted, unlistedRequests, seen }));
"""


def _archive_from_stage(staged: Path, archive: Path) -> None:
    # Mirrors release-build.sh: the archive holds exactly the staged top-level entries.
    with tarfile.open(archive, "w:gz") as output:
        for path in sorted(staged.iterdir()):
            output.add(path, arcname=path.name)


@pytest.fixture
def source(tmp_path, monkeypatch):
    root = tmp_path / "source"
    root.mkdir()
    (root / ".node-version").write_text("24.21.0\n")
    (root / "LICENSE").write_text("repository license")
    (root / "RELEASE.md").write_text("[Setup](docs/setup.md)")
    (root / "docs").mkdir()
    (root / "docs/setup.md").write_text("setup")
    for name in ("litellm-proxy/config.yaml", "litellm-proxy/.env.example", "skills-hub/project-management/references/installation.md", "skills-hub/project-management/references/commands.md", "skills-hub/project-management/SKILL.md", ".agents/skills/battuta-setup/references/development.md", ".agents/skills/battuta-verify/references/checks.md", "memory-service/README.md"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("guide")
    (root / "package.json").write_text('{"packageManager":"pnpm@10.20.0"}')
    # Caravan ships its real source, manifest, lockfile and site map. Its tests, installed modules and other config never ship.
    caravan = root / "battuta-caravan"
    shutil.copytree(REPO / "battuta-caravan/src", caravan / "src")
    for name in ("package.json", "pnpm-lock.yaml", ".env.example"):
        shutil.copy2(REPO / "battuta-caravan" / name, caravan / name)
    (caravan / "tests").mkdir()
    (caravan / "tests/keep.test.ts").write_text("test only")
    (caravan / "node_modules/pkg").mkdir(parents=True)
    (caravan / "node_modules/pkg/index.js").write_text("module")
    (root / "config").mkdir()
    shutil.copy2(REPO / "config/battuta-caravan.yaml", root / "config/battuta-caravan.yaml")
    (root / "config/assignment-lifecycle.yaml").write_text("not shipped")
    (root / "bots").mkdir()
    (root / "bots/AGENTS_shared.md").write_text("shared")
    (root / "bots/AGENTS_worker.md").write_text("worker common")
    for name in ("agent-mail", "project-spec", "memory-client", "spark-client", "usage-report", "location-client", "assignment-watch", "bots/cos-bot", "bots/manager-bot", "assignment-worker"):
        path = root / name
        path.mkdir(parents=True, exist_ok=True)
        (path / "package.json").write_text('{"type":"module","dependencies":{}}')
        (path / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n")
        (path / "index.ts").write_text("export default () => {}")
    (root / "memory-client/dream-extension.ts").write_text("export default () => {}")
    (root / "memory-client/cos-stance.ts").write_text("export default () => {}")
    (root / "memory-client/sources-extension.ts").write_text("export default () => {}")
    (root / "memory-client/snippet-extension.ts").write_text("export default () => {}")
    for profile in PROFILES:
        path = root / "bots" / profile
        path.mkdir(parents=True, exist_ok=True)
        if profile.startswith("worker-"):
            write_manifest(path, "worker", ["research"], profile.removeprefix("worker-"), source=True)
            (path / "AGENTS_worker.md").write_text(profile)
        else:
            (path / "bot.toml").write_text(manifest_text(profile.removesuffix("-bot"), ["research"]))
            (path / "AGENTS_dedicated.md").write_text(profile)
        (path / ".pi").mkdir()
        (path / ".pi/auth.json").write_text("private-sentinel")
        (path / ".pi/settings.json").write_text('{"defaultModel":"private-model"}')
        (path / ".pi/web-search.json").write_text("{}")
        if profile == "cos-bot":
            (path / ".pi/telegram.json").write_text("{}")
        if profile in DELEGATING:
            (path / ".pi/mcp.json").write_text("{}")
            write_delegate_templates(path)
    skill = root / "skills-hub/research"
    skill.mkdir(parents=True)
    for name in ("SKILL.md", "LICENSE", "tools.md"):
        (skill / name).write_text(name)
    for name in {n for p in DELEGATING for n in tomllib.loads((root / "bots" / p / "bot.toml").read_text())["harness"]["skills"]}:
        harness_skill = root / "skills-hub" / name
        harness_skill.mkdir(exist_ok=True)
        if not (harness_skill / "SKILL.md").exists():
            (harness_skill / "SKILL.md").write_text("harness only")
    monkeypatch.setattr(bundle.subprocess, "check_output", lambda *args, **kwargs: "a" * 40)
    def compile_fixture(source, destination):
        outputs = []
        for profile in bundle.bot_profiles(destination):
            entries = json.loads((destination / "bots" / profile / ".pi/extension-build.json").read_text())
            outputs.extend(f"bots/{profile}/.pi/extensions/{entry['name']}/dist/index.js" for entry in entries)
            outputs.extend(
                f"bots/{profile}/.pi/extensions/assignment-worker/dist/{script}.js"
                for entry in entries
                if entry["name"] == "assignment-worker"
                for script in ("claude-proxy", "agy-proxy", "harness-launcher")
            )
        for relative in outputs:
            path = destination / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("export default function () {}")
    monkeypatch.setattr(bundle, "compile_bots", compile_fixture)
    return root


def test_staged_archive_separates_documentation_and_bots(source, tmp_path):
    target = tmp_path / "release"
    bundle.stage_bots(source, target, tag="v1.2.3", tool_version="1.2.3+gabc1234")
    assert (target / "RELEASE.md").is_file()
    assert (target / "docs/setup.md").read_text() == "setup"
    assert not (target / "skills-hub").exists()
    assert (target / ".agents/skills/battuta-setup/references/development.md").is_file()
    assert (target / "memory-service/README.md").is_file()
    assert {path.name for path in (target / "litellm-proxy").iterdir()} == {"config.yaml", ".env.example"}
    assert (target / "battuta-caravan/src/main.ts").is_file()
    assert (target / "battuta-caravan/package.json").is_file() and (target / "battuta-caravan/pnpm-lock.yaml").is_file()
    assert (target / "battuta-caravan/.env.example").is_file()
    assert not (target / "battuta-caravan/tests").exists()
    assert {path.name for path in (target / "config").iterdir()} == {"battuta-caravan.yaml"}
    assert (target / "bots/LICENSE").read_text() == "repository license"
    assert not list((target / "bots").rglob("skills-hub"))
    for profile in PROFILES:
        bot = target / "bots" / profile
        assert (bot / "AGENTS.md").is_file()
        assert (bot / ".pi/skills/research/LICENSE").read_text() == "LICENSE"
        assert not (bot / ".pi/auth.json").exists()
        settings = json.loads((bot / ".pi/settings.json").read_text())
        assert "extensions" not in settings
        entries = [entry.name for entry in load_manifest(bot / "bot.toml").extensions]
        assert {entry.name for entry in (bot / ".pi/extensions").iterdir()} == set(entries)
        for name in entries:
            package = bot / ".pi/extensions" / name
            assert (package / "dist/index.js").is_file()
            assert json.loads((package / "package.json").read_text())["pi"]["extensions"] == ["dist/index.js"]
        assert "defaultModel" not in settings
        assert "skills-hub" not in json.dumps(settings)
        assert not (bot / ".pi/skills/research").is_symlink()
        assert (bot / ".pi/skills/research/SKILL.md").read_text() == "SKILL.md"
        assert not any("pi-subagents" in package for package in settings["packages"])
        if profile.startswith("worker-"):
            assert not (bot / "abilities.json").exists()
            assert not (bot / ".pi/agents").exists()
        no_browser = ("manager-bot", "worker-influencer", "worker-ml")
        assert any("pi-browser-use" in package for package in settings["packages"]) == (profile not in no_browser)
        if profile not in no_browser:
            assert settings["pi-browser-use"]["headless"] is True
            assert "userDataDir" not in settings["pi-browser-use"]
        else:
            assert "pi-browser-use" not in settings
    assert {path.relative_to(target).parts[0] for path in target.rglob("*.ts")} == {"battuta-caravan"}
    assert not list(target.rglob("node_modules"))
    assert not list(target.rglob("extension-build.json"))
    moved = tmp_path / "relocated"
    target.rename(moved)
    bundle.validate_bundle(moved)
    (moved / "bots/worker-coder/.pi/skills/research/SKILL.md").unlink()
    with pytest.raises(click.ClickException):
        bundle.validate_bundle(moved)


def test_release_ships_private_templates_declared_in_manifests(source, tmp_path):
    target = tmp_path / "release"
    bundle.stage_bots(source, target, tag="v1.2.3", tool_version="1.2.3+gabc1234")
    assert (target / "bots/cos-bot/.pi/telegram.json").is_file()
    assert (target / "bots/cos-bot/.pi/web-search.json").is_file()
    assert not (target / "bots/worker-coder/.pi/mcp.json").exists()
    assert not (target / "bots/manager-bot/.pi/telegram.json").exists()


def test_stage_rejects_missing_required_private_template(source, tmp_path):
    (source / "bots/cos-bot/.pi/telegram.json").unlink()
    with pytest.raises(click.ClickException):
        bundle.stage_bots(source, tmp_path / "release", tag="v1.2.3", tool_version="1.2.3+gabc1234")


def test_bundled_workspace_dependencies_are_not_installed_at_runtime(source, tmp_path):
    manifest_path = source / "assignment-worker/package.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["dependencies"] = {"@battuta/agent-mail": "workspace:*", "typebox": "1.3.27"}
    manifest_path.write_text(json.dumps(manifest))
    target = tmp_path / "release"
    bundle.stage_bots(source, target, tag="v1.2.3", tool_version="1.2.3+gabc1234")
    for path in (
        target / "bots/worker-coder/package.json",
        target / "bots/worker-coder/.pi/extensions/assignment-worker/package.json",
    ):
        assert json.loads(path.read_text())["dependencies"] == {"typebox": "1.3.27"}


def test_memory_release_retains_workspace_overrides(source, tmp_path):
    root_manifest = source / "package.json"
    data = json.loads(root_manifest.read_text())
    data["pnpm"] = {"overrides": {"example": "1.2.3"}}
    root_manifest.write_text(json.dumps(data))
    target = tmp_path / "release"
    bundle.stage_bots(source, target, tag="v1.2.3", tool_version="1.2.3+gabc1234")
    paths = [
        package / "package.json"
        for package in (target / "bots/cos-bot/.pi/extensions").iterdir()
        if json.loads((package / "package.json").read_text()).get("pnpm")
    ]
    assert paths
    for path in paths:
        assert json.loads(path.read_text())["pnpm"]["overrides"] == {"example": "1.2.3"}


@pytest.mark.parametrize("profile", ["worker-coder", "worker-researcher", "worker-influencer"])
def test_worker_releases_ship_the_proxies_and_harness_launcher(source, tmp_path, profile):
    target = tmp_path / "release"
    bundle.stage_bots(source, target, tag="v1.2.3", tool_version="1.2.3+gabc1234")
    dist = target / f"bots/{profile}/.pi/extensions/assignment-worker/dist"
    assert (dist / "claude-proxy.js").is_file()
    assert (dist / "agy-proxy.js").is_file()
    assert (dist / "harness-launcher.js").is_file()


@pytest.mark.parametrize(
    "missing",
    ["claude-proxy.js", "agy-proxy.js", "harness-launcher.js", "index.js"],
    ids=["worker-proxy", "agy-proxy", "harness-launcher", "built-extension"],
)
def test_missing_worker_build_output_is_rejected(source, tmp_path, missing):
    target = tmp_path / "release"
    bundle.stage_bots(source, target, tag="v1.2.3", tool_version="1.2.3+gabc1234")
    (target / "bots/worker-coder/.pi/extensions/assignment-worker/dist" / missing).unlink()
    with pytest.raises(click.ClickException) as error:
        bundle.validate_bundle(target)
    assert missing in str(error.value.__cause__)


def test_extracts_only_bots_and_proxy_files_from_archive_with_documentation(source, tmp_path):
    staged = tmp_path / "staged"
    bundle.stage_bots(source, staged, tag="v1.2.3", tool_version="1.2.3+gabc1234")
    archive = tmp_path / "release.tar.gz"
    _archive_from_stage(staged, archive)
    target = tmp_path / "install"
    bundle.extract_bundle(archive, target)
    assert (target / "bots/release.json").is_file()
    assert {path.name for path in target.iterdir()} == {"bots", "litellm-proxy", "battuta-caravan", "config"}
    assert (target / "litellm-proxy/config.yaml").is_file()
    assert (target / "battuta-caravan/src/main.ts").is_file()
    assert (target / "battuta-caravan/package.json").is_file() and (target / "battuta-caravan/pnpm-lock.yaml").is_file()
    assert (target / "battuta-caravan/.env.example").is_file()
    assert {path.name for path in (target / "config").iterdir()} == {"battuta-caravan.yaml"}
    assert not (target / "battuta-caravan/node_modules").exists()
    assert not list((target / "bots").rglob("skills-hub"))


@pytest.mark.parametrize("missing", ["battuta-caravan/package.json", "battuta-caravan/pnpm-lock.yaml", "battuta-caravan/.env.example", "battuta-caravan/src/main.ts", "config/battuta-caravan.yaml"])
def test_release_without_a_caravan_file_is_invalid(source, tmp_path, missing):
    target = tmp_path / "release"
    bundle.stage_bots(source, target, tag="v1.2.3", tool_version="1.2.3+gabc1234")
    (target / missing).unlink()
    with pytest.raises(click.ClickException):
        bundle.validate_bundle(target)


@pytest.mark.skipif(not CARAVAN_NODE_MODULES.is_dir(), reason="battuta-caravan dependencies are not installed; run pnpm --dir battuta-caravan install --frozen-lockfile --ignore-workspace")
def test_extracted_release_starts_caravan_and_reads_only_through_the_proxy(source, tmp_path):
    staged = tmp_path / "release"
    bundle.stage_bots(source, staged, tag="v1.2.3", tool_version="1.2.3+gabc1234")
    archive = tmp_path / "release.tar.gz"
    _archive_from_stage(staged, archive)
    install = tmp_path / "install"
    bundle.extract_bundle(archive, install)
    # The checkout's frozen dependencies are linked, not fetched, so the run makes no network request.
    (install / "battuta-caravan/node_modules").symlink_to(CARAVAN_NODE_MODULES)
    driver = tmp_path / "caravan-driver.mjs"
    driver.write_text(CARAVAN_DRIVER)
    result = subprocess.run(
        ["node", str(driver), str(install), str(REPO / "battuta-caravan/tests/stub-proxy.ts")],
        capture_output=True, text=True, check=True, timeout=120,
    )
    observed = json.loads(result.stdout)
    assert observed["port"] != 8909
    assert observed["listed"]["status"] == 502
    assert observed["unlisted"]["status"] == 502 and "Refused" in observed["unlisted"]["body"]["error"]
    assert observed["unlistedRequests"] == 0
    assert observed["seen"] and all(entry.startswith("CONNECT ") for entry in observed["seen"])
    assert "CONNECT x.com:443" in observed["seen"]
    assert "FAKEPASS" not in result.stdout + result.stderr


def test_bundle_ships_base_beside_each_worker(source, tmp_path):
    target = tmp_path / "release"
    bundle.stage_bots(source, target, tag="v1.2.3", tool_version="1.2.3+gabc1234")
    assert bundle.bot_profiles(target) == sorted(PROFILES)
    assert not (target / "bots/worker-base").exists()
    for profile in PROFILES[2:]:
        bot = target / "bots" / profile
        assert tomllib.loads((bot / "bot.toml").read_text())["extends"] == "base.toml"
        assert (bot / "base.toml").read_text() == (source / "bots/worker-base/base.toml").read_text()
    moved = tmp_path / "relocated"
    target.rename(moved)
    bundle.validate_bundle(moved)


def test_influencer_archive_carries_no_caravan_path(source, tmp_path):
    staged = tmp_path / "release"
    bundle.stage_bots(source, staged, tag="v1.2.3", tool_version="1.2.3+gabc1234", deployment="influencer")
    archive = tmp_path / "influencer.tar.gz"
    _archive_from_stage(staged, archive)
    with tarfile.open(archive, "r:gz") as contents:
        names = contents.getnames()
    assert not [name for name in names if name.split("/")[0] in {"battuta-caravan", "config"} or name.endswith("battuta-caravan.yaml")]
    install = tmp_path / "install"
    bundle.extract_bundle(archive, install)
    assert not (install / "battuta-caravan").exists() and not (install / "config").exists()
    assert json.loads((install / "bots/release.json").read_text())["deployment"] == "influencer"


def test_influencer_install_runs_no_caravan_dependency_install(source, tmp_path, monkeypatch):
    staged = tmp_path / "release"
    bundle.stage_bots(source, staged, tag="v1.2.3", tool_version="1.2.3+gabc1234", deployment="influencer")
    archive = tmp_path / "influencer.tar.gz"
    _archive_from_stage(staged, archive)
    install = tmp_path / "install"
    bundle.extract_bundle(archive, install)
    commands = []

    def command(args, **kwargs):
        commands.append((list(args), kwargs.get("cwd")))
        if args[-1] == "--version":
            return SimpleNamespace(stdout=("v24.21.0" if str(args[0]).endswith("node") else "10.20.0") + "\n")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(runtime.subprocess, "run", command)
    monkeypatch.setattr(runtime.shutil, "which", lambda name, **kwargs: f"/tools/{name}")
    monkeypatch.setattr(runtime, "pin_defuddle", lambda bot, **kwargs: None)
    runtime.install_runtime(install, node=Path("/tools/node"))
    assert any(cwd == install / "bots/cos-bot" for _, cwd in commands)
    assert all(cwd != install / "battuta-caravan" for _, cwd in commands)


def test_influencer_root_carrying_caravan_files_is_invalid(source, tmp_path):
    target = tmp_path / "release"
    bundle.stage_bots(source, target, tag="v1.2.3", tool_version="1.2.3+gabc1234", deployment="influencer")
    (target / "battuta-caravan").mkdir()
    with pytest.raises(click.ClickException):
        bundle.validate_bundle(target)
