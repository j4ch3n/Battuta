"""Detached runner: executes a job's colab steps under one wall-clock deadline."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

STOP_TIMEOUT_SECONDS = 120
TIMEOUT_EXIT = 124


def _stop_session(session: str) -> None:
    # Best effort: `colab run` already releases its VM on success, so stop may find nothing.
    try:
        subprocess.run(
            ["colab", "stop", "-s", session],
            stdin=subprocess.DEVNULL,
            timeout=STOP_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def run_steps(steps: list[list[str]], deadline: float, session: str) -> tuple[int, str]:
    started = time.monotonic()
    for argv in steps:
        remaining = deadline - (time.monotonic() - started)
        if remaining <= 0:
            _stop_session(session)
            return TIMEOUT_EXIT, "deadline"
        try:
            result = subprocess.run(
                argv, stdin=subprocess.DEVNULL, timeout=remaining, check=False
            )
        except subprocess.TimeoutExpired:
            _stop_session(session)
            return TIMEOUT_EXIT, "deadline"
        except OSError:
            _stop_session(session)
            return 127, "step_not_found"
        if result.returncode != 0:
            _stop_session(session)
            return result.returncode, "step_failed"
    return 0, "completed"


def main(argv: list[str]) -> int:
    job_dir = Path(argv[1])
    record: dict[str, Any] = json.loads((job_dir / "job.json").read_text())
    code, reason = run_steps(
        record["steps"], record["deadline_seconds"], record["session"]
    )
    exit_record = {
        "exit_code": code,
        "reason": reason,
        "finished_at": datetime.now(UTC).isoformat(),
    }
    (job_dir / "exit.json").write_text(json.dumps(exit_record, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
