"""stdio MCP server `colab-machines`: detached ML jobs and Colab session control."""

from __future__ import annotations

from typing import Any

import click
from mcp.server.fastmcp import FastMCP

from battuta_colab import jobs, machines

HOST = "127.0.0.1"
PORT = (
    8906  # long-running host-local service; see the port allocation rule in AGENTS.md
)

mcp = FastMCP("colab-machines", host=HOST, port=PORT)


@mcp.tool()
def start_job(
    script: str,
    script_args: list[str] | None = None,
    gpu: str | None = None,
    tpu: str | None = None,
    smoke: bool = False,
) -> dict[str, Any]:
    """Start a detached Colab job for a local .py script or .ipynb notebook; returns its job ID at once."""
    return jobs.start_job(script, script_args, gpu=gpu, tpu=tpu, smoke=smoke)


@mcp.tool()
def job_status(job_id: str) -> dict[str, Any]:
    """Report a job's state, exit code and log tail. Reads local files only."""
    return jobs.job_status(job_id)


@mcp.tool()
def list_sessions() -> list[dict[str, Any]]:
    """List Colab sessions on the account with state and any linked job ID."""
    return machines.list_sessions()


@mcp.tool()
def stop_session(
    name: str, confirmed: bool = False, force: bool = False
) -> dict[str, Any]:
    """Stop a session. A busy session returns requires_confirmation; repeat with confirmed=True after the owner agrees, or force=True to stop it at once."""
    return machines.stop_session(name, confirmed=confirmed, force=force)


@click.command(help=__doc__)
def main() -> None:
    mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
