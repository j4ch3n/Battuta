"""Colab session listing and confirmation-gated stopping for CoS."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from battuta_colab import jobs

SESSION_LINE = re.compile(
    r"^\[(?P<name>[^\]]+)\]\s+\S+\s+\|\s+Hardware:\s+(?P<hardware>[^|]+?)\s+\|"
)
STATUS_LINE = re.compile(r"^\[(?P<name>[^\]]+)\].*\bStatus:\s+(?P<status>\w+)")


def parse_sessions(sessions_text: str, status_text: str) -> list[dict[str, str]]:
    statuses = {}
    for line in status_text.splitlines():
        match = STATUS_LINE.match(line)
        if match:
            statuses[match["name"]] = match["status"]
    sessions = []
    for line in sessions_text.splitlines():
        match = SESSION_LINE.match(line)
        if match:
            name = match["name"]
            sessions.append(
                {
                    "name": name,
                    "hardware": match["hardware"].strip(),
                    "state": statuses.get(name, "UNKNOWN"),
                }
            )
    return sessions


def _colab(*args: str) -> str:
    result = subprocess.run(
        ["colab", *args],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=120,
        check=False,
    )
    return result.stdout + result.stderr


def list_sessions(root: Path | None = None) -> list[dict[str, Any]]:
    sessions = parse_sessions(_colab("sessions"), _colab("status"))
    linked = jobs.running_jobs(root)
    for session in sessions:
        session["job_id"] = linked.get(session["name"])
    return sessions


def stop_session(
    name: str, confirmed: bool = False, force: bool = False, root: Path | None = None
) -> dict[str, Any]:
    """Stop a session. Anything not IDLE needs the owner's confirmation, unless force is set."""
    jobs.validate_session(name)
    session = next((s for s in list_sessions(root) if s["name"] == name), None)
    if session is None:
        return {"stopped": False, "reason": "no such session"}
    if session["state"] != "IDLE" and not (confirmed or force):
        log_tail: list[str] = []
        if session["job_id"]:
            log_tail = jobs.job_status(session["job_id"], root)["log_tail"]
        return {
            "stopped": False,
            "requires_confirmation": True,
            "job_id": session["job_id"],
            "log_tail": log_tail,
        }
    result = subprocess.run(
        ["colab", "stop", "-s", name],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=120,
        check=False,
    )
    return {"stopped": result.returncode == 0, "session": name}
