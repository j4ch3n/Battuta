"""Declarative MCP setup: the catalog of servers, their Pi bot configuration, and delegated-harness registration.

A manifest declares server ids: `[bot] mcp` for the Pi bot's own `.pi/mcp.json`, and `[harness] mcp` for the
delegated sub-harnesses (Claude Code and the Antigravity CLI). Nothing is copied from a profile.
"""

from dataclasses import dataclass
import json
import os
from pathlib import Path
from ipaddress import ip_address
import re
import shutil
import subprocess
import tomllib
from typing import Any
from urllib.parse import quote, urlsplit

import click

from .json_config import read_config, write_config

ROLES = ("cos", "manager", "worker")


def assignment_environment(home: Path) -> dict[str, str]:
    return {"BATTUTA_PROJECTS_ROOT_HEADER": quote(str(home / ".battuta/projects"), safe="")}


def validate_memory_url(value: str | None = None) -> str:
    value = "http://127.0.0.1:8901/mcp" if value is None else value
    try:
        endpoint = urlsplit(value)
        valid = endpoint.scheme == "http" and endpoint.hostname in {"127.0.0.1", "localhost", "::1"} and not endpoint.username and not endpoint.password
        endpoint.port
    except ValueError:
        valid = False
    if not valid:
        raise click.ClickException("BATTUTA_MEMORY_URL must use loopback HTTP")
    return value


def read_endpoint(url: str) -> str:
    """Manager reads through the stateless read-only endpoint beside the full one."""
    return url.rstrip("/") + "/read"


def supabase_origin(supabase_url: str) -> str:
    """Validate the Supabase origin the assignment servers use; returns it without a trailing slash."""
    try:
        endpoint = urlsplit(supabase_url)
        valid = bool(endpoint.hostname) and (endpoint.scheme == "https" or endpoint.scheme == "http" and endpoint.hostname in {"127.0.0.1", "localhost", "::1"})
        valid = valid and not endpoint.username and not endpoint.password and not endpoint.query and not endpoint.fragment and endpoint.path in {"", "/"}
        valid = valid and "\\" not in supabase_url and not any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in supabase_url)
        host = endpoint.hostname or ""
        try:
            ip_address(host)
        except ValueError:
            host = host.encode("idna").decode("ascii").rstrip(".")
            valid = valid and len(host) <= 253 and all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label) for label in host.split("."))
        endpoint.port
    except (ValueError, UnicodeError):
        valid = False
    if not valid:
        raise click.ClickException("SUPABASE_URL must be an HTTPS origin or loopback HTTP origin without credentials, query, or fragment")
    return supabase_url.rstrip("/")


def _load_config() -> dict:
    config = tomllib.loads(Path(__file__).with_name("setup_mcp.toml").read_text())
    for name, entry in config["bot"].items():
        unknown_roles = set(entry["roles"]) - set(ROLES)
        if unknown_roles:
            raise ValueError(f"setup_mcp.toml: bot.{name} names unknown roles {sorted(unknown_roles)}")
    for name, entry in config["harness"].items():
        if "url" not in entry:
            raise ValueError(f"setup_mcp.toml: harness.{name} needs a url")
    return config


CONFIG = _load_config()
# Bot-scope ids (the keys of each bot's `.pi/mcp.json`) and harness-scope ids, as the manifest validators check them.
BOT_SERVERS: dict[str, dict] = CONFIG["bot"]


@dataclass(frozen=True)
class Context:
    role: str
    supabase_url: str
    memory_url: str | None
    speech: bool


def _fill(value: Any, placeholders: dict[str, str]) -> Any:
    if isinstance(value, str):
        for name, replacement in placeholders.items():
            value = value.replace("{" + name + "}", replacement)
        return value
    if isinstance(value, dict):
        return {key: _fill(item, placeholders) for key, item in value.items()}
    return value


def render_bot_server(name: str, context: Context) -> dict | None:
    """The `.pi/mcp.json` entry for one bot-scope id, or None when the deployment does not provide it."""
    entry = BOT_SERVERS[name]
    if context.role not in entry["roles"]:
        raise click.ClickException(f"MCP server {name} is not available to {context.role} bots")
    if entry.get("requires_speech") and not context.speech:
        return None
    shared = {key: value for key, value in entry.items() if key not in {"roles", "requires_speech", *ROLES}}
    placeholders = {**CONFIG["endpoints"], "supabase": context.supabase_url}
    if context.memory_url is not None:
        placeholders.update(memory=context.memory_url, memory_read=read_endpoint(context.memory_url))
    return _fill({**shared, **entry.get(context.role, {})}, placeholders)


