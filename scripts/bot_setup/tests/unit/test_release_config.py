"""Release configuration regenerates owned files, never private preferences."""

import json
import os
from pathlib import Path

import click
import pytest

from bot_setup import release
from bot_setup.manifest import load_manifest
from skill_fixtures import manifest_text, write_delegate_templates, write_manifest


@pytest.fixture
def deployment(tmp_path, monkeypatch):
    root, home = tmp_path / "install", tmp_path / "home"
    env_file = tmp_path / ".env.prod"
    env_file.write_text("BATTUTA_WORKER_1_TYPE=researcher\nBATTUTA_WORKER_2_TYPE=researcher\nSUPABASE_URL=https://backend.example\nSUPABASE_SECRET_KEY=private-key\nLINEAR_API_TOKEN=private-linear\nCOS_TELEGRAM_TOKEN=101:private-token\nTELEGRAM_ALLOWED_USER_ID=123\nSPARK_LOCAL_TOKEN=private-spark\n")
    for role in ("cos-bot", "manager-bot", "worker-researcher"):
        bot = root / "bots" / role
        (bot / ".pi/skills").mkdir(parents=True)
        write_manifest(bot, "worker" if role == "worker-researcher" else role.removesuffix("-bot"), [], "researcher")
        if role == "worker-researcher":
            write_delegate_templates(bot)
            (bot / ".harness-skills/research").mkdir(parents=True)
            (bot / ".harness-skills/research/SKILL.md").write_text("research skill")
        (bot / "AGENTS.md").write_text(role)
        (bot / ".pi/settings.json").write_text("{}")
        (bot / ".pi/web-search.json").write_text('{"fetchContent":{"userAgent":"fixture"}}')
        if role == "cos-bot":
            (bot / ".pi/telegram.json").write_bytes((Path(__file__).parents[4] / "bots/cos-bot/.pi/telegram.json").read_bytes())
    gh = tmp_path / "stub-bin/gh"
    gh.parent.mkdir()
    gh.write_text("#!/bin/sh\nexit 0\n")
    gh.chmod(0o755)
    herald = tmp_path / "stub-bin/battuta-herald"
    herald.write_text("#!/bin/sh\nexit 0\n")
    herald.chmod(0o755)
    monkeypatch.setenv("PATH", f"{gh.parent}:{os.environ['PATH']}")
    monkeypatch.setattr(release, "run", lambda *args, **kwargs: None)
    return root, home, env_file


def test_release_reconciles_herald_system_jobs(deployment, tmp_path, monkeypatch):
    root, home, env_file = deployment
    calls = []
    monkeypatch.setattr(release, "run", lambda *args, **kwargs: calls.append((args, kwargs)))
    release.configure_release(root, env_file=env_file, home=home)
    args, kwargs = calls[0]
    assert args == (str(tmp_path / "stub-bin/battuta-herald"), "reconcile-system-jobs")
    assert kwargs["env"]["HOME"] == str(home)


def test_missing_herald_cli_fails_before_writes(deployment, tmp_path, monkeypatch):
    root, home, env_file = deployment
    (tmp_path / "stub-bin/battuta-herald").unlink()
    # Only the stub directory is searchable, so a host-installed battuta-herald cannot satisfy the check.
    monkeypatch.setenv("PATH", str(tmp_path / "stub-bin"))
    with pytest.raises(click.ClickException, match="battuta-herald"):
        release.configure_release(root, env_file=env_file, home=home)
    assert not home.exists()


