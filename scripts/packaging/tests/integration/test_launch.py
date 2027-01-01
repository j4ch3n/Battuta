"""Launch a harmless Node entry point, never a real bot or model."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.parse import unquote

import click
import pytest

from bot_setup.manifest import load_manifest
from skill_fixtures import manifest_text, write_delegate_templates, write_manifest

PROFILES = ("cos-bot", "manager-bot", "worker-coder", "worker-influencer")

pytestmark = pytest.mark.integration


@pytest.fixture
def installed(tmp_path):
    root, home = tmp_path / "install", tmp_path / "home"
    node = Path(shutil.which("node")).resolve()
    for profile in PROFILES:
        bot = root / "bots" / profile
        (bot / ".pi/skills").mkdir(parents=True, exist_ok=True)
        if profile.startswith("worker-"):
            write_manifest(bot, "worker", [], profile.removeprefix("worker-"))
        else:
            (bot / "bot.toml").write_text(manifest_text(profile.removesuffix("-bot"), []))
        manifest = load_manifest(bot / "bot.toml")
        for name in manifest.harness.skills if manifest.harness else []:
            (bot / ".harness-skills" / name).mkdir(parents=True)
            (bot / ".harness-skills" / name / "SKILL.md").write_text(name)
        if profile == "worker-coder":
            write_delegate_templates(bot)
        for extension in manifest.extensions:
            package = bot / ".pi/extensions" / extension.name
            (package / "dist").mkdir(parents=True)
            (package / "dist/index.js").write_text("export default () => {}")
            if extension.name == "assignment-worker":
                (package / "dist/claude-proxy.js").write_text("")
                (package / "dist/agy-proxy.js").write_text("")
                (package / "dist/harness-launcher.js").write_text("")
            (package / "package.json").write_text("{}")
            (package / "pnpm-lock.yaml").write_text("")
        (bot / "AGENTS.md").write_text("instructions")
        (bot / ".pi/settings.json").write_text("{}")
        if profile == "cos-bot":
            (bot / ".pi/telegram.json").write_text("{}")
        cli = bot / "node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js"
        cli.parent.mkdir(parents=True)
        cli.write_text('console.log(JSON.stringify({cwd:process.cwd(),env:process.env,args:process.argv.slice(2)}))')
        package = bot / ".pi/npm/node_modules/@example/extension/package.json"
        package.parent.mkdir(parents=True)
        package.write_text('{"name":"@example/extension","version":"1.2.3"}')
    version = subprocess.check_output([str(node), "--version"], text=True).strip().removeprefix("v")
    (root / "bots/release.json").write_text(json.dumps({"node": version, "deployment": "main", "skills": {p: [] for p in PROFILES}, "packages": {p: ["npm:@example/extension@1.2.3"] for p in PROFILES}}))
    (root / "bots/runtime.json").write_text(json.dumps({"node": str(node)}))
    # A release carries the Caravan reader beside the bots, and bundle validation requires its files.
    (root / "battuta-caravan/src").mkdir(parents=True)
    (root / "battuta-caravan/src/main.ts").write_text("")
    (root / "battuta-caravan/package.json").write_text("{}")
    (root / "battuta-caravan/pnpm-lock.yaml").write_text("")
    (root / "battuta-caravan/.env.example").write_text("")
    (root / "config").mkdir()
    (root / "config/battuta-caravan.yaml").write_text("")
    env = tmp_path / ".env.prod"
    env.write_text("BATTUTA_WORKER_1_TYPE=coder\nBATTUTA_WORKER_2_TYPE=influencer\nSUPABASE_URL=https://example.com\nSUPABASE_SECRET_KEY=private-key\nLINEAR_API_TOKEN=private-linear\nCOS_TELEGRAM_TOKEN=private-telegram\nSPARK_LOCAL_TOKEN=private-spark\n")
    for name in ("cos-bot", "manager-bot", "worker-1", "worker-2"):
        pi = home / ".battuta/pi-bots" / name / ".pi"
        pi.mkdir(parents=True)
        (pi / "mcp.json").write_text("{}")
        if name.startswith("worker-"):
            (pi / "harness-mcp.json").write_text('{"servers": []}')
        if name not in ("manager-bot", "worker-2"):
            (pi / "browser-research").mkdir(mode=0o700)
            (pi / "settings.json").write_text(json.dumps({"pi-browser-use": {
                "userDataDir": str(pi / "browser-research"), "executablePath": "${CHROME_PATH}",
                "autoConnect": False, "isolated": False, "browserUrl": "", "wsEndpoint": "",
                "session": {"enabled": False}, "extraArgs": [],
            }}))
        if name == "cos-bot":
            (pi / "telegram.json").write_text("{}")
    binary = home / "bin"
    binary.mkdir(parents=True)
    chromium = binary / "chromium-browser"
    chromium.write_text("#!/bin/sh\nexit 99\n")
    chromium.chmod(0o700)
    adb = binary / "adb"
    adb.write_text("#!/bin/sh\nprintf 'device\\n'\n")
    adb.chmod(0o700)
    (home / ".battuta/browser-screenshot").mkdir(mode=0o700)
    return root, home, env, node


@pytest.mark.parametrize("bot", ["cos-bot", "manager-bot", "worker-1", "worker-2"])
def test_launch_cwd_private_state_and_credentials(installed, bot):
    root, home, env_file, node = installed
    with env_file.open("a") as stream:
        stream.write("BATTUTA_PROJECTS_ROOT_HEADER=must-not-override-derived-root\n")
        stream.write("BATTUTA_WORKER_TYPE=must-not-override\n")
    if bot in ("manager-bot", "worker-2"):
        (home / "bin/chromium-browser").unlink()
    inherited = {key: value for key, value in os.environ.items() if key != "PI_AGY_HOME"}
    result = subprocess.run([sys.executable, "-m", "battuta_packaging.cli", "run-bot", "--root", str(root), "--bot", bot, "--env-file", str(env_file), "--node", str(node), "--mode", "service"], env={**inherited, "HOME": str(home), "PATH": str(home / "bin") + os.pathsep + os.environ["PATH"]}, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    assert unquote(output["env"]["BATTUTA_PROJECTS_ROOT_HEADER"]) == str(home / ".battuta/projects")
    assert output["cwd"] == str(root / "bots" / ("worker-influencer" if bot == "worker-2" else "worker-coder" if bot.startswith("worker-") else bot))
    assert output["env"]["PI_CODING_AGENT_DIR"] == str(home / ".battuta/pi-bots" / bot / ".pi")
    assert any("TELEGRAM" in key for key in output["env"]) == (bot == "cos-bot")
    assert output["env"]["LINEAR_API_TOKEN"] == "private-linear"
    if bot.startswith("worker-"):
        assert output["env"]["BATTUTA_WORKER_TYPE"] == ("influencer" if bot == "worker-2" else "coder")
    assert "--session-dir" in output["args"]
    assert "--offline" in output["args"]
    if bot not in ("manager-bot", "worker-2"):
        assert output["env"]["CHROME_PATH"] == str(home / "bin/chromium-browser")


@pytest.mark.parametrize("damage", ["incomplete", "missing", "wrong-version"])
def test_launch_rejects_incomplete_packages_without_installing(installed, damage):
    root, home, env_file, node = installed
    package = root / "bots/worker-coder/.pi/npm/node_modules/@example/extension/package.json"
    if damage == "incomplete":
        (root / "bots/runtime.json").unlink()
    elif damage == "missing":
        package.unlink()
    else:
        package.write_text('{"name":"@example/extension","version":"0.0.1"}')
    result = subprocess.run([sys.executable, "-m", "battuta_packaging.cli", "run-bot", "--root", str(root), "--bot", "worker-1", "--env-file", str(env_file), "--node", str(node), "--mode", "service"], env={**os.environ, "HOME": str(home)}, capture_output=True, text=True)
    assert result.returncode != 0
    assert "install-runtime" in result.stderr
    assert result.stdout == ""
    assert package.exists() == (damage != "missing")


def test_nested_worker_runtime_directory_retains_logical_identity(installed):
    root, home, env_file, node = installed
    profile = root / "bots/worker-coder"
    manifest = profile / "base.toml"
    manifest.write_text(manifest.read_text().replace(
        'pi_coding_agent_dir = "{instance}/.pi"',
        'pi_coding_agent_dir = "{instance}/runtime/.pi"',
    ))
    private = home / ".battuta/pi-bots/worker-1"
    (private / "runtime").mkdir()
    (private / ".pi").rename(private / "runtime/.pi")
    (private / "runtime/.pi/settings.json").unlink()
    result = subprocess.run(
        [sys.executable, "-m", "battuta_packaging.cli", "run-bot", "--root", str(root),
         "--bot", "worker-1", "--env-file", str(env_file), "--node", str(node), "--mode", "service"],
        env={**os.environ, "HOME": str(home), "PATH": str(home / "bin") + os.pathsep + os.environ["PATH"]},
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    assert output["env"]["AGENT_ID"] == "worker-1"
    assert output["env"]["PI_CODING_AGENT_DIR"] == str(private / "runtime/.pi")
    assert json.loads((private / "runtime/.pi/settings.json").read_text())["defaultThinkingLevel"] == load_manifest(root / "bots/worker-coder/bot.toml").defaults.thinking


def launch_env(installed, bot, extra=None):
    root, home, env_file, node = installed
    if bot == "manager-bot":
        (home / "bin/chromium-browser").unlink(missing_ok=True)
    result = subprocess.run([sys.executable, "-m", "battuta_packaging.cli", "run-bot", "--root", str(root), "--bot", bot, "--env-file", str(env_file), "--node", str(node), "--mode", "service"], env={**os.environ, **(extra or {}), "HOME": str(home), "PATH": str(home / "bin") + os.pathsep + os.environ["PATH"]}, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)["env"]


@pytest.mark.parametrize("bot", ["cos-bot", "manager-bot"])
def test_derived_antigravity_home_overrides_inherited_and_env_file(installed, bot):
    from bot_setup.env import read_env
    import hashlib
    root, home, env_file, node = installed
    manifest = root / f"bots/{bot}/bot.toml"
    manifest.write_text(manifest.read_text().replace('pi = [\n', 'pi = [\n  "npm:pi-agy-acp@0.2.4",\n', 1))
    with env_file.open("a") as stream:
        stream.write("PI_AGY_HOME=$HOME/shared-agy\n")
    digest = hashlib.sha256(env_file.read_bytes()).hexdigest()
    env = launch_env(installed, bot, {"PI_AGY_HOME": str(home / "inherited-agy")})
    derived = home / ".battuta/pi-bots" / bot / ".pi/antigravity-acp"
    assert env["PI_AGY_HOME"] == str(derived)
    assert hashlib.sha256(env_file.read_bytes()).hexdigest() == digest
    assert read_env(env_file)["PI_AGY_HOME"] == "$HOME/shared-agy"
    # A fresh derived home is never seeded with copied sign-in state.
    assert not derived.exists()


def test_worker_with_antigravity_package_gets_own_home(installed):
    root, home, env_file, node = installed
    manifest = root / "bots/worker-coder/bot.toml"
    manifest.write_text(manifest.read_text().replace('pi = [\n', 'pi = [\n  "npm:pi-agy-acp@0.2.4",\n', 1))
    env = launch_env(installed, "worker-1")
    assert env["PI_AGY_HOME"] == str(home / ".battuta/pi-bots/worker-1/.pi/antigravity-acp")


def test_service_foreground_and_source_launch_share_antigravity_home(installed, monkeypatch):
    from battuta_packaging import launch
    from bot_setup import source_launch
    from types import SimpleNamespace
    root, home, env_file, node = installed
    manifest = root / "bots/manager-bot/bot.toml"
    manifest.write_text(manifest.read_text().replace('pi = [\n', 'pi = [\n  "npm:pi-agy-acp@0.2.4",\n', 1))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PI_AGY_HOME", str(home / "inherited-agy"))
    monkeypatch.chdir(home)
    monkeypatch.setattr(os, "umask", lambda mask: 0)
    real_run = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda args, *a, **k: SimpleNamespace(returncode=0, stdout="inactive\n") if args[0] == "systemctl" else real_run(args, *a, **k))
    monkeypatch.setattr(launch, "acquire_instance_lock", lambda private: None)
    captured = []

    class Executed(Exception):
        pass

    def execve(path, args, env):
        captured.append(env.get("PI_AGY_HOME"))
        raise Executed

    monkeypatch.setattr(os, "execve", execve)
    for mode in ("service", "foreground-maintenance"):
        with pytest.raises(Executed):
            launch.run_bot(root, bot="manager-bot", env_file=env_file, node=node, mode=mode)
    with pytest.raises(Executed):
        source_launch.run_source_bot(root, bot="manager-bot", env_file=env_file)
    assert captured == [str(home / ".battuta/pi-bots/manager-bot/.pi/antigravity-acp")] * 3


def test_maintenance_refuses_active_service(installed, monkeypatch):
    from battuta_packaging import launch
    from types import SimpleNamespace
    root, home, env_file, node = installed
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(launch.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout="active\n"))
    with pytest.raises(click.ClickException, match="inactive"):
        launch.run_bot(root, bot="worker-2", env_file=env_file, node=node, mode="foreground-maintenance")


@pytest.mark.parametrize("launcher", ["installed", "source"])
def test_cos_launch_without_spark_token_fails_by_name(installed, monkeypatch, launcher):
    from battuta_packaging import launch
    from bot_setup import source_launch
    root, home, env_file, node = installed
    env_file.write_text(env_file.read_text().replace("SPARK_LOCAL_TOKEN=private-spark\n", ""))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(home)
    monkeypatch.setattr(os, "umask", lambda mask: 0)
    monkeypatch.setattr(launch, "acquire_instance_lock", lambda private: None)

    def execve(path, args, env):
        raise AssertionError("CoS must not start without the Spark token")

    monkeypatch.setattr(os, "execve", execve)
    with pytest.raises(click.ClickException, match="SPARK_LOCAL_TOKEN"):
        if launcher == "installed":
            launch.run_bot(root, bot="cos-bot", env_file=env_file, node=node, mode="service")
        else:
            source_launch.run_source_bot(root, bot="cos-bot", env_file=env_file)


def test_existing_worker_without_browser_section_gets_browser_on_run_bot(installed):
    root, home, env_file, node = installed
    private = home / ".battuta/pi-bots/worker-1"
    settings = private / ".pi/settings.json"
    settings.write_text(json.dumps({"defaultThinkingLevel": "medium", "skills": []}))
    env = launch_env(installed, "worker-1")
    written = json.loads(settings.read_text())
    assert written["defaultThinkingLevel"] == "medium"
    assert written["pi-browser-use"]["userDataDir"] == str(private / ".pi/browser-research")
    assert written["pi-browser-use"]["executablePath"] == "${CHROME_PATH}"
    assert env["CHROME_PATH"] == str(home / "bin/chromium-browser")


@pytest.mark.parametrize("bot", ["worker-1", "cos-bot"])
def test_configured_browser_settings_stay_byte_identical_on_run_bot(installed, bot):
    root, home, env_file, node = installed
    settings = home / ".battuta/pi-bots" / bot / ".pi/settings.json"
    before = settings.read_bytes()
    launch_env(installed, bot)
    assert settings.read_bytes() == before


def test_existing_cos_without_browser_section_gets_browser_on_source_launch(installed, monkeypatch):
    from bot_setup import source_launch
    root, home, env_file, node = installed
    private = home / ".battuta/pi-bots/cos-bot"
    (private / ".pi/settings.json").write_text(json.dumps({"skills": []}))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", str(home / "bin") + os.pathsep + os.environ["PATH"])
    monkeypatch.chdir(home)
    monkeypatch.setattr(os, "umask", lambda mask: 0)
    captured = {}

    class Executed(Exception):
        pass

    def execve(path, args, env):
        captured["env"] = env
        raise Executed

    monkeypatch.setattr(os, "execve", execve)
    with pytest.raises(Executed):
        source_launch.run_source_bot(root, bot="cos-bot", env_file=env_file)
    written = json.loads((private / ".pi/settings.json").read_text())
    assert written["pi-browser-use"]["userDataDir"] == str(private / ".pi/browser-research")
    assert captured["env"]["CHROME_PATH"] == str(home / "bin/chromium-browser")
