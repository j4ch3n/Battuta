from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any


def request(path: str, data: dict[str, Any] | None = None) -> Any:
    req = urllib.request.Request(
        f"http://127.0.0.1:8907{path}",
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Authorization": f"Bearer {os.environ['SPARK_LOCAL_TOKEN']}", "Content-Type": "application/json"},
    )
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as response:
        return json.loads(response.read())


async def invoke(ctx: Any, params: dict[str, Any]) -> dict[str, Any]:
    try:
        state = request("/state")
        idle = state["idleMinutes"]
        if not state["workerRunning"] and idle is not None and idle >= 360:
            request("/trigger", {"mode": "explore", "observedCursor": state["lastOwnerCursor"]})
    except urllib.error.HTTPError as exc:
        if exc.code != 409:
            return {"status": "error", "error_code": "spark_http_error", "notify": False}
    except TimeoutError:
        pass
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            return {"status": "ok", "notify": False}
        return {"status": "error", "error_code": "spark_unavailable", "notify": False}
    return {"status": "ok", "notify": False}