def test_release_preserves_existing_files_and_reports_skips(deployment, capsys):
    root, home, env_file = deployment
    pi = home / ".battuta/pi-bots/cos-bot/.pi"
    pi.mkdir(parents=True)
    private = {"settings.json": '{"defaultModel":"personal","theme":"light"}', "auth.json": "opaque-auth", "models.json": "opaque-models", "sessions/session.jsonl": "opaque-session", "mcp-auth.json": "opaque-oauth"}
    for name, data in private.items():
        path = pi / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(data)
    (pi / "mcp.json").write_text('{"mcpServers":{"obsolete":{}}}')
    release.configure_release(root, env_file=env_file, home=home)
    output = capsys.readouterr().out
    assert (pi / "settings.json").read_text() == private["settings.json"]
    assert "obsolete" in json.loads((pi / "mcp.json").read_text())["mcpServers"]
    assert str(pi / "settings.json") in output
    assert str(pi / "mcp.json") in output
    assert "skipped" in output.lower()
    assert {name: (pi / name).read_text() for name in private if name != "settings.json"} == {name: data for name, data in private.items() if name != "settings.json"}
    for bot in ("cos-bot", "manager-bot", "worker-1", "worker-2"):
        private_pi = home / ".battuta/pi-bots" / bot / ".pi"
        servers = json.loads((private_pi / "mcp.json").read_text())["mcpServers"]
        if bot != "cos-bot":
            assert servers["assignments"]["headers"] == {
                "apikey": "${SUPABASE_SECRET_KEY}",
                "X-Battuta-Projects-Root": "${BATTUTA_PROJECTS_ROOT_HEADER}",
            }
        assert (private_pi / "telegram.json").exists() == (bot == "cos-bot")
        if bot != "cos-bot":
            assert (private_pi / "mcp.json").stat().st_mode & 0o777 == 0o600
        assert not (private_pi.parent / "AGENTS.md").exists()
        if bot == "manager-bot":
            assert json.loads((private_pi / "settings.json").read_text())["defaultThinkingLevel"] == "medium"
        elif bot != "cos-bot":
            browser = json.loads((private_pi / "settings.json").read_text())["pi-browser-use"]
            assert browser["userDataDir"] == str(private_pi / "browser-research")
    assert not (home / ".pi").exists()


def test_release_shares_research_skill_with_harnesses_once(deployment):
    root, home, env_file = deployment
    skills = [
        Path(os.environ["CLAUDE_CONFIG_DIR"]) / "skills/research/SKILL.md",
        home / ".gemini/antigravity-cli/skills/research/SKILL.md",
    ]
    release.configure_release(root, env_file=env_file, home=home)
    for skill in skills:
        assert skill.read_text() == "research skill"
        skill.write_text("customized")
    release.configure_release(root, env_file=env_file, home=home)
    for skill in skills:
        assert skill.read_text() == "customized"


def test_harness_config_is_written_for_workers_only(deployment):
    root, home, env_file = deployment
    release.configure_release(root, env_file=env_file, home=home)
    worker = json.loads((home / ".battuta/pi-bots/worker-1/.pi/harness-mcp.json").read_text())
    assert worker["servers"]
    assert not (home / ".battuta/pi-bots/cos-bot/.pi/harness-mcp.json").exists()


def test_release_generated_mcp_wins_over_shipped_worker_template(deployment):
    root, home, env_file = deployment
    (root / "bots/worker-researcher/.pi/mcp.json").write_text('{"mcpServers":{"stale":{}}}')
    release.configure_release(root, env_file=env_file, home=home)
    servers = json.loads((home / ".battuta/pi-bots/worker-1/.pi/mcp.json").read_text())["mcpServers"]
    assert "stale" not in servers
    assert "assignments" in servers


def test_release_merges_cos_telegram_handler_without_overwriting_existing_values(deployment):
    root, home, env_file = deployment
    pi = home / ".battuta/pi-bots/cos-bot/.pi"
    release.configure_release(root, env_file=env_file, home=home)
    fresh = json.loads((pi / "telegram.json").read_text())
    assert fresh["profiles"]["default"]["botToken"] == "${COS_TELEGRAM_TOKEN}"
    assert fresh["outboundHandlers"][0]["output"] == "ogg"
    (pi / "telegram.json").write_text(json.dumps({"custom": True, "profiles": {"default": {"botToken": "${COS_TELEGRAM_TOKEN}", "allowedUserId": 1}}}))
    release.configure_release(root, env_file=env_file, home=home)
    merged = json.loads((pi / "telegram.json").read_text())
    assert merged["custom"] is True
    assert merged["profiles"] == {"default": {"botToken": "${COS_TELEGRAM_TOKEN}", "allowedUserId": 1}}
    assert merged["outboundHandlers"] == fresh["outboundHandlers"]


