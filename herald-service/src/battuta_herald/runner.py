"""Monitored async subprocess runner with process-group kills and startup recovery."""

from __future__ import annotations

import asyncio
import codecs
import json
import logging
import os
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

import psutil
from pydantic import BaseModel, ConfigDict, ValidationError

from battuta_herald.config import HeraldError
from battuta_herald.locks import LockRecord, ProcessLockManager
from battuta_herald.logging_setup import get_drill_logger
from battuta_herald.drills import DrillInfo
from battuta_herald.schemas import InvokeResult
from battuta_herald.store import HeraldStore

SubprocessExitStatus = Literal["succeeded", "failed", "timed_out", "killed", "skipped_locked"]


class SubprocessOutcome(BaseModel):
    """Structured outcome returned by `SubprocessRunner.run_drill`."""

    model_config = ConfigDict(extra="forbid")

    exit_status: SubprocessExitStatus
    result: InvokeResult | None = None
    returncode: int | None = None
    pid: int | None = None
    pgid: int | None = None
    stdout: str = ""
    stderr: str = ""
    error_code: str | None = None
    error_message: str | None = None
    log_path: str | None = None


@dataclass
class _ActiveRun:
    job_id: str
    run_id: str
    drill_id: str
    proc: asyncio.subprocess.Process
    pgid: int
    kill_requested: bool = False
    kill_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    done_event: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass
class _AdoptedRun:
    job_id: str
    run_id: str
    pgid: int
    timeout_at: datetime
    store: HeraldStore
    kill_requested: bool = False
    kill_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    task: asyncio.Task[None] | None = None


async def _drain_stream(
    stream: asyncio.StreamReader | None,
    logger: logging.Logger,
    level: int,
    run_id: str,
) -> str:
    if stream is None:
        return ""
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    lines: list[str] = []
    buffer = ""
    while True:
        chunk = await stream.read(65536)
        if not chunk:
            break
        buffer += decoder.decode(chunk, final=False)
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            text = line.rstrip("\r")
            lines.append(text)
            logger.log(level, "[run=%s] %s", run_id, text)
    buffer += decoder.decode(b"", final=True)
    if buffer:
        text = buffer.rstrip("\r")
        lines.append(text)
        logger.log(level, "[run=%s] %s", run_id, text)
    return "\n".join(lines)


def _flush_logger(logger: logging.Logger) -> None:
    for handler in logger.handlers:
        handler.flush()


