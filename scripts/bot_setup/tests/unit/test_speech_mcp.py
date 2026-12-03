"""The speech server is generated when the deployment provides it, and a role that may not use it is rejected."""

import json

import click
import pytest

from bot_setup.setup_mcp import configure_bot_mcp


def test_speech_is_generated_when_provided(tmp_path):
    configure_bot_mcp(tmp_path, ["speech"], role="worker", supabase_url="https://example.com")
    assert "speech" in json.loads((tmp_path / ".pi/mcp.json").read_text())["mcpServers"]


def test_speech_omitted_when_not_provisioned(tmp_path):
    configure_bot_mcp(tmp_path, ["speech"], role="worker", supabase_url="https://example.com", speech=False)
    assert json.loads((tmp_path / ".pi/mcp.json").read_text())["mcpServers"] == {}


def test_role_that_may_not_use_speech_is_rejected(tmp_path):
    with pytest.raises(click.ClickException, match="not available to manager bots"):
        configure_bot_mcp(tmp_path, ["speech"], role="manager", supabase_url="https://example.com")
    assert not (tmp_path / ".pi").exists()
