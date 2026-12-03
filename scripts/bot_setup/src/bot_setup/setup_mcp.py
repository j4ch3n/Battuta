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
from typing import Callable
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


def assignment_server(supabase_url: str) -> dict:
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
    return {"url": supabase_url.rstrip("/") + "/functions/v1/assignments", "headers": {"apikey": "${SUPABASE_SECRET_KEY}", "X-Battuta-Projects-Root": "${BATTUTA_PROJECTS_ROOT_HEADER}"}, "exposure": "codemode", "description": "Shared project assignments, ordered TODOs, and local note paths"}


@dataclass(frozen=True)
class Context:
    role: str
    supabase_url: str
    memory_url: str | None
    speech: bool


def _require(context: Context, roles: tuple[str, ...], name: str) -> None:
    if context.role not in roles:
        raise click.ClickException(f"MCP server {name} is not available to {context.role} bots")


def _assignments(context: Context) -> dict:
    server = assignment_server(context.supabase_url)
    if context.role == "worker":
        server["exposure"] = "hidden"
        server["toolExposure"] = {name: "codemode" for name in ("list_assignments", "get_assignment", "prepare_notes", "locate_notes")}
    return server


def _assignment_files(context: Context) -> dict:
    _require(context, ("worker",), "assignment-files")
    return {"url": context.supabase_url.rstrip("/") + "/functions/v1/assignment-files", "headers": {"apikey": "${SUPABASE_SECRET_KEY}"}, "exposure": "hidden", "toolExposure": {name: "codemode" for name in ("list_assignment_files", "download_assignment_file")}}


def _linear(context: Context) -> dict:
    _require(context, ("cos", "manager"), "linear")
    return {"url": "https://mcp.linear.app/mcp", "headers": {"Authorization": "Bearer ${LINEAR_API_TOKEN}"}, "exposure": "codemode", "description": "Manage Linear issues, projects, and cycles"}


def _memory(context: Context) -> dict:
    _require(context, ("cos", "manager"), "memory")
    if context.role == "manager":
        return {
            "url": read_endpoint(context.memory_url or ""),
            "enabled": True,
            "exposure": "codemode",
            "description": "Read-only project memory: recall and project overviews",
        }
    # CoS gets the full endpoint for owner-confirmed memory_forget plus the project reads memory-client does not
    # already register (it provides memory_recall and memory_types); other full-endpoint tools stay hidden.
    return {
        "url": context.memory_url,
        "enabled": True,
        "exposure": "hidden",
        "toolExposure": {name: "codemode" for name in ("memory_forget", "memory_project_overview", "memory_project_descriptions")},
        "description": "Owner-confirmed memory forget plus project memory reads",
    }


def _speech(context: Context) -> dict | None:
    _require(context, ("cos", "worker"), "speech")
    if not context.speech:
        return None  # The deployment does not provision speech, so the server is omitted.
    return {"url": "http://127.0.0.1:8902/mcp", "exposure": "codemode"}


def _luma(context: Context) -> dict:
    _require(context, ("cos",), "luma")
    return {"url": "https://mcp.luma.com", "oauth": {"clientRegistration": "cimd"}, "exposure": "hidden", "toolExposure": {f"{verb}_*": "codemode" for verb in ("search", "lookup", "get", "list", "find")}, "description": "Discover Luma events and look up event/account details; read-only use"}


# Bot-scope servers: each id is its key in the bot's `.pi/mcp.json`, and its builder returns the definition for a role.
BOT_SERVERS: dict[str, Callable[[Context], dict | None]] = {
    "assignments": _assignments,
    "assignment-files": _assignment_files,
    "linear": _linear,
    "luma": _luma,
    "memory": _memory,
    "speech": _speech,
}


@dataclass(frozen=True)
class HarnessServer:
    url: str
    # Claude Code's per-server timeout, above the service's 900 s blocking cap. The Antigravity ACP session has
    # no timeout field, so the Antigravity side omits it.
    timeout_ms: int | None = None


HARNESS_SERVERS: dict[str, HarnessServer] = {"battuta-doc": HarnessServer(url="http://127.0.0.1:8903/mcp", timeout_ms=1_020_000)}


def _context(role: str, supabase_url: str, memory_url: str | None, speech: bool) -> Context:
    if role not in ROLES:
        raise click.ClickException("Bot role must be cos, manager or worker")
    return Context(role=role, supabase_url=supabase_url, memory_url=validate_memory_url(memory_url) if role != "worker" else None, speech=speech)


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
        definition = BOT_SERVERS[name](context)
        if definition is not None:
            declared[name] = definition
    config["mcpServers"] = {**kept, **declared}
    return _write_if_changed(path, config, ".mcp-")


def write_harness_config(pi_dir: Path, names: list[str]) -> bool:
    """Write the worker's `harness-mcp.json`, which the Antigravity proxy sends on each ACP session."""
    _check_ids(names, HARNESS_SERVERS, "harness")
    return _write_if_changed(pi_dir / "harness-mcp.json", {"servers": [{"name": name, "url": HARNESS_SERVERS[name].url} for name in names]}, ".harness-mcp-")


def _register_claude(home: Path, name: str, server: HarnessServer) -> bool:
    """Add the user-scope Claude Code entry; an existing entry is kept. Returns whether it was added."""
    claude = shutil.which("claude")
    if not claude:
        raise click.ClickException("Install Claude Code (`claude` on PATH) before configuring a worker that declares harness MCP servers")
    env = {**os.environ, "HOME": str(home)}
    if subprocess.run([claude, "mcp", "get", name], env=env, capture_output=True).returncode == 0:
        return False
    config = {"type": "http", "url": server.url, **({"timeout": server.timeout_ms} if server.timeout_ms is not None else {})}
    result = subprocess.run([claude, "mcp", "add-json", "--scope", "user", name, json.dumps(config)], env=env, capture_output=True, text=True)
    if result.returncode != 0:
        raise click.ClickException(f"Could not register {name} with Claude Code: {result.stderr.strip() or result.stdout.strip()}")
    return True


def register_harness_mcp(home: Path, names: list[str]) -> list[tuple[str, bool]]:
    """Register each declared harness server with Claude Code. Returns `(label, added)` for each server."""
    _check_ids(names, HARNESS_SERVERS, "harness")
    return [(f"Claude Code mcp: {name}", _register_claude(home, name, HARNESS_SERVERS[name])) for name in sorted(set(names))]