def test_fresh_release_defaults_survive_browser_setup(deployment):
    root, home, env_file = deployment
    release.configure_release(root, env_file=env_file, home=home)
    for bot, profile in (("cos-bot", "cos-bot"), ("manager-bot", "manager-bot"), ("worker-1", "worker-researcher"), ("worker-2", "worker-researcher")):
        manifest = load_manifest(root / "bots" / profile / "bot.toml")
        settings = json.loads((home / ".battuta/pi-bots" / bot / ".pi/settings.json").read_text())
        assert settings["defaultThinkingLevel"] == manifest.defaults.thinking


def test_repeated_release_leaves_created_files_unchanged(deployment, capsys):
    root, home, env_file = deployment
    release.configure_release(root, env_file=env_file, home=home)
    paths = list((home / ".battuta/pi-bots").rglob("*.json"))
    before = {path: path.read_bytes() for path in paths}
    capsys.readouterr()
    release.configure_release(root, env_file=env_file, home=home)
    assert {path: path.read_bytes() for path in paths} == before
    output = capsys.readouterr().out
    assert all(str(path) in output for path in paths)


def test_existing_browser_preferences_are_left_untouched(deployment, capsys):
    root, home, env_file = deployment
    path = home / ".battuta/pi-bots/cos-bot/.pi/settings.json"
    path.parent.mkdir(parents=True)
    original = '{"pi-browser-use":{"headless":false}}'
    path.write_text(original)
    release.configure_release(root, env_file=env_file, home=home)
    assert path.read_text() == original
    assert "browser" in capsys.readouterr().out.lower()

@pytest.mark.parametrize("conflict", ["symlink", "resource", "malformed"])
def test_preflight_all_instances_before_any_write(deployment, conflict):
    root, home, env_file = deployment
    pi = home / ".battuta/pi-bots/worker-2/.pi"
    pi.mkdir(parents=True)
    if conflict == "symlink":
        (pi / "mcp.json").symlink_to(env_file)
    else:
        (pi / "settings.json").write_text('{"extensions":["/obsolete/code.js"]}' if conflict == "resource" else "private-sentinel invalid JSON")
    with pytest.raises(click.ClickException) as error:
        release.configure_release(root, env_file=env_file, home=home)
    assert "private-sentinel" not in str(error.value)
    assert not (home / ".battuta/pi-bots/cos-bot").exists()


def test_zero_workers(deployment):
    root, home, env_file = deployment
    env_file.write_text(env_file.read_text().replace("BATTUTA_WORKER_1_TYPE=researcher\nBATTUTA_WORKER_2_TYPE=researcher\n", ""))
    release.configure_release(root, env_file=env_file, home=home)
    assert {p.name for p in (home / ".battuta/pi-bots").iterdir()} == {"cos-bot", "manager-bot"}


def test_influencer_release_configures_only_worker(deployment):
    root, home, env_file = deployment
    profile = root / "bots/worker-influencer"
    write_manifest(profile, "worker", [], "influencer")
    (profile / ".pi").mkdir()
    (profile / "AGENTS.md").write_text("worker")
    (profile / ".pi/settings.json").write_text("{}")
    cos = home / ".battuta/pi-bots/cos-bot/.pi"
    cos.mkdir(parents=True)
    (cos / "auth.json").write_text("existing")
    env_file.write_text("BATTUTA_WORKER_1_TYPE=influencer\nSUPABASE_URL=https://backend.example\nSUPABASE_SECRET_KEY=private\n")
    release.configure_release(root, env_file=env_file, home=home, deployment="influencer")
    assert {p.name for p in (home / ".battuta/pi-bots").iterdir()} == {"cos-bot", "worker-1"}
    assert (cos / "auth.json").read_text() == "existing"
    assert not (cos / "mcp.json").exists()
    servers = json.loads((home / ".battuta/pi-bots/worker-1/.pi/mcp.json").read_text())["mcpServers"]
    assert "studio" not in servers
    assert "speech" not in servers