@dataclass(frozen=True)
class HarnessServer:
    url: str
    # Claude Code's per-server tool-call timeout. The Antigravity ACP session has no timeout field, so it is not set there.
    timeout_ms: int | None = None
    # False keeps the server out of the shared Claude Code user configuration; delegated runs still get it from harness-mcp.json.
    shared: bool = True

    def timeout_field(self) -> dict:
        return {} if self.timeout_ms is None else {"timeout": self.timeout_ms}


HARNESS_SERVERS: dict[str, HarnessServer] = {
    name: HarnessServer(url=_fill(entry["url"], CONFIG["endpoints"]), timeout_ms=entry.get("timeout_ms"), shared=entry.get("shared", True))
    for name, entry in CONFIG["harness"].items()
}


def _context(role: str, supabase_url: str, memory_url: str | None, speech: bool) -> Context:
    if role not in ROLES:
        raise click.ClickException("Bot role must be cos, manager or worker")
    return Context(role=role, supabase_url=supabase_origin(supabase_url), memory_url=validate_memory_url(memory_url) if role != "worker" else None, speech=speech)


def _check_ids(names: list[str], catalog: dict, label: str) -> None:
    unknown = sorted(set(names) - set(catalog))
    if unknown:
        raise click.ClickException(f"Unknown {label} MCP server ids: {', '.join(unknown)}")


def _write_if_changed(path: Path, data: dict, prefix: str) -> bool:
    """Atomically write `data` as JSON when it differs from the file; returns whether it was written."""
    content = json.dumps(data, indent=2, allow_nan=False) + "\n"
    if path.is_file() and path.read_text() == content:
        return False
    write_config(path, data, prefix)
    return True


def configure_bot_mcp(bot_dir: Path, names: list[str], *, role: str, supabase_url: str, memory_url: str | None = None, speech: bool = True) -> bool:
    """Write the Pi bot's `.pi/mcp.json`: owned ids are replaced by the declared ones, other entries are kept.

    Owned ids that are no longer declared are removed. Returns whether the file changed.
    """
    _check_ids(names, BOT_SERVERS, "bot")
    context = _context(role, supabase_url, memory_url, speech)
    path = bot_dir / ".pi/mcp.json"
    config = read_config(path)
    servers = config.get("mcpServers", {})
    if not isinstance(servers, dict):
        raise click.ClickException("mcpServers must be a JSON object")
    # Validate the Pi settings beside the file before any write.
    packages = read_config(bot_dir / ".pi/settings.json").get("packages", [])
    if not isinstance(packages, list):
        raise click.ClickException("packages must be a JSON array")
    kept = {name: value for name, value in servers.items() if name not in BOT_SERVERS}
    declared = {}
    for name in names:
        definition = render_bot_server(name, context)
        if definition is not None:
            declared[name] = definition
    config["mcpServers"] = {**kept, **declared}
    return _write_if_changed(path, config, ".mcp-")


def write_harness_config(pi_dir: Path, names: list[str]) -> bool:
    """Write the worker's `harness-mcp.json`, which the Antigravity proxy sends on each ACP session."""
    _check_ids(names, HARNESS_SERVERS, "harness")
    servers = [{"name": name, "url": HARNESS_SERVERS[name].url, **HARNESS_SERVERS[name].timeout_field()} for name in names]
    return _write_if_changed(pi_dir / "harness-mcp.json", {"servers": servers}, ".harness-mcp-")


def _register_claude(home: Path, name: str, server: HarnessServer) -> bool:
    """Add the user-scope Claude Code entry; an existing entry is kept. Returns whether it was added."""
    claude = shutil.which("claude")
    if not claude:
        raise click.ClickException("Install Claude Code (`claude` on PATH) before configuring a worker that declares harness MCP servers")
    env = {**os.environ, "HOME": str(home)}
    if subprocess.run([claude, "mcp", "get", name], env=env, capture_output=True).returncode == 0:
        return False
    config = {"type": "http", "url": server.url, **server.timeout_field()}
    result = subprocess.run([claude, "mcp", "add-json", "--scope", "user", name, json.dumps(config)], env=env, capture_output=True, text=True)
    if result.returncode != 0:
        raise click.ClickException(f"Could not register {name} with Claude Code: {result.stderr.strip() or result.stdout.strip()}")
    return True


def register_harness_mcp(home: Path, names: list[str]) -> list[tuple[str, bool]]:
    """Register each declared harness server with Claude Code. Returns `(label, added)` for each server."""
    _check_ids(names, HARNESS_SERVERS, "harness")
    return [(f"Claude Code mcp: {name}", _register_claude(home, name, HARNESS_SERVERS[name])) for name in sorted(set(names))]


def shared_harness_mcp(names: list[str]) -> list[str]:
    """Drop servers marked `shared = false`; unknown ids pass through so `register_harness_mcp` rejects them."""
    return [name for name in names if name not in HARNESS_SERVERS or HARNESS_SERVERS[name].shared]
