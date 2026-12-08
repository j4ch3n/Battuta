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
        cursor = state["lastOwnerCursor"]
        if state["workerRunning"] or not state["hasUnprocessed"] or state["unprocessedTruncated"] or idle is None or idle < 15 or not cursor:
            return {"status": "ok", "notify": False}
        seed = await ctx.decide(
            "Does this conversation suggest a curiosity seed?",
            true_when="There is a durable interest worth exploring.",
            false_when="No durable interest is apparent.",
            data=state,
        )
        follow_up = await ctx.decide(
            "Are there new, changed, or resolved follow-ups?",
            true_when="A follow-up should be created, changed, or resolved.",
            false_when="No follow-up needs attention.",
            data=state,
        )
        categories = [name for name, decision in (("curiosity_seed", seed), ("follow_up", follow_up)) if decision.notify]
        if categories:
            request("/trigger", {"mode": "triage", "observedCursor": cursor, "categories": categories})
        else:
            request("/state/ack", {"cursor": cursor})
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
