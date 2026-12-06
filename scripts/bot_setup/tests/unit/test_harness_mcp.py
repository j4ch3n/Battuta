"""Delegated-harness MCP: the worker's `harness-mcp.json`, from declarations."""

import json

import click
import pytest

from bot_setup import setup_mcp
from bot_setup.setup_mcp import HarnessServer, configure_bot_mcp, write_harness_config

SERVER = "fixture-doc"


@pytest.fixture(autouse=True)
def catalog(monkeypatch):
    monkeypatch.setattr(setup_mcp, "HARNESS_SERVERS", {**setup_mcp.HARNESS_SERVERS, SERVER: HarnessServer(url="http://127.0.0.1:9/mcp", timeout_ms=1000)})


def test_harness_file_lists_declared_servers_with_timeout(tmp_path):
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


@pytest.mark.parametrize("names", [["unknown"], [SERVER, "unknown-x"]], ids=["unknown", "partly-unknown"])
def test_unknown_harness_server_is_rejected_before_writing(tmp_path, names):
    with pytest.raises(click.ClickException, match="Unknown harness MCP server ids"):
        write_harness_config(tmp_path, names)
    assert not (tmp_path / "harness-mcp.json").exists()


def test_harness_timeout_is_written_only_when_declared(tmp_path, monkeypatch):
    monkeypatch.setattr(setup_mcp, "HARNESS_SERVERS", {
        "timed": HarnessServer(url="http://127.0.0.1:9/mcp", timeout_ms=5000),
        "untimed": HarnessServer(url="http://127.0.0.1:9/mcp"),
    })
    write_harness_config(tmp_path, ["timed", "untimed"])
    assert json.loads((tmp_path / "harness-mcp.json").read_text()) == {"servers": [
        {"name": "timed", "url": "http://127.0.0.1:9/mcp", "timeout": 5000},
        {"name": "untimed", "url": "http://127.0.0.1:9/mcp"},
    ]}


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