class SubprocessRunner:
    """Spawn, supervise, lock, and cleanly terminate drill subprocess groups."""

    def __init__(
        self,
        locks: ProcessLockManager,
        drills_dir: Path,
        *,
        kill_grace_seconds: float = 5.0,
        adopt_poll_seconds: float = 0.2,
        spark_local_token: str | None = None,
        owner_timezone: str | None = None,
    ) -> None:
        self.locks = locks
        self.drills_dir = Path(drills_dir)
        self._kill_grace_seconds = kill_grace_seconds
        self._adopt_poll_seconds = adopt_poll_seconds
        self._spark_local_token = spark_local_token
        self._owner_timezone = owner_timezone
        self._job_locks: dict[str, asyncio.Lock] = {}
        self._active_runs: dict[str, _ActiveRun] = {}
        self._adopted_runs: dict[str, _AdoptedRun] = {}

    def _get_job_lock(self, job_id: str) -> asyncio.Lock:
        lock = self._job_locks.get(job_id)
        if lock is None:
            lock = asyncio.Lock()
            self._job_locks[job_id] = lock
        return lock

    def resolve_python(self, drill: DrillInfo) -> Path:
        """Return `<drill_dir>/.venv/bin/python` if present, else `sys.executable`."""
        venv_python = drill.drill_dir / ".venv" / "bin" / "python"
        if venv_python.exists():
            return venv_python
        return Path(sys.executable)

    async def run_drill(
        self,
        drill: DrillInfo,
        *,
        job_id: str,
        run_id: str,
        params: dict[str, Any],
        timeout_seconds: int,
        callback_url: str,
        run_token: str,
        dry_run: bool,
    ) -> SubprocessOutcome:
        """Execute a script drill in its own process group with lock and timeout enforcement."""
        drill_logger = get_drill_logger(self.drills_dir, drill.drill_id)
        log_path = str((self.drills_dir / drill.drill_id / "logs" / "drill.log").resolve())

        if drill.drill_file is None or not drill.drill_file.is_file():
            return SubprocessOutcome(
                exit_status="failed",
                error_code="drill_missing",
                error_message=f"Drill {drill.drill_id!r} has no drill.py",
                log_path=log_path,
            )

        result_fd, result_name = tempfile.mkstemp(prefix=f"herald-res-{run_id}-", suffix=".json")
        os.close(result_fd)
        result_file = Path(result_name)
        os.chmod(result_file, 0o600)

        active: _ActiveRun | None = None
        lock_acquired = False
        proc: asyncio.subprocess.Process | None = None
        pgid: int | None = None
        stdout_task: asyncio.Task[str] | None = None
        stderr_task: asyncio.Task[str] | None = None

        try:
            job_lock = self._get_job_lock(job_id)
            async with job_lock:
                lock_status = self.locks.inspect(job_id)
                if lock_status.state == "alive":
                    existing_pid = lock_status.record.pid if lock_status.record else None
                    return SubprocessOutcome(
                        exit_status="skipped_locked",
                        error_code="job_locked",
                        error_message=f"Job {job_id!r} is already running (pid={existing_pid})",
                        log_path=log_path,
                    )
                if lock_status.state == "stale":
                    self.locks.force_remove(job_id)

                shim_path = Path(__file__).resolve().parent / "runner_shim.py"
                shim_dir = str(shim_path.parent)
                python_exe = self.resolve_python(drill)

                env = os.environ.copy()
                if self._spark_local_token is not None:
                    env["SPARK_LOCAL_TOKEN"] = self._spark_local_token
                if self._owner_timezone is not None:
                    env["HERALD_OWNER_TIMEZONE"] = self._owner_timezone
                env["HERALD_CALLBACK_URL"] = callback_url
                env["HERALD_RUN_TOKEN"] = run_token
                existing_pp = env.get("PYTHONPATH", "")
                env["PYTHONPATH"] = f"{shim_dir}{os.pathsep}{existing_pp}" if existing_pp else shim_dir

                proc = await asyncio.create_subprocess_exec(
                    str(python_exe),
                    str(shim_path),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=str(drill.drill_dir),
                    env=env,
                    start_new_session=True,
                )

                pid = proc.pid
                try:
                    pgid = os.getpgid(pid)
                except OSError:
                    pgid = pid

                try:
                    start_time = psutil.Process(pid).create_time()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    start_time = time.time()

                started_at = datetime.now(timezone.utc)
                timeout_at = started_at + timedelta(seconds=timeout_seconds)

                try:
                    self.locks.acquire(
                        job_id,
                        run_id,
                        pid,
                        pgid,
                        start_time,
                        timeout_at,
                        started_at=started_at,
                    )
                    lock_acquired = True
                except HeraldError as exc:
                    if exc.code == "job_locked":
                        await asyncio.to_thread(self.locks.kill_process_group, pgid, self._kill_grace_seconds)
                        await proc.wait()
                        return SubprocessOutcome(
                            exit_status="skipped_locked",
                            error_code="job_locked",
                            error_message=exc.message,
                            log_path=log_path,
                        )
                    raise

                active = _ActiveRun(
                    job_id=job_id,
                    run_id=run_id,
                    drill_id=drill.drill_id,
                    proc=proc,
                    pgid=pgid,
                )
                self._active_runs[run_id] = active

            stdin_payload = json.dumps(
                {
                    "drill_file": str(drill.drill_file),
                    "drill_dir": str(drill.drill_dir),
                    "job_id": job_id,
                    "run_id": run_id,
                    "drill_id": drill.drill_id,
                    "params": params,
                    "callback_url": callback_url,
                    "run_token": run_token,
                    "dry_run": dry_run,
                    "result_file": str(result_file),
                }
            ).encode("utf-8")

            stdout_task = asyncio.create_task(
                _drain_stream(proc.stdout, drill_logger, logging.INFO, run_id)
            )
            stderr_task = asyncio.create_task(
                _drain_stream(proc.stderr, drill_logger, logging.WARNING, run_id)
            )

            if proc.stdin is not None:
                try:
                    proc.stdin.write(stdin_payload)
                    await proc.stdin.drain()
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    proc.stdin.close()

            timed_out = False
            try:
                await asyncio.wait_for(proc.wait(), timeout=timeout_seconds)
            except TimeoutError:
                timed_out = True
                async with active.kill_lock:
                    if proc.returncode is None:
                        await asyncio.to_thread(self.locks.kill_process_group, pgid, self._kill_grace_seconds)
                await proc.wait()

            stdout_text, stderr_text = await asyncio.gather(stdout_task, stderr_task)
            _flush_logger(drill_logger)

            if active.kill_requested:
                return SubprocessOutcome(
                    exit_status="killed",
                    returncode=proc.returncode,
                    pid=pid,
                    pgid=pgid,
                    stdout=stdout_text,
                    stderr=stderr_text,
                    error_code="killed",
                    error_message="Drill run was killed",
                    log_path=log_path,
                )

            if timed_out:
                return SubprocessOutcome(
                    exit_status="timed_out",
                    returncode=proc.returncode,
                    pid=pid,
                    pgid=pgid,
                    stdout=stdout_text,
                    stderr=stderr_text,
                    error_code="timeout",
                    error_message=f"Drill timed out after {timeout_seconds}s",
                    log_path=log_path,
                )

            return self._parse_outcome(
                result_file=result_file,
                returncode=proc.returncode,
                pid=pid,
                pgid=pgid,
                stdout=stdout_text,
                stderr=stderr_text,
                log_path=log_path,
            )
        finally:
            try:
                if proc is not None and proc.returncode is None and pgid is not None:
                    if active is not None:
                        async with active.kill_lock:
                            if proc.returncode is None:
                                await asyncio.to_thread(
                                    self.locks.kill_process_group, pgid, self._kill_grace_seconds
                                )
                    else:
                        await asyncio.to_thread(
                            self.locks.kill_process_group, pgid, self._kill_grace_seconds
                        )
                    await proc.wait()
                for stream_task in (stdout_task, stderr_task):
                    if stream_task is not None and not stream_task.done():
                        stream_task.cancel()
                pending_streams = [t for t in (stdout_task, stderr_task) if t is not None]
                if pending_streams:
                    await asyncio.gather(*pending_streams, return_exceptions=True)
            finally:
                if active is not None:
                    self._active_runs.pop(run_id, None)
                    active.done_event.set()
                if lock_acquired:
                    self.locks.release(job_id, run_id)
                result_file.unlink(missing_ok=True)

    def _parse_outcome(
        self,
        *,
        result_file: Path,
        returncode: int | None,
        pid: int,
        pgid: int,
        stdout: str,
        stderr: str,
        log_path: str,
    ) -> SubprocessOutcome:
        if not result_file.is_file():
            return SubprocessOutcome(
                exit_status="failed",
                returncode=returncode,
                pid=pid,
                pgid=pgid,
                stdout=stdout,
                stderr=stderr,
                error_code="subprocess_failed",
                error_message=f"Drill exited with code {returncode} without writing result",
                log_path=log_path,
            )

        raw_text = result_file.read_text(encoding="utf-8", errors="replace").strip()
        if not raw_text:
            return SubprocessOutcome(
                exit_status="failed",
                returncode=returncode,
                pid=pid,
                pgid=pgid,
                stdout=stdout,
                stderr=stderr,
                error_code="subprocess_failed",
                error_message=f"Drill exited with code {returncode} without producing InvokeResult",
                log_path=log_path,
            )

        try:
            payload = json.loads(raw_text)
        except ValueError as exc:
            return SubprocessOutcome(
                exit_status="failed",
                returncode=returncode,
                pid=pid,
                pgid=pgid,
                stdout=stdout,
                stderr=stderr,
                error_code="invalid_invoke_result",
                error_message=f"Malformed result JSON: {exc}",
                log_path=log_path,
            )

        if not isinstance(payload, dict) or not payload.get("ok"):
            err_code = payload.get("error_code") if isinstance(payload, dict) else None
            err_msg = payload.get("error_message") if isinstance(payload, dict) else None
            return SubprocessOutcome(
                exit_status="failed",
                returncode=returncode,
                pid=pid,
                pgid=pgid,
                stdout=stdout,
                stderr=stderr,
                error_code=str(err_code or "drill_exception"),
                error_message=str(err_msg or f"Drill failed with exit code {returncode}"),
                log_path=log_path,
            )

        try:
            invoke_result = InvokeResult.model_validate(payload.get("result"))
        except ValidationError as exc:
            return SubprocessOutcome(
                exit_status="failed",
                returncode=returncode,
                pid=pid,
                pgid=pgid,
                stdout=stdout,
                stderr=stderr,
                error_code="invalid_invoke_result",
                error_message=f"Invalid InvokeResult: {exc}",
                log_path=log_path,
            )

        return SubprocessOutcome(
            exit_status="succeeded",
            result=invoke_result,
            returncode=returncode,
            pid=pid,
            pgid=pgid,
            stdout=stdout,
            stderr=stderr,
            log_path=log_path,
        )

    async def kill_run(self, run_id: str) -> bool:
        """Terminate an active or adopted drill run's process group and release its lock."""
        active = self._active_runs.get(run_id)
        if active is not None:
            active.kill_requested = True
            async with active.kill_lock:
                if active.proc.returncode is None:
                    await asyncio.to_thread(self.locks.kill_process_group, active.pgid, self._kill_grace_seconds)
            await active.done_event.wait()
            return True

        adopted = self._adopted_runs.get(run_id)
        if adopted is not None:
            adopted.kill_requested = True
            async with adopted.kill_lock:
                await asyncio.to_thread(self.locks.kill_process_group, adopted.pgid, self._kill_grace_seconds)
                self.locks.release(adopted.job_id, run_id)
            if adopted.task is not None:
                await adopted.task
            return True

        for record in self.locks.scan_locks():
            if record.run_id == run_id:
                status = self.locks.inspect(record.job_id)
                if status.state == "alive":
                    await asyncio.to_thread(self.locks.kill_process_group, record.pgid, self._kill_grace_seconds)
                    self.locks.release(record.job_id, run_id)
                    return True
                self.locks.force_remove(record.job_id)
                return False

        return False

    async def _monitor_adopted_run(self, adopted: _AdoptedRun) -> None:
        try:
            while True:
                if adopted.kill_requested:
                    await self._finish_adopted_if_running(
                        adopted.store,
                        adopted.run_id,
                        status="killed",
                        error_code="killed",
                        error_message="Adopted run was killed",
                    )
                    return

                status = self.locks.inspect(adopted.job_id)
                if status.state != "alive" or (
                    status.record is not None and status.record.run_id != adopted.run_id
                ):
                    self.locks.release(adopted.job_id, adopted.run_id)
                    await self._finish_adopted_if_running(
                        adopted.store,
                        adopted.run_id,
                        status="interrupted",
                        error_code="adopted_run_exited",
                        error_message="Adopted run exited after daemon restart without result channel",
                    )
                    return

                if datetime.now(timezone.utc) >= adopted.timeout_at:
                    async with adopted.kill_lock:
                        await asyncio.to_thread(
                            self.locks.kill_process_group,
                            adopted.pgid,
                            self._kill_grace_seconds,
                        )
                        self.locks.release(adopted.job_id, adopted.run_id)
                    final_status: Literal["killed", "timed_out"] = (
                        "killed" if adopted.kill_requested else "timed_out"
                    )
                    await self._finish_adopted_if_running(
                        adopted.store,
                        adopted.run_id,
                        status=final_status,
                        error_code=final_status if final_status == "killed" else "timeout",
                        error_message=(
                            "Adopted run was killed"
                            if final_status == "killed"
                            else "Adopted run exceeded timeout_at"
                        ),
                    )
                    return

                await asyncio.sleep(self._adopt_poll_seconds)
        except asyncio.CancelledError:
            async with adopted.kill_lock:
                await asyncio.to_thread(
                    self.locks.kill_process_group,
                    adopted.pgid,
                    self._kill_grace_seconds,
                )
                self.locks.release(adopted.job_id, adopted.run_id)
            await self._finish_adopted_if_running(
                adopted.store,
                adopted.run_id,
                status="killed",
                error_code="killed",
                error_message="Adopted run terminated during shutdown",
            )
            raise
        finally:
            self._adopted_runs.pop(adopted.run_id, None)

    @staticmethod
    async def _finish_adopted_if_running(
        store: HeraldStore,
        run_id: str,
        *,
        status: Literal["interrupted", "timed_out", "killed"],
        error_code: str,
        error_message: str,
    ) -> None:
        run = await store.get_run(run_id)
        if run is not None and run.status == "running":
            await store.finish_run(
                run_id,
                status=status,
                error_code=error_code,
                error_message=error_message,
            )

    async def recover_on_startup(self, store: HeraldStore) -> list[str]:
        """Reconcile existing lockfiles and orphaned running DB rows on daemon startup."""
        recovered_run_ids: list[str] = []
        seen_run_ids: set[str] = set()
        now = datetime.now(timezone.utc)

        for lock_file in self.locks.list_lock_files():
            job_id = lock_file.stem
            status = self.locks.inspect(job_id)
            if status.record is None:
                self.locks.force_remove(job_id)
                continue

            record: LockRecord = status.record
            seen_run_ids.add(record.run_id)

            if status.state == "stale":
                # Never kill a mismatched or missing PID; only remove the stale lockfile.
                self.locks.force_remove(record.job_id)
                await self._finish_adopted_if_running(
                    store,
                    record.run_id,
                    status="interrupted",
                    error_code="process_lost",
                    error_message=f"Recovered stale lock on startup ({status.reason})",
                )
                recovered_run_ids.append(record.run_id)
                continue

            if now >= record.timeout_at:
                await asyncio.to_thread(self.locks.kill_process_group, record.pgid, self._kill_grace_seconds)
                self.locks.release(record.job_id, record.run_id)
                await self._finish_adopted_if_running(
                    store,
                    record.run_id,
                    status="timed_out",
                    error_code="timeout",
                    error_message="Recovered process exceeded timeout_at on startup",
                )
                recovered_run_ids.append(record.run_id)
                continue

            adopted = _AdoptedRun(
                job_id=record.job_id,
                run_id=record.run_id,
                pgid=record.pgid,
                timeout_at=record.timeout_at,
                store=store,
            )
            adopted.task = asyncio.create_task(self._monitor_adopted_run(adopted))
            self._adopted_runs[record.run_id] = adopted
            recovered_run_ids.append(record.run_id)

        running_rows = await store.list_runs(status="running", limit=500)
        for run in running_rows:
            if run.id in seen_run_ids:
                continue
            await store.finish_run(
                run.id,
                status="interrupted",
                error_code="daemon_restarted",
                error_message="Run was marked running on startup with no active lockfile",
            )
            recovered_run_ids.append(run.id)

        return recovered_run_ids

    async def shutdown_all(self) -> None:
        """Terminate all active and adopted drill process groups and release their locks."""
        active_ids = list(self._active_runs)
        adopted_ids = list(self._adopted_runs)

        await asyncio.gather(
            *(self.kill_run(run_id) for run_id in active_ids),
            *(self.kill_run(run_id) for run_id in adopted_ids),
        )
