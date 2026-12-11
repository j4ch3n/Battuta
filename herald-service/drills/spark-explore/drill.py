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


def failed(code: str, message: str) -> dict[str, Any]:
    return {"status": "error", "notify": False, "error_code": code, "message": message}


async def invoke(ctx: Any, params: dict[str, Any]) -> dict[str, Any]:
    if not os.environ.get("SPARK_LOCAL_TOKEN"):
        return failed("spark_token_missing", "SPARK_LOCAL_TOKEN is not set for Herald; see docs/spark.md.")
    try:
        state = request("/state")
        idle = state["idleMinutes"]
        if not state["workerRunning"] and idle is not None and idle >= 360:
            request("/trigger", {"mode": "explore", "observedCursor": state["lastOwnerCursor"]})
    except urllib.error.HTTPError as error:
        # 409 means a Spark run is already busy; a later scheduled run picks the work up.
        if error.code != 409:
            return failed("spark_rejected", f"Spark API returned HTTP {error.code}.")
    except (urllib.error.URLError, TimeoutError):
        return failed("spark_unreachable", "Spark API on 127.0.0.1:8907 did not respond; check that CoS is running.")
    except KeyError as error:
        return failed("spark_bad_response", f"Spark API response lacks {error}.")
    return {"status": "ok", "notify": False}
