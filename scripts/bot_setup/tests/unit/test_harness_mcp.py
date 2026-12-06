"""Delegated-harness MCP: Claude Code registration and the Antigravity proxy's harness file, from declarations."""

import json
import os
import stat

import click
import pytest

from bot_setup import setup_mcp
from bot_setup.manifest import load_profile
from bot_setup.setup_mcp import HarnessServer, configure_bot_mcp, register_harness_mcp, write_harness_config

STUB = """#!/bin/sh
state="$HOME/claude-mcp.json"
case "$2" in
  get) [ -f "$state" ] ;;
  add-json) printf '%s' "$5 $6" > "$state" ;;
esac
"""
SERVER = "fixture-doc"


@pytest.fixture(autouse=True)
def catalog(monkeypatch):
    monkeypatch.setattr(setup_mcp, "HARNESS_SERVERS", {**setup_mcp.HARNESS_SERVERS, SERVER: HarnessServer(url="http://127.0.0.1:9/mcp", timeout_ms=1000)})


@pytest.fixture
def claude(tmp_path, monkeypatch):
    binary = tmp_path / "bin"
    binary.mkdir()
    stub = binary / "claude"
    stub.write_text(STUB)
    stub.chmod(stat.S_IRWXU)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("PATH", f"{binary}{os.pathsep}{os.environ['PATH']}")
    return home


def test_declared_server_registers_with_claude_with_its_timeout(claude):
    assert register_harness_mcp(claude, [SERVER]) == [(f"Claude Code mcp: {SERVER}", True)]
    _, config = (claude / "claude-mcp.json").read_text().split(" ", 1)
    assert json.loads(config) == {"type": "http", "url": "http://127.0.0.1:9/mcp", "timeout": 1000}


def test_undeclared_servers_register_nothing(claude):
    assert register_harness_mcp(claude, []) == []
    assert not (claude / "claude-mcp.json").exists()


def test_registration_is_idempotent_and_keeps_custom_entry(claude):
    (claude / "claude-mcp.json").write_text("custom")
    assert register_harness_mcp(claude, [SERVER]) == [(f"Claude Code mcp: {SERVER}", False)]
    assert (claude / "claude-mcp.json").read_text() == "custom"
    (claude / "claude-mcp.json").unlink()
    assert register_harness_mcp(claude, [SERVER])[0][1] is True
    assert register_harness_mcp(claude, [SERVER])[0][1] is False


