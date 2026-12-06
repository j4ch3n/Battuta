"""Job records, argv building and the smoke gate for detached Colab script runs."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

GPU_TYPES = frozenset({"T4", "L4", "G4", "H100", "A100"})
TPU_TYPES = frozenset({"v5e1", "v6e1"})
SESSION_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
SMOKE_MARKER = "BATTUTA_SMOKE_PASS"
SMOKE_SECONDS = 600
FULL_SECONDS = 4 * 60 * 60
TAIL_LINES = 40
# Holds each detached runner until its status is read, so Popen is reaped and never GC-warns.
_detached: dict[int, subprocess.Popen[bytes]] = {}


class JobError(ValueError):
    """A request the job service refuses before starting anything."""


def state_dir() -> Path:
    raw = os.environ.get("BATTUTA_ML_STATE_DIR")
    return Path(raw).expanduser() if raw else Path.home() / ".local/state/battuta-ml"


def validate_session(session: str) -> str:
    if not SESSION_NAME.fullmatch(session):
        raise JobError("session name must be 1-64 letters, digits, '-' or '_'")
    return session


def build_colab_argv(
    session: str,
    script: str,
    script_args: list[str],
    gpu: str | None = None,
    tpu: str | None = None,
) -> list[str]:
    """Build the `colab run` argv as a list. Never joined into a shell string."""
    validate_session(session)
    argv = [
        "colab",
        "run",
        "--timeout",
        "0",
        "-s",
        session,
        *_accelerator_args(gpu, tpu),
    ]
    return [*argv, script, *script_args]


def _accelerator_args(gpu: str | None, tpu: str | None) -> list[str]:
    if gpu and tpu:
        raise JobError("choose one accelerator: a GPU or a TPU")
    if gpu:
        if gpu not in GPU_TYPES:
            raise JobError(f"unknown GPU {gpu!r}")
        return ["--gpu", gpu]
    if tpu:
        if tpu not in TPU_TYPES:
            raise JobError(f"unknown TPU {tpu!r}")
        return ["--tpu", tpu]
    return []


def build_notebook_steps(
    session: str, notebook: str, gpu: str | None = None, tpu: str | None = None
) -> list[list[str]]:
    """Allocate, run the notebook in that session, then release it. Every step is an argv list."""
    validate_session(session)
    new = ["colab", "new", "-s", session, *_accelerator_args(gpu, tpu)]
    return [
        new,
        ["colab", "exec", "-s", session, "-f", notebook],
        ["colab", "stop", "-s", session],
    ]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _job_dirs(root: Path) -> list[Path]:
    jobs = root / "jobs"
    return sorted(p for p in jobs.iterdir() if p.is_dir()) if jobs.is_dir() else []


def _read_json(path: Path) -> dict[str, Any] | None:
    return json.loads(path.read_text()) if path.is_file() else None


def smoke_passed(digest: str, root: Path) -> bool:
    """A passing smoke run exists for this exact script bytes and printed the marker."""
    for job_dir in _job_dirs(root):
        record = _read_json(job_dir / "job.json") or {}
        exit_record = _read_json(job_dir / "exit.json") or {}
        if not record.get("smoke") or record.get("script_sha256") != digest:
            continue
        log = job_dir / "run.log"
        if (
            exit_record.get("exit_code") == 0
            and log.is_file()
            and SMOKE_MARKER in log.read_text()
        ):
            return True
    return False


def start_job(
    script: str,
    script_args: list[str] | None = None,
    gpu: str | None = None,
    tpu: str | None = None,
    smoke: bool = False,
    session: str | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    root = root or state_dir()
    source = Path(script).expanduser()
    if source.suffix not in (".py", ".ipynb") or not source.is_file():
        raise JobError("job file must be an existing .py or .ipynb file")
    if source.suffix == ".ipynb" and script_args:
        raise JobError("notebooks take no arguments")
    digest = _sha256(source)
    if not smoke and not smoke_passed(digest, root):
        raise JobError("run a smoke job for this exact script first; it must pass")

    job_id = uuid.uuid4().hex[:12]
    session = validate_session(session or f"ml-{job_id[:6]}")
    job_dir = root / "jobs" / job_id
    job_dir.mkdir(parents=True, mode=0o700)
    copied = job_dir / source.name
    shutil.copy2(source, copied)

    if source.suffix == ".ipynb":
        steps = build_notebook_steps(session, str(copied), gpu, tpu)
    else:
        args = [*(script_args or []), "--smoke"] if smoke else list(script_args or [])
        steps = [build_colab_argv(session, str(copied), args, gpu, tpu)]
    record: dict[str, Any] = {
        "job_id": job_id,
        "session": session,
        "script": source.name,
        "script_sha256": digest,
        "smoke": smoke,
        "gpu": gpu,
        "tpu": tpu,
        "deadline_seconds": SMOKE_SECONDS if smoke else FULL_SECONDS,
        "steps": steps,
        "started_at": datetime.now(UTC).isoformat(),
    }
    (job_dir / "job.json").write_text(json.dumps(record, indent=2))

    with (job_dir / "run.log").open("ab") as log:
        proc = subprocess.Popen(
            [sys.executable, "-m", "battuta_colab.runner", str(job_dir)],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
        )
    record["pid"] = proc.pid
    _detached[proc.pid] = proc
    (job_dir / "job.json").write_text(json.dumps(record, indent=2))
    return {"job_id": job_id, "session": session, "smoke": smoke, "state": "running"}


def job_status(job_id: str, root: Path | None = None) -> dict[str, Any]:
    root = root or state_dir()
    job_dir = root / "jobs" / job_id
    record = _read_json(job_dir / "job.json")
    if record is None or not re.fullmatch(r"[0-9a-f]{12}", job_id):
        raise JobError("unknown job")
    exit_record = _read_json(job_dir / "exit.json")
    proc = _detached.get(record.get("pid"))
    if proc is not None and proc.poll() is not None:
        del _detached[record["pid"]]
    if exit_record is not None:
        state = "succeeded" if exit_record.get("exit_code") == 0 else "failed"
    else:
        state = "running" if _pid_alive(record.get("pid")) else "lost"
    log = job_dir / "run.log"
    lines = log.read_text(errors="replace").splitlines() if log.is_file() else []
    return {
        "job_id": job_id,
        "state": state,
        "session": record["session"],
        "smoke": record["smoke"],
        "exit_code": (exit_record or {}).get("exit_code"),
        "reason": (exit_record or {}).get("reason"),
        "log_tail": lines[-TAIL_LINES:],
    }


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def running_jobs(root: Path | None = None) -> dict[str, str]:
    """Map session name to job ID for jobs whose runner has not written an exit record."""
    root = root or state_dir()
    active: dict[str, str] = {}
    for job_dir in _job_dirs(root):
        record = _read_json(job_dir / "job.json") or {}
        if (job_dir / "exit.json").is_file() or "session" not in record:
            continue
        active[record["session"]] = record["job_id"]
    return active
