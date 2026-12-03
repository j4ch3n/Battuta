"""The speech server is CoS's own MCP entry; workers reach speech through their delegated harnesses."""

import json

import click
import pytest

from bot_setup.setup_mcp import configure_bot_mcp


def test_speech_is_generated_for_cos_when_provided(tmp_path):
    configure_bot_mcp(tmp_path, ["speech"], role="cos", supabase_url="https://example.com")
    assert "speech" in json.loads((tmp_path / ".pi/mcp.json").read_text())["mcpServers"]


def test_speech_omitted_when_not_provisioned(tmp_path):
    configure_bot_mcp(tmp_path, ["speech"], role="cos", supabase_url="https://example.com", speech=False)
    assert json.loads((tmp_path / ".pi/mcp.json").read_text())["mcpServers"] == {}


@pytest.mark.parametrize("role", ["manager", "worker"])
def test_role_that_may_not_use_speech_as_a_bot_server_is_rejected(tmp_path, role):
    with pytest.raises(click.ClickException, match=f"not available to {role} bots"):
        configure_bot_mcp(tmp_path, ["speech"], role=role, supabase_url="https://example.com")
    assert not (tmp_path / ".pi").exists()
