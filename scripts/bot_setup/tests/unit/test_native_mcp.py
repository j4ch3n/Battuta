"""Bot MCP setup generates owned servers from declarations and preserves custom and private state."""

import json

import click
import pytest

from bot_setup.setup_mcp import CONFIG, configure_bot_mcp, write_harness_config

DECLARED = {
    "cos": ["linear", "memory", "assignments", "speech", "studio", "luma", "battuta-doc", "battuta-location", "battuta-herald"],
    "manager": ["linear", "memory", "assignments", "speech", "battuta-herald"],
    "worker": ["assignments", "assignment-files", "speech"],
}
SUPABASE = "http://localhost:54321"


@pytest.mark.parametrize("role", ["cos", "manager", "worker"])
def test_owned_servers_are_generated_and_custom_and_private_state_preserved(tmp_path, role):
    pi = tmp_path / ".pi"
    pi.mkdir()
    (pi / "mcp.json").write_text('{"custom":true,"mcpServers":{"other":{"command":"custom"},"stale":{"url":"https://old.example"},"memory":{"url":"http://localhost:8901/mcp","exposure":"codemode"},"luma":{"url":"https://old.example/luma"},"speech":{"url":"http://127.0.0.1:8902/mcp"},"studio":{"url":"http://stale.invalid/mcp"}}}')
    (pi / "settings.json").write_text('{"theme":"dark","packages":["npm:custom@1"]}')
    auth = pi / "mcp-auth.json"
    auth.write_bytes(b'{"private":"oauth"}\n')
    assert configure_bot_mcp(tmp_path, DECLARED[role], role=role, memory_url="http://localhost:8989/mcp", supabase_url=SUPABASE) is True
    first = (pi / "mcp.json").read_bytes()
    assert configure_bot_mcp(tmp_path, DECLARED[role], role=role, memory_url="http://localhost:8989/mcp", supabase_url=SUPABASE) is False
    assert (pi / "mcp.json").read_bytes() == first
    config = json.loads(first)
    servers = config["mcpServers"]
    assert config["custom"] is True
    assert servers["other"] == {"command": "custom"}
    assert servers["stale"] == {"url": "https://old.example"}
    assert servers["speech"] == {"enabled": False}
    assert servers.get("studio") == ({"url": CONFIG["endpoints"]["studio"], "exposure": "codemode"} if role == "cos" else None)
    assert set(servers) == {"other", "stale", *DECLARED[role]}
    assert json.loads((pi / "settings.json").read_text()) == {"theme": "dark", "packages": ["npm:custom@1"]}
    assert auth.read_bytes() == b'{"private":"oauth"}\n'
    assert (pi / "mcp.json").stat().st_mode & 0o777 == 0o600


def test_owned_server_no_longer_declared_is_removed(tmp_path):
    pi = tmp_path / ".pi"
    pi.mkdir()
    (pi / "mcp.json").write_text('{"mcpServers":{"luma":{"url":"https://mcp.luma.com"}}}')
    configure_bot_mcp(tmp_path, ["linear"], role="manager", supabase_url=SUPABASE)
    assert set(json.loads((pi / "mcp.json").read_text())["mcpServers"]) == {"linear"}


@pytest.mark.parametrize("role", ["cos", "manager"])
@pytest.mark.parametrize("url", ["https://localhost/mcp", "http://example.com/mcp", "http://user:private-password@localhost/mcp", "invalid", ""], ids=["https", "remote-host", "credentials", "not-a-url", "empty"])
def test_invalid_endpoint_has_no_writes_or_secret_in_error(tmp_path, role, url):
    with pytest.raises(click.ClickException, match="loopback HTTP") as error:
        configure_bot_mcp(tmp_path, DECLARED[role], role=role, memory_url=url, supabase_url=SUPABASE)
    assert "private-password" not in str(error.value)
    assert not (tmp_path / ".pi").exists()


@pytest.mark.parametrize("name,value", [("mcp.json", "null"), ("mcp.json", "[]"), ("mcp.json", '{"mcpServers":null}'), ("mcp.json", '{"mcpServers":[]}'), ("mcp.json", '{"private":"secret-value",broken}'), ("settings.json", "null"), ("settings.json", '{"packages":{}}'), ("settings.json", '{"packages":null}')],
                         ids=["mcp-null", "mcp-array", "mcp-servers-null", "mcp-servers-array", "mcp-broken-secret", "settings-null", "settings-packages-object", "settings-packages-null"])
