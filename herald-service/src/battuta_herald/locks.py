"""Atomic restart-safe process lockfiles and process-group kill helpers."""

from __future__ import annotations

import os
import signal
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import psutil
from pydantic import BaseModel, ConfigDict, ValidationError

from battuta_herald.config import HeraldError

LockState = Literal["none", "alive", "stale"]


class LockRecord(BaseModel):
    """Persisted metadata inside `<locks_dir>/<job_id>.lock`."""

    model_config = ConfigDict(extra="forbid")

    job_id: str
    run_id: str
    pid: int
    pgid: int
    process_start_time: float
    started_at: datetime
    timeout_at: datetime


class LockStatus(BaseModel):
    """Liveness evaluation result for a job lockfile."""

    model_config = ConfigDict(extra="forbid")

    state: LockState
    record: LockRecord | None = None
    reason: str | None = None


def _coerce_utc(value: datetime | str, label: str) -> datetime:
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value)
    else:
        parsed = value
    if parsed.tzinfo is None:
        raise HeraldError("invalid_timestamp", f"{label} must be timezone-aware")
    return parsed.astimezone(timezone.utc)


def _pgid_has_live_processes(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except (ProcessLookupError, PermissionError):
        return False

    for proc in psutil.process_iter(["pid", "status"]):
        try:
            if os.getpgid(proc.info["pid"]) == pgid and proc.info["status"] != psutil.STATUS_ZOMBIE:
                return True
        except (ProcessLookupError, PermissionError, psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


class ProcessLockManager:
    """Manage atomic `0600` job lockfiles with `psutil` PID-reuse detection."""

    def __init__(self, locks_dir: Path) -> None:
        self.locks_dir = Path(locks_dir)
        self.locks_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.locks_dir, 0o700)

    def _lock_path(self, job_id: str) -> Path:
        if not job_id or "/" in job_id or "\\" in job_id or ".." in job_id or "\x00" in job_id:
            raise HeraldError("invalid_job_id", f"Unsafe job_id for lockfile: {job_id!r}")
        return self.locks_dir / f"{job_id}.lock"

    def acquire(
        self,
        job_id: str,
        run_id: str,
        pid: int,
        pgid: int,
        start_time: float,
        timeout_at: datetime | str,
        *,
        started_at: datetime | str | None = None,
    ) -> Path:
        """Atomically create `<job_id>.lock` via `O_CREAT | O_EXCL` with `0600` permissions."""
        lock_path = self._lock_path(job_id)
        now_utc = datetime.now(timezone.utc)
        record = LockRecord(
            job_id=job_id,
            run_id=run_id,
            pid=pid,
            pgid=pgid,
            process_start_time=start_time,
            started_at=_coerce_utc(started_at or now_utc, "started_at"),
            timeout_at=_coerce_utc(timeout_at, "timeout_at"),
        )
        payload = record.model_dump_json().encode("utf-8")

        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as exc:
            raise HeraldError("job_locked", f"Job {job_id!r} is already locked") from exc

        opened_file = False
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as handle:
                opened_file = True
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
        except BaseException:
            if not opened_file:
                os.close(fd)
            lock_path.unlink(missing_ok=True)
            raise
        return lock_path

    def write_lock(
        self,
        job_id: str,
        *,
        run_id: str,
        pid: int,
        pgid: int,
        process_start_time: float,
        started_at: datetime | str,
        timeout_at: datetime | str,
    ) -> Path:
        """Atomically write or replace a lockfile with `0600` permissions."""
        lock_path = self._lock_path(job_id)
        record = LockRecord(
            job_id=job_id,
            run_id=run_id,
            pid=pid,
            pgid=pgid,
            process_start_time=process_start_time,
            started_at=_coerce_utc(started_at, "started_at"),
            timeout_at=_coerce_utc(timeout_at, "timeout_at"),
        )
        payload = record.model_dump_json().encode("utf-8")
        fd, tmp_name = tempfile.mkstemp(dir=self.locks_dir, prefix=f".{job_id}.", suffix=".tmp")
        tmp_path = Path(tmp_name)
        opened_file = False
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as handle:
                opened_file = True
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, lock_path)
            os.chmod(lock_path, 0o600)
        except BaseException:
            if not opened_file:
                os.close(fd)
            tmp_path.unlink(missing_ok=True)
            raise
        return lock_path

    def release(self, job_id: str, run_id: str | None = None) -> None:
        """Remove `<job_id>.lock` if present and owned by `run_id` (when specified)."""
        lock_path = self._lock_path(job_id)
        if not lock_path.exists():
            return
        if run_id is not None:
            record = self._read_lock_file(lock_path)
            if record is not None and record.run_id != run_id:
                return
        lock_path.unlink(missing_ok=True)

    def force_remove(self, job_id: str) -> None:
        """Unconditionally remove `<job_id>.lock` if present."""
        self._lock_path(job_id).unlink(missing_ok=True)

    def _read_lock_file(self, lock_path: Path) -> LockRecord | None:
        try:
            raw = lock_path.read_text(encoding="utf-8")
            return LockRecord.model_validate_json(raw)
        except (OSError, UnicodeDecodeError, ValidationError):
            return None

    def inspect(self, job_id: str) -> LockStatus:
        """Inspect lockfile liveness using PID existence and `psutil` create_time comparison."""
        lock_path = self._lock_path(job_id)
        if not lock_path.exists():
            return LockStatus(state="none")

        record = self._read_lock_file(lock_path)
        if record is None:
            return LockStatus(state="stale", record=None, reason="corrupt_lockfile")

        if record.pid <= 0:
            return LockStatus(state="stale", record=record, reason="invalid_pid")

        try:
            proc = psutil.Process(record.pid)
            status = proc.status()
            if status == psutil.STATUS_ZOMBIE:
                return LockStatus(state="stale", record=record, reason="zombie_process")
            actual_start_time = proc.create_time()
        except psutil.NoSuchProcess:
            return LockStatus(state="stale", record=record, reason="process_not_found")
        except psutil.AccessDenied:
            return LockStatus(state="stale", record=record, reason="access_denied")

        # PIDs can wrap/reuse across reboots or long uptime; mismatch means unrelated process.
        if abs(actual_start_time - record.process_start_time) >= 1.0:
            return LockStatus(state="stale", record=record, reason="pid_reused")

        return LockStatus(state="alive", record=record)

    def list_lock_files(self) -> list[Path]:
        """Return sorted `*.lock` paths under `locks_dir`."""
        if not self.locks_dir.exists():
            return []
        return sorted(p for p in self.locks_dir.glob("*.lock") if p.is_file())

    def scan_locks(self) -> list[LockRecord]:
        """Return all valid parsed `LockRecord` entries under `locks_dir`."""
        records: list[LockRecord] = []
        for path in self.list_lock_files():
            record = self._read_lock_file(path)
            if record is not None:
                records.append(record)
        return records

    def kill_process_group(self, pgid: int, grace_seconds: float = 5.0) -> None:
        """Send `SIGTERM` to `-pgid`, wait up to `grace_seconds`, and escalate to `SIGKILL`."""
        own_pgid = os.getpgid(0)
        if pgid <= 1 or pgid == own_pgid:
            raise HeraldError("invalid_pgid", f"Refusing to kill unsafe process group pgid={pgid}")

        try:
            os.killpg(pgid, signal.SIGTERM)
        except ProcessLookupError:
            return

        deadline = time.monotonic() + max(0.0, grace_seconds)
        while time.monotonic() < deadline:
            if not _pgid_has_live_processes(pgid):
                return
            time.sleep(0.05)

        if _pgid_has_live_processes(pgid):
            try:
                os.killpg(pgid, signal.SIGKILL)
            except ProcessLookupError:
                return
