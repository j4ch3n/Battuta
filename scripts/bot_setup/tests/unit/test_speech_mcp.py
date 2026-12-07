"""Studio is CoS's own MCP entry; workers reach it through their delegated harnesses. The retired speech id is always disabled."""

import json

import click
import pytest

from bot_setup.setup_mcp import configure_bot_mcp


def test_studio_is_generated_for_cos_when_provided(tmp_path):
    configure_bot_mcp(tmp_path, ["studio"], role="cos", supabase_url="https://example.com")
    assert json.loads((tmp_path / ".pi/mcp.json").read_text())["mcpServers"]["studio"] == {"url": "http://127.0.0.1:8902/mcp", "exposure": "codemode"}


def test_studio_omitted_when_not_provisioned(tmp_path):
    configure_bot_mcp(tmp_path, ["studio"], role="cos", supabase_url="https://example.com", studio=False)
    assert json.loads((tmp_path / ".pi/mcp.json").read_text())["mcpServers"] == {}


@pytest.mark.parametrize("role", ["manager", "worker"])
def test_role_that_may_not_use_studio_as_a_bot_server_is_rejected(tmp_path, role):
    with pytest.raises(click.ClickException, match=f"not available to {role} bots"):
        configure_bot_mcp(tmp_path, ["studio"], role=role, supabase_url="https://example.com")
    assert not (tmp_path / ".pi").exists()


@pytest.mark.parametrize("role", ["cos", "manager", "worker"])
@pytest.mark.parametrize("studio", [True, False])
def test_retired_speech_entry_is_always_disabled_and_replaces_a_stale_one(tmp_path, role, studio):
    (tmp_path / ".pi").mkdir()
    (tmp_path / ".pi/mcp.json").write_text('{"mcpServers":{"speech":{"url":"http://127.0.0.1:8902/mcp"}}}')
    configure_bot_mcp(tmp_path, ["speech"], role=role, supabase_url="https://example.com", studio=studio)
    assert json.loads((tmp_path / ".pi/mcp.json").read_text())["mcpServers"]["speech"] == {"enabled": False}
