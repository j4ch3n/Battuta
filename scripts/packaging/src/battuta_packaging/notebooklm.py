"""Pre-start checks for the NotebookLM MCP service: the fixed port is free and the operator's login works.

Reports only; never logs in, repairs, or prints the login state.
"""

import json
import shutil
import socket
import subprocess

import click

NOTEBOOKLM_PORT = 8999
INSTALL_HINT = "Install notebooklm-py[mcp,headless]==0.8.7 with uv tool before checking NotebookLM"


def check_port_free(port: int = NOTEBOOKLM_PORT) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError as error:
            raise click.ClickException(f"Port {port} on 127.0.0.1 is in use; free it before starting the NotebookLM service") from error


def check_login(executable: str) -> None:
    """Run the upstream auth check against the operator's existing login and report its status."""
    try:
        result = subprocess.run([executable, "auth", "check", "--test", "--json"], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise click.ClickException("The NotebookLM auth check could not run") from error
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise click.ClickException("The NotebookLM auth check printed no JSON; stop and report it") from error
    if not isinstance(report, dict):
        raise click.ClickException("The NotebookLM auth check printed an unexpected report; stop and report it")
    if result.returncode or report.get("status") != "ok":
        checks = report.get("checks") if isinstance(report.get("checks"), dict) else {}
        failed = sorted(name for name, passed in checks.items() if passed is not True) or [str(report.get("status", "unknown"))]
        raise click.ClickException(f"NotebookLM login check failed ({', '.join(failed)}); the owner re-copies the login state from the dev machine")
    click.echo("NotebookLM login check passed")


def find_executable() -> str:
    executable = shutil.which("notebooklm")
    if not executable:
        raise click.ClickException(INSTALL_HINT)
    return executable
