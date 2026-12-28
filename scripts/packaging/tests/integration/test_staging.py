"""Staged bundles from the real bot setup are complete, private-free and relocatable."""

import json
import tarfile
import tomllib
from pathlib import Path

import click
import pytest

from battuta_packaging import bundle
from bot_setup.manifest import load_manifest
from skill_fixtures import manifest_text, write_delegate_templates, write_manifest

PROFILES = ("cos-bot", "manager-bot", "worker-coder", "worker-influencer", "worker-ml", "worker-researcher")
DELEGATING = ("worker-coder", "worker-ml", "worker-researcher")

pytestmark = pytest.mark.integration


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
    assert not list(target.rglob("*.ts"))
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
    with tarfile.open(archive, "w:gz") as output:
        for path in staged.iterdir():
            output.add(path, arcname=path.name)
    target = tmp_path / "install"
    bundle.extract_bundle(archive, target)
    assert (target / "bots/release.json").is_file()
    assert {path.name for path in target.iterdir()} == {"bots", "litellm-proxy"}
    assert (target / "litellm-proxy/config.yaml").is_file()
    assert not list((target / "bots").rglob("skills-hub"))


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
