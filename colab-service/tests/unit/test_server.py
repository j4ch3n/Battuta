from __future__ import annotations

import asyncio

from battuta_colab import server


def test_server_exposes_the_four_machine_tools() -> None:
    tools = asyncio.run(server.mcp.list_tools())
    names = {tool.name for tool in tools}
    assert names == {"start_job", "job_status", "list_sessions", "stop_session"}