@pytest.mark.parametrize("deployment_kwargs,selection,signed_in,match", [
    ({}, None, False, "gh auth login"),
    ({"deployment": "influencer"}, "", True, None),
    ({"deployment": "influencer"}, "BATTUTA_WORKER_1_TYPE=coder\n", True, None),
    ({"deployment": "influencer"}, "BATTUTA_WORKER_1_TYPE=influencer\nBATTUTA_WORKER_2_TYPE=influencer\n", True, None),
], ids=["signed-out-gh", "influencer-no-worker", "influencer-coder-worker", "influencer-two-workers"])
def test_rejected_release_fails_before_writes(deployment, tmp_path, deployment_kwargs, selection, signed_in, match):
    root, home, env_file = deployment
    if selection is not None:
        env_file.write_text(selection)
    if not signed_in:
        (tmp_path / "stub-bin/gh").write_text("#!/bin/sh\nexit 1\n")
    with pytest.raises(click.ClickException, match=match):
        release.configure_release(root, env_file=env_file, home=home, **deployment_kwargs)
    assert not home.exists()


STUDIO = {"url": "http://127.0.0.1:8902/mcp", "exposure": "codemode"}
def add_influencer(root):
    profile = root / "bots/worker-influencer"
    write_manifest(profile, "worker", [], "influencer")
    (profile / ".pi").mkdir()
    (profile / "AGENTS.md").write_text("worker")
    (profile / ".pi/settings.json").write_text("{}")
    (profile / ".pi/web-search.json").write_text('{"fetchContent":{"userAgent":"fixture"}}')


def bot_config(home, bot, name):
    return json.loads((home / ".battuta/pi-bots" / bot / ".pi" / name).read_text())


@pytest.mark.parametrize("bot,pi_studio,harness_studio", [("cos-bot", STUDIO, False), ("manager-bot", None, False), ("worker-1", None, True), ("worker-2", None, False)], ids=["cos", "manager", "researcher-worker", "influencer-worker"])
def test_main_release_studio_access_excludes_manager_and_influencer(deployment, bot, pi_studio, harness_studio):
    root, home, env_file = deployment
    add_influencer(root)
    env_file.write_text(env_file.read_text().replace("BATTUTA_WORKER_2_TYPE=researcher", "BATTUTA_WORKER_2_TYPE=influencer"))
    release.configure_release(root, env_file=env_file, home=home)
    servers = bot_config(home, bot, "mcp.json")["mcpServers"]
    assert servers.get("studio") == pi_studio
    assert "speech" not in servers
    if bot.startswith("worker"):
        harness = {server["name"] for server in bot_config(home, bot, "harness-mcp.json")["servers"]}
        assert ("studio" in harness) == harness_studio


def test_influencer_release_omits_studio_and_speech_and_does_not_configure_other_bots(deployment):
    root, home, env_file = deployment
    add_influencer(root)
    env_file.write_text("BATTUTA_WORKER_1_TYPE=influencer\nSUPABASE_URL=https://backend.example\nSUPABASE_SECRET_KEY=private\n")
    release.configure_release(root, env_file=env_file, home=home, deployment="influencer")
    servers = bot_config(home, "worker-1", "mcp.json")["mcpServers"]
    assert "studio" not in servers and "speech" not in servers
    for bot in ("cos-bot", "manager-bot"):
        assert not (home / ".battuta/pi-bots" / bot / ".pi/mcp.json").exists()


@pytest.mark.parametrize("line", ["", "SPARK_LOCAL_TOKEN=\n"], ids=["absent", "empty"])
def test_main_release_without_spark_token_fails_before_writes(deployment, line):
    root, home, env_file = deployment
    env_file.write_text(env_file.read_text().replace("SPARK_LOCAL_TOKEN=private-spark\n", line))
    with pytest.raises(click.ClickException, match="SPARK_LOCAL_TOKEN") as error:
        release.configure_release(root, env_file=env_file, home=home)
    assert "private-" not in str(error.value)
    assert not home.exists()
