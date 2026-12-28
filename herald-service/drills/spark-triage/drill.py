from __future__ import annotations

import json
import os
import re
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


SECRET_PATTERNS = (
    (re.compile(r"Bearer\s+\S+", re.IGNORECASE), "[redacted]"),
    (re.compile(r"(?i)\b(api[_-]?key|key|token|secret|password)(\s*[=:]\s*)\S+"), r"\1\2[redacted]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{6,}"), "[redacted]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{8,}"), "[redacted]"),
    (re.compile(r"[A-Za-z0-9+/_-]{32,}={0,2}"), "[redacted]"),
)


def redact(text: str) -> str:
    for pattern, replacement in SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return " ".join(text.split())[:160]


def decision_failure(error: Exception) -> str:
    """Describe a failed decision callback by status, code and redacted message; duck-typed, no Herald import."""
    name = type(error).__name__
    status, code = getattr(error, "status_code", None), getattr(error, "code", None)
    if status is None or code is None:
        return f"Spark triage decision failed ({name})."
    return f"Spark triage decision failed ({name}, HTTP {status}, code {code}): {redact(str(getattr(error, 'message', '')))}"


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
            return failed("spark_decision_failed", decision_failure(error))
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
