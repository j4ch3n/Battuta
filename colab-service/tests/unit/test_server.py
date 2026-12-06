from __future__ import annotations

import asyncio

import pytest
from click.testing import CliRunner

from battuta_colab import server


def test_main_help_exits_without_starting_server(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[str] = []
    monkeypatch.setattr(server.mcp, "run", lambda **kwargs: started.append("run"))
    result = CliRunner().invoke(server.main, ["--help"])
    assert result.exit_code == 0
    assert started == []


def test_server_exposes_the_four_machine_tools() -> None:
    tools = asyncio.run(server.mcp.list_tools())
    names = {tool.name for tool in tools}
    assert names == {"start_job", "job_status", "list_sessions", "stop_session"}
