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


def conversation(state: dict[str, Any]) -> dict[str, Any]:
    """New owner turns, with the assistant turns since the last processed one; empty without new owner text."""
    turns, fresh = state["turns"], set(state["unprocessedOwnerCursors"])
    processed = [i for i, turn in enumerate(turns) if turn["role"] == "owner" and turn["cursor"] not in fresh]
    recent = turns[processed[-1] + 1 :] if processed else turns
    if not any(turn["role"] == "owner" for turn in recent):
        return {}
    return {"turns": [{"role": turn["role"], "text": turn["text"]} for turn in recent]}


async def invoke(ctx: Any, params: dict[str, Any]) -> dict[str, Any]:
    if not os.environ.get("SPARK_LOCAL_TOKEN"):
        return failed("spark_token_missing", "SPARK_LOCAL_TOKEN is not set for Herald; see docs/spark.md.")
    try:
        state = request("/state")
        idle = state["idleMinutes"]
        cursor = state["lastOwnerCursor"]
        if state["workerRunning"] or not state["hasUnprocessed"] or idle is None or idle < 8 or not cursor:
            return {"status": "ok", "notify": False}
        data = conversation(state)
        if not data:
            request("/state/ack", {"cursor": cursor})
            return {"status": "ok", "notify": False}
        try:
            seed = await ctx.decide(
                "Do the owner's messages raise a topic worth recording as a curiosity seed?",
                true_when=(
                    "In their own words, the owner shows interest in a subject beyond the task at hand: "
                    "asks how or why it works, says they are curious, reading or learning about it, "
                    "or keeps returning to it."
                ),
                false_when=(
                    "The owner only gives instructions, confirmations, small talk, or scheduling and status "
                    "requests about current work, or only the assistant raises the subject."
                ),
                data=data,
            )
            follow_up = await ctx.decide(
                "Are there new, changed, or resolved follow-ups or drill requests?",
                true_when="A follow-up or Spark-owned drill should be created, changed, or resolved.",
                false_when="No follow-up needs attention.",
                data=data,
            )
        except Exception as error:
            return failed("spark_decision_failed", f"Spark triage decision failed ({type(error).__name__}).")
        categories = [name for name, decision in (("curiosity_seed", seed), ("follow_up", follow_up)) if decision.notify]
        if categories:
            request("/trigger", {"mode": "triage", "observedCursor": cursor, "categories": categories})
        else:
            request("/state/ack", {"cursor": cursor})
    except urllib.error.HTTPError as error:
        # 409 means a Spark run is already busy; a later scheduled run picks the work up.
        if error.code != 409:
            return failed("spark_rejected", f"Spark API returned HTTP {error.code}.")
    except (urllib.error.URLError, TimeoutError):
        return failed("spark_unreachable", "Spark API on 127.0.0.1:8907 did not respond; check that CoS is running.")
    except KeyError as error:
        return failed("spark_bad_response", f"Spark API response lacks {error}.")
    return {"status": "ok", "notify": False}
