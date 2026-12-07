"""Studio is CoS's own MCP entry; workers reach it through delegated harnesses."""

import json

import click
import pytest

from bot_setup.setup_mcp import configure_bot_mcp


def test_studio_is_generated_for_cos(tmp_path):
    configure_bot_mcp(tmp_path, ["studio"], role="cos", supabase_url="https://example.com")
    assert json.loads((tmp_path / ".pi/mcp.json").read_text())["mcpServers"]["studio"] == {"url": "http://127.0.0.1:8902/mcp", "exposure": "codemode"}


@pytest.mark.parametrize("role", ["manager", "worker"])
def test_role_that_may_not_use_studio_as_a_bot_server_is_rejected(tmp_path, role):
    with pytest.raises(click.ClickException, match=f"not available to {role} bots"):
        configure_bot_mcp(tmp_path, ["studio"], role=role, supabase_url="https://example.com")
    assert not (tmp_path / ".pi").exists()


@pytest.mark.parametrize("role", ["cos", "manager", "worker"])
def test_retired_speech_entry_is_removed_without_touching_custom_servers(tmp_path, role):
    (tmp_path / ".pi").mkdir()
    (tmp_path / ".pi/mcp.json").write_text('{"mcpServers":{"speech":{"url":"http://127.0.0.1:8902/mcp"},"other":{"command":"custom"}}}')
    (tmp_path / ".pi/mcp-auth.json").write_bytes(b"private-auth")
    assert configure_bot_mcp(tmp_path, [], role=role, supabase_url="https://example.com")
    assert json.loads((tmp_path / ".pi/mcp.json").read_text())["mcpServers"] == {"other": {"command": "custom"}}
    assert (tmp_path / ".pi/mcp-auth.json").read_bytes() == b"private-auth"
    assert not configure_bot_mcp(tmp_path, [], role=role, supabase_url="https://example.com")