def test_missing_claude_binary_fails_fast_with_actionable_error(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(click.ClickException, match="Install Claude Code"):
        register_harness_mcp(tmp_path, [SERVER])


def test_failed_registration_reports_the_cause(claude, tmp_path):
    (tmp_path / "bin/claude").write_text("#!/bin/sh\n[ \"$2\" = get ] && exit 1\necho boom >&2\nexit 1\n")
    with pytest.raises(click.ClickException, match="boom"):
        register_harness_mcp(claude, [SERVER])


@pytest.mark.parametrize("names", [["unknown"], [SERVER, "unknown-x"]], ids=["unknown", "partly-unknown"])
def test_unknown_harness_server_is_rejected_before_registration(claude, names):
    with pytest.raises(click.ClickException, match="Unknown harness MCP server ids"):
        register_harness_mcp(claude, names)
    assert not (claude / "claude-mcp.json").exists()


def test_harness_file_lists_declared_servers_with_claude_timeout(tmp_path):
    pi = tmp_path / ".pi"
    assert write_harness_config(pi, [SERVER]) is True
    assert json.loads((pi / "harness-mcp.json").read_text()) == {
        "servers": [{"name": SERVER, "url": "http://127.0.0.1:9/mcp", "timeout": 1000}]
    }
    assert (pi / "harness-mcp.json").stat().st_mode & 0o777 == 0o600


def test_harness_file_is_rewritten_only_when_it_changes(tmp_path):
    pi = tmp_path / ".pi"
    write_harness_config(pi, [SERVER])
    assert write_harness_config(pi, [SERVER]) is False
    assert write_harness_config(pi, []) is True
    assert json.loads((pi / "harness-mcp.json").read_text()) == {"servers": []}


def test_notebooklm_declaration_routes_to_cos_and_researcher_harness_only(tmp_path, monkeypatch):
    config = {
        "endpoints": {"notebooklm": "http://127.0.0.1:8999/mcp"},
        "bot": {"notebooklm": {"roles": ["cos"], "url": "{notebooklm}", "exposure": "codemode"}},
        "harness": {"notebooklm": {"url": "{notebooklm}"}},
    }
    monkeypatch.setattr(setup_mcp, "CONFIG", config)
    monkeypatch.setattr(setup_mcp, "BOT_SERVERS", config["bot"])
    monkeypatch.setattr(setup_mcp, "HARNESS_SERVERS", {"notebooklm": HarnessServer(url=config["endpoints"]["notebooklm"])})

    configure_bot_mcp(tmp_path / "cos", ["notebooklm"], role="cos", supabase_url="http://localhost:54321")
    assert json.loads((tmp_path / "cos/.pi/mcp.json").read_text())["mcpServers"]["notebooklm"] == {
        "url": "http://127.0.0.1:8999/mcp", "exposure": "codemode"
    }
    configure_bot_mcp(tmp_path / "manager", [], role="manager", supabase_url="http://localhost:54321")
    assert "notebooklm" not in json.loads((tmp_path / "manager/.pi/mcp.json").read_text())["mcpServers"]
    with pytest.raises(click.ClickException, match="not available to manager"):
        configure_bot_mcp(tmp_path / "manager", ["notebooklm"], role="manager", supabase_url="http://localhost:54321")
    write_harness_config(tmp_path / "researcher/.pi", ["notebooklm"])
    assert json.loads((tmp_path / "researcher/.pi/harness-mcp.json").read_text()) == {
        "servers": [{"name": "notebooklm", "url": "http://127.0.0.1:8999/mcp"}]
    }
    write_harness_config(tmp_path / "other/.pi", [])
    assert json.loads((tmp_path / "other/.pi/harness-mcp.json").read_text()) == {"servers": []}


def test_notebooklm_repository_manifests_select_only_cos_pi_and_researcher_harness(tmp_path):
    root = setup_mcp.Path(__file__).resolve().parents[4]
    cos = load_profile(root / "bots/cos-bot/bot.toml", "cos")
    manager = load_profile(root / "bots/manager-bot/bot.toml", "manager")
    researcher = load_profile(root / "bots/worker-researcher/bot.toml", "worker")
    assert "notebooklm" in cos.bot.mcp
    assert "notebooklm" not in manager.bot.mcp
    assert "notebooklm" not in researcher.bot.mcp
    assert "notebooklm" in researcher.harness.mcp
    configure_bot_mcp(tmp_path / "cos", cos.bot.mcp, role="cos", supabase_url="http://localhost:54321")
    configure_bot_mcp(tmp_path / "manager", manager.bot.mcp, role="manager", supabase_url="http://localhost:54321")
    configure_bot_mcp(tmp_path / "researcher", researcher.bot.mcp, role="worker", supabase_url="http://localhost:54321")
    assert "notebooklm" in json.loads((tmp_path / "cos/.pi/mcp.json").read_text())["mcpServers"]
    assert "notebooklm" not in json.loads((tmp_path / "manager/.pi/mcp.json").read_text())["mcpServers"]
    assert "notebooklm" not in json.loads((tmp_path / "researcher/.pi/mcp.json").read_text())["mcpServers"]
    write_harness_config(tmp_path / "researcher/.pi", researcher.harness.mcp)
    assert "notebooklm" in {server["name"] for server in json.loads((tmp_path / "researcher/.pi/harness-mcp.json").read_text())["servers"]}