def test_invalid_json_config_does_not_modify_either_file(tmp_path, name, value):
    pi = tmp_path / ".pi"
    pi.mkdir()
    before = {"mcp.json": "{}", "settings.json": "{}", name: value}
    for file, text in before.items():
        (pi / file).write_text(text)
    with pytest.raises(click.ClickException) as error:
        configure_bot_mcp(tmp_path, DECLARED["cos"], role="cos", supabase_url=SUPABASE)
    assert "secret-value" not in str(error.value)
    assert {file: (pi / file).read_text() for file in before} == before


@pytest.mark.parametrize("url", [None, "http://127.0.0.1:8901/mcp", "http://localhost:8901/mcp", "http://[::1]:8901/mcp"], ids=["default", "loopback-ip", "localhost", "ipv6-loopback"])
def test_loopback_endpoints_are_supported(tmp_path, url):
    configure_bot_mcp(tmp_path, DECLARED["cos"], role="cos", memory_url=url, supabase_url=SUPABASE)
    assert (tmp_path / ".pi/mcp.json").is_file()


def test_unknown_role_is_rejected(tmp_path):
    with pytest.raises(click.ClickException, match="role"):
        configure_bot_mcp(tmp_path, DECLARED["cos"], role="unknown", supabase_url=SUPABASE)
    assert not (tmp_path / ".pi").exists()


def test_unknown_bot_server_id_is_rejected_before_writes(tmp_path):
    with pytest.raises(click.ClickException, match="Unknown bot MCP server ids: nope"):
        configure_bot_mcp(tmp_path, ["nope"], role="cos", supabase_url=SUPABASE)
    assert not (tmp_path / ".pi").exists()


def test_server_not_available_to_the_role_is_rejected_before_writes(tmp_path):
    with pytest.raises(click.ClickException, match="not available to manager bots"):
        configure_bot_mcp(tmp_path, ["luma"], role="manager", supabase_url=SUPABASE)
    assert not (tmp_path / ".pi").exists()


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e400"])
def test_nonfinite_json_rejected_before_any_configuration_write(tmp_path, number):
    pi = tmp_path / ".pi"
    pi.mkdir()
    original = '{"custom":' + number + '}'
    settings = '{"packages":["npm:custom@1"]}'
    (pi / "mcp.json").write_text(original)
    (pi / "settings.json").write_text(settings)
    with pytest.raises(click.ClickException, match="Invalid JSON"):
        configure_bot_mcp(tmp_path, DECLARED["cos"], role="cos", supabase_url=SUPABASE)
    assert (pi / "mcp.json").read_text() == original
    assert (pi / "settings.json").read_text() == settings


@pytest.mark.parametrize("number", [float("nan"), float("inf"), -float("inf")])
def test_nonfinite_output_is_rejected_before_creating_files(tmp_path, number):
    from bot_setup.json_config import write_config
    with pytest.raises(click.ClickException):
        write_config(tmp_path / "new/settings.json", {"private": "secret-value", "number": number}, ".settings-")
    assert not (tmp_path / "new").exists()


def test_location_server_is_written_for_cos_at_its_configured_endpoint(tmp_path):
    configure_bot_mcp(tmp_path, ["battuta-location"], role="cos", supabase_url=SUPABASE)
    servers = json.loads((tmp_path / ".pi" / "mcp.json").read_text())["mcpServers"]
    assert servers["battuta-location"]["url"] == CONFIG["endpoints"]["location"]


def test_location_server_is_refused_for_manager(tmp_path):
    with pytest.raises(click.ClickException):
        configure_bot_mcp(tmp_path, ["battuta-location"], role="manager", supabase_url=SUPABASE)


def test_location_harness_server_is_written_only_when_declared(tmp_path):
    pi = tmp_path / ".pi"
    write_harness_config(pi, [])
    assert json.loads((pi / "harness-mcp.json").read_text()) == {"servers": []}
    write_harness_config(pi, ["battuta-location"])
    assert json.loads((pi / "harness-mcp.json").read_text()) == {
        "servers": [{"name": "battuta-location", "url": CONFIG["endpoints"]["location"]}]}


@pytest.mark.parametrize("role", ["cos", "manager"])
def test_herald_server_is_written_for_cos_and_manager(tmp_path, role):
    configure_bot_mcp(tmp_path, ["battuta-herald"], role=role, supabase_url=SUPABASE)
    servers = json.loads((tmp_path / ".pi" / "mcp.json").read_text())["mcpServers"]
    assert servers["battuta-herald"]["url"] == CONFIG["endpoints"]["herald"]


def test_herald_server_is_refused_for_worker(tmp_path):
    with pytest.raises(click.ClickException, match="not available to worker bots"):
        configure_bot_mcp(tmp_path, ["battuta-herald"], role="worker", supabase_url=SUPABASE)
    assert not (tmp_path / ".pi").exists()
