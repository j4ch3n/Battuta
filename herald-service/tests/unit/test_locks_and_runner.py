from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import signal
import stat
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import psutil
import pytest

from battuta_herald.config import HeraldError
from battuta_herald.locks import ProcessLockManager
from battuta_herald.drills import DrillInfo
from battuta_herald.runner import SubprocessRunner
from battuta_herald.schemas import CronSchedule, InvokeResult, JobCreate
from battuta_herald.sdk import HeraldCallbackError, HeraldContext
from battuta_herald.store import HeraldStore


@pytest.fixture(autouse=True)
def cleanup_herald_loggers():
    yield
    for name, logger in list(logging.Logger.manager.loggerDict.items()):
        if isinstance(logger, logging.Logger) and name.startswith("battuta_herald."):
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                handler.close()


def _make_script_drill(tmp_path: Path, drill_id: str, code: str) -> DrillInfo:
    drill_dir = tmp_path / "drills" / drill_id
    drill_dir.mkdir(parents=True, exist_ok=True)
    manifest_file = drill_dir / "manifest.toml"
    manifest_file.write_text(f'kind = "script"\ndescription = "{drill_id}"\nparams_schema = {{}}\n', encoding="utf-8")
    pyproject_file = drill_dir / "pyproject.toml"
    pyproject_file.write_text(f'[project]\nname = "herald-drill-{drill_id}"\nversion = "0.1.0"\n', encoding="utf-8")
    drill_file = drill_dir / "drill.py"
    drill_file.write_text(code, encoding="utf-8")
    return DrillInfo(
        drill_id=drill_id,
        kind="script",
        status="ready",
        description=drill_id,
        drill_dir=drill_dir,
        manifest_file=manifest_file,
        drill_file=drill_file,
        pyproject_file=pyproject_file,
        errors=[],
    )


def test_lock_detects_pid_reuse_via_create_time_mismatch(tmp_path: Path) -> None:
    mgr = ProcessLockManager(tmp_path / "locks")
    assert (tmp_path / "locks").stat().st_mode & 0o777 == 0o700
    assert mgr.inspect("job-1").state == "none"

    lock_path = mgr.write_lock(
        "job-1",
        run_id="r1",
        pid=os.getpid(),
        pgid=os.getpgid(0),
        process_start_time=1.0,
        started_at="2026-12-06T00:00:00Z",
        timeout_at="2099-01-01T00:00:00Z",
    )
    assert stat.S_IMODE(lock_path.stat().st_mode) == 0o600
    status = mgr.inspect("job-1")
    assert status.state == "stale"
    assert status.record is not None
    assert status.record.run_id == "r1"


def test_lock_acquire_is_exclusive_and_release_checks_run_id(tmp_path: Path) -> None:
    mgr = ProcessLockManager(tmp_path / "locks")
    now = datetime.now(timezone.utc)
    proc = psutil.Process(os.getpid())

    lock_path = mgr.acquire(
        "job-2",
        "run-a",
        os.getpid(),
        os.getpgid(0),
        proc.create_time(),
        now + timedelta(minutes=5),
    )
    assert lock_path.exists()
    assert stat.S_IMODE(lock_path.stat().st_mode) == 0o600
    assert mgr.inspect("job-2").state == "alive"
    assert len(mgr.scan_locks()) == 1

    with pytest.raises(HeraldError) as exc:
        mgr.acquire(
            "job-2",
            "run-b",
            os.getpid(),
            os.getpgid(0),
            proc.create_time(),
            now + timedelta(minutes=5),
        )
    assert exc.value.code == "job_locked"

    # Releasing with a non-matching run_id must keep the active lock intact.
    mgr.release("job-2", "run-b")
    assert mgr.inspect("job-2").state == "alive"

    mgr.release("job-2", "run-a")
    assert mgr.inspect("job-2").state == "none"


def test_lock_handles_corrupt_lockfile_and_kill_group_escalates_sigkill(tmp_path: Path) -> None:
    mgr = ProcessLockManager(tmp_path / "locks")
    bad_lock = (tmp_path / "locks" / "corrupt-job.lock")
    bad_lock.write_text("{not valid json", encoding="utf-8")
    assert mgr.inspect("corrupt-job").state == "stale"

    # Spawn a process in its own session that traps SIGTERM so kill_process_group escalates to SIGKILL.
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import signal, time; signal.signal(signal.SIGTERM, lambda *_: None); "
            "print('ready', flush=True); time.sleep(30)",
        ],
        stdout=subprocess.PIPE,
        start_new_session=True,
        text=True,
    )
    try:
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "ready"
        pgid = os.getpgid(proc.pid)
        mgr.kill_process_group(pgid, grace_seconds=0.2)
        rc = proc.wait(timeout=3)
        assert rc == -signal.SIGKILL
    finally:
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3)


async def test_runner_kills_hung_subprocess_group_on_timeout(tmp_path: Path) -> None:
    drills_dir = tmp_path / "drills"
    locks = ProcessLockManager(tmp_path / "locks")
    runner = SubprocessRunner(locks, drills_dir, kill_grace_seconds=0.2)

    pid_file = tmp_path / "child.pid"
    drill = _make_script_drill(
        tmp_path,
        "hung-drill",
        f"""
from __future__ import annotations
import subprocess
from pathlib import Path

async def invoke(ctx, params):
    proc = subprocess.Popen(["sleep", "30"])
    Path({str(pid_file)!r}).write_text(str(proc.pid), encoding="utf-8")
    proc.wait()
    return {{"status": "ok", "notify": False}}
""",
    )

    outcome = await runner.run_drill(
        drill,
        job_id="j1",
        run_id="r1",
        params={},
        timeout_seconds=1,
        callback_url="http://127.0.0.1:0",
        run_token="tok",
        dry_run=True,
    )
    assert outcome.exit_status == "timed_out"
    assert locks.inspect("j1").state == "none"

    child_pid = int(pid_file.read_text(encoding="utf-8"))
    # Give OS a brief moment to reap/finalize process entry if needed.
    for _ in range(20):
        if not psutil.pid_exists(child_pid):
            break
        await asyncio.sleep(0.05)
    assert not psutil.pid_exists(child_pid)


async def test_runner_executes_valid_drill_and_parses_invoke_result(tmp_path: Path) -> None:
    drills_dir = tmp_path / "drills"
    locks = ProcessLockManager(tmp_path / "locks")
    runner = SubprocessRunner(locks, drills_dir, kill_grace_seconds=0.2)

    drill = _make_script_drill(
        tmp_path,
        "good-drill",
        """
from __future__ import annotations
import os
import sys

async def invoke(ctx, params):
    print(f"hello stdout job={ctx.job_id} name={params.get('who')}")
    print("hello stderr", file=sys.stderr)
    assert os.environ["HERALD_RUN_TOKEN"] == "tok-123"
    assert os.environ["HERALD_CALLBACK_URL"] == "http://127.0.0.1:8905"
    return {"status": "ok", "notify": True, "message": "done"}
""",
    )

    outcome = await runner.run_drill(
        drill,
        job_id="j-good",
        run_id="r-good",
        params={"who": "world"},
        timeout_seconds=10,
        callback_url="http://127.0.0.1:8905",
        run_token="tok-123",
        dry_run=False,
    )
    assert outcome.exit_status == "succeeded"
    assert outcome.result == InvokeResult(status="ok", notify=True, message="done")
    assert "hello stdout job=j-good name=world" in outcome.stdout
    assert "hello stderr" in outcome.stderr
    assert locks.inspect("j-good").state == "none"

    log_file = drills_dir / "good-drill" / "logs" / "drill.log"
    assert log_file.is_file()
    log_text = log_file.read_text(encoding="utf-8")
    assert "hello stdout job=j-good name=world" in log_text
    assert "hello stderr" in log_text


async def test_runner_supplies_configured_spark_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SPARK_LOCAL_TOKEN", raising=False)
    runner = SubprocessRunner(
        ProcessLockManager(tmp_path / "locks"), tmp_path / "drills",
        spark_local_token="private-test-token", owner_timezone="America/New_York",
    )
    drill = _make_script_drill(tmp_path, "env-check", """
import os
async def invoke(ctx, params):
    assert os.environ["SPARK_LOCAL_TOKEN"] == "private-test-token"
    assert os.environ["HERALD_OWNER_TIMEZONE"] == "America/New_York"
    return {"status": "ok", "notify": False}
""")
    outcome = await runner.run_drill(
        drill, job_id="env-job", run_id="env-run", params={}, timeout_seconds=10,
        callback_url="http://127.0.0.1:8905", run_token="test", dry_run=True,
    )
    assert outcome.exit_status == "succeeded"
    assert "private-test-token" not in outcome.stdout + outcome.stderr

async def test_runner_sdk_callbacks_and_zero_external_deps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Verify sdk.py and runner_shim.py do not import Herald server packages (pydantic/httpx/psutil/etc.).
    src_dir = Path(__file__).resolve().parents[2] / "src" / "battuta_herald"
    check_proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            (
                f"import sys; sys.path.insert(0, {str(src_dir)!r}); "
                "import sdk, runner_shim; "
                "assert not ({'pydantic', 'httpx', 'psutil', 'aiosqlite', 'starlette'} & set(sys.modules))"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert check_proc.returncode == 0, check_proc.stderr

    recorded_requests: list[tuple[str, str, str, Any]] = []
    state_store: dict[str, Any] = {}

    class _FakeResponse:
        def __init__(self, status: int, payload: Any) -> None:
            self.status = status
            self._body = json.dumps(payload).encode("utf-8")

        def read(self) -> bytes:
            return self._body

        def __enter__(self) -> _FakeResponse:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def fake_opener_open(
        self: urllib.request.OpenerDirector,
        req: urllib.request.Request | str,
        data: bytes | None = None,
        timeout: float | None = 30.0,
    ) -> _FakeResponse:
        del data, timeout
        assert isinstance(req, urllib.request.Request)
        proxy_handlers = [h for h in self.handlers if isinstance(h, urllib.request.ProxyHandler)]
        assert proxy_handlers == []

        method = req.get_method()
        url = req.full_url
        auth = req.get_header("Authorization") or ""
        body = json.loads(req.data.decode("utf-8")) if req.data is not None else None
        recorded_requests.append((method, url, auth, body))

        if url == "http://127.0.0.1:8905/internal/runs/r-sdk/state/missing" and method == "GET":
            return _FakeResponse(200, {"found": False, "value": None})
        if url.startswith("http://127.0.0.1:8905/internal/runs/r-sdk/state/"):
            key = url.rsplit("/", 1)[-1]
            if method == "PUT":
                state_store[key] = body["value"]
                return _FakeResponse(200, {"ok": True})
            if method == "GET":
                if key not in state_store:
                    raise urllib.error.HTTPError(
                        url,
                        404,
                        "Not Found",
                        hdrs=None,  # type: ignore[arg-type]
                        fp=io.BytesIO(b'{"detail":"not found"}'),
                    )
                return _FakeResponse(200, {"found": True, "value": state_store[key]})
            if method == "DELETE":
                removed = key in state_store
                state_store.pop(key, None)
                return _FakeResponse(200, {"deleted": removed})
        if url == "http://127.0.0.1:8905/internal/runs/r-sdk/decide" and method == "POST":
            return _FakeResponse(
                200,
                {
                    "notify": True,
                    "notify_probability": 0.92,
                },
            )
        if url == "http://127.0.0.1:8905/internal/runs/r-sdk/schedule" and method == "POST":
            return _FakeResponse(200, {"id": "job-child-1", "action": "created", "name": body["name"]})
        if url == "http://127.0.0.1:8905/internal/runs/r-sdk/cancel" and method == "POST":
            return _FakeResponse(200, {"id": body["job_id"], "status": "cancelled"})
        raise urllib.error.HTTPError(
            url,
            401,
            "Unauthorized",
            hdrs=None,  # type: ignore[arg-type]
            fp=io.BytesIO(b'{"error_code":"unauthorized","error_message":"bad token"}'),
        )

    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9")
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", fake_opener_open)

    ctx = HeraldContext(
        job_id="j-sdk",
        run_id="r-sdk",
        drill_id="sdk-drill",
        drill_dir=tmp_path,
        dry_run=True,
        callback_url="http://127.0.0.1:8905",
        run_token="secret-tok",
    )
    assert await ctx.state.get("missing", "fallback") == "fallback"
    await ctx.state.set("nullable", None)
    assert await ctx.state.get("nullable", "fallback") is None
    await ctx.state.set("cursor", "abc-123")
    assert await ctx.state.get("cursor") == "abc-123"
    assert await ctx.state.delete("cursor") is True
    assert await ctx.state.delete("cursor") is False

    dec = await ctx.decide("Should notify?", true_when="a deadline", false_when="noise", data={"count": 3})
    assert dec.notify is True and dec.notify_probability == 0.92

    scheduled = await ctx.schedule({"name": "nudge-1", "drill_id": "timed-nudge"})
    assert scheduled["id"] == "job-child-1"
    cancelled = await ctx.cancel_job("job-child-1")
    assert cancelled["status"] == "cancelled"
    assert all(auth == "Bearer secret-tok" for _, _, auth, _ in recorded_requests)

    # HTTP error payload is parsed into HeraldCallbackError cleanly.
    bad_ctx = HeraldContext(
        job_id="j-sdk",
        run_id="r-other",
        drill_id="sdk-drill",
        drill_dir=tmp_path,
        dry_run=False,
        callback_url="http://127.0.0.1:8905",
        run_token="bad-tok",
    )
    with pytest.raises(HeraldCallbackError) as exc:
        await bad_ctx.decide("fail?", true_when="t", false_when="f", data={})
    assert exc.value.status_code == 401
    assert exc.value.code == "unauthorized"

    # Also verify ctx.run_cmd inside a real SubprocessRunner subprocess.
    drills_dir = tmp_path / "drills"
    locks = ProcessLockManager(tmp_path / "locks")
    runner = SubprocessRunner(locks, drills_dir)
    drill = _make_script_drill(
        tmp_path,
        "sdk-drill",
        """
from __future__ import annotations
import sys

async def invoke(ctx, params):
    cmd_res = await ctx.run_cmd([sys.executable, "-c", "print('cmd-ok')"])
    assert cmd_res.returncode == 0
    assert cmd_res.stdout.strip() == "cmd-ok"
    return {
        "status": "ok",
        "notify": True,
        "data": {"dry_run": ctx.dry_run, "drill_id": ctx.drill_id},
    }
""",
    )
    outcome = await runner.run_drill(
        drill,
        job_id="j-sdk",
        run_id="r-sdk",
        params={},
        timeout_seconds=10,
        callback_url="http://127.0.0.1:8905",
        run_token="secret-tok",
        dry_run=True,
    )
    assert outcome.exit_status == "succeeded", outcome.stderr or outcome.error_message
    assert outcome.result is not None
    assert outcome.result.data == {"dry_run": True, "drill_id": "sdk-drill"}


async def test_runner_skips_locked_job_and_supports_kill_run_and_shutdown(tmp_path: Path) -> None:
    drills_dir = tmp_path / "drills"
    locks = ProcessLockManager(tmp_path / "locks")
    runner = SubprocessRunner(locks, drills_dir, kill_grace_seconds=0.2)

    pid_file = tmp_path / "running.pid"
    drill = _make_script_drill(
        tmp_path,
        "slow-drill",
        f"""
from __future__ import annotations
import asyncio
import os
from pathlib import Path

async def invoke(ctx, params):
    Path({str(pid_file)!r}).write_text(str(os.getpid()), encoding="utf-8")
    await asyncio.sleep(30)
    return {{"status": "ok", "notify": False}}
""",
    )

    task = asyncio.create_task(
        runner.run_drill(
            drill,
            job_id="j-slow",
            run_id="r-slow-1",
            params={},
            timeout_seconds=30,
            callback_url="http://127.0.0.1:0",
            run_token="tok",
            dry_run=False,
        )
    )
    for _ in range(40):
        if pid_file.exists() and locks.inspect("j-slow").state == "alive":
            break
        await asyncio.sleep(0.05)
    assert locks.inspect("j-slow").state == "alive"

    skipped = await runner.run_drill(
        drill,
        job_id="j-slow",
        run_id="r-slow-2",
        params={},
        timeout_seconds=10,
        callback_url="http://127.0.0.1:0",
        run_token="tok",
        dry_run=False,
    )
    assert skipped.exit_status == "skipped_locked"

    assert await runner.kill_run("r-slow-1") is True
    assert await runner.kill_run("missing-run") is False
    outcome = await task
    assert outcome.exit_status == "killed"
    assert locks.inspect("j-slow").state == "none"

    # Verify shutdown_all kills active runs and releases their locks.
    pid_file.unlink()
    task2 = asyncio.create_task(
        runner.run_drill(
            drill,
            job_id="j-slow",
            run_id="r-slow-3",
            params={},
            timeout_seconds=30,
            callback_url="http://127.0.0.1:0",
            run_token="tok",
            dry_run=False,
        )
    )
    for _ in range(40):
        if pid_file.exists() and locks.inspect("j-slow").state == "alive":
            break
        await asyncio.sleep(0.05)
    await runner.shutdown_all()
    outcome2 = await task2
    assert outcome2.exit_status == "killed"
    assert locks.inspect("j-slow").state == "none"


async def test_runner_recover_on_startup_handles_pid_reuse_expired_and_adopted(tmp_path: Path) -> None:
    store = HeraldStore(tmp_path / "herald.db")
    await store.init()
    locks = ProcessLockManager(tmp_path / "locks")
    runner = SubprocessRunner(locks, tmp_path / "drills", kill_grace_seconds=0.2)

    now = datetime.now(timezone.utc)
    # Create dummy jobs so runs have realistic job IDs.
    j_reused, _ = await store.create_job(
        JobCreate(
            name="reused-job",
            target_role="cos",
            drill_id="p1",
            schedule=CronSchedule(type="cron", expr="0 * * * *"),
        ),
        now_utc=now,
        explicit_id="j-reused",
    )
    j_expired, _ = await store.create_job(
        JobCreate(
            name="expired-job",
            target_role="cos",
            drill_id="p1",
            schedule=CronSchedule(type="cron", expr="0 * * * *"),
        ),
        now_utc=now,
        explicit_id="j-expired",
    )
    j_adopted, _ = await store.create_job(
        JobCreate(
            name="adopted-job",
            target_role="cos",
            drill_id="p1",
            schedule=CronSchedule(type="cron", expr="0 * * * *"),
        ),
        now_utc=now,
        explicit_id="j-adopted",
    )
    j_nolock, _ = await store.create_job(
        JobCreate(
            name="nolock-job",
            target_role="cos",
            drill_id="p1",
            schedule=CronSchedule(type="cron", expr="0 * * * *"),
        ),
        now_utc=now,
        explicit_id="j-nolock",
    )

    unrelated_proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
    expired_proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
    adopted_proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)

    try:
        # 1. PID-reused stale lock: must NOT kill unrelated_proc!
        await store.create_run(j_reused.id, "p1", "cos", explicit_id="r-reused", pid=unrelated_proc.pid)
        locks.write_lock(
            j_reused.id,
            run_id="r-reused",
            pid=unrelated_proc.pid,
            pgid=os.getpgid(unrelated_proc.pid),
            process_start_time=1.0,  # bogus create_time -> PID reuse!
            started_at=now - timedelta(minutes=1),
            timeout_at=now + timedelta(minutes=5),
        )

        # 2. Live lock past timeout_at: must kill expired_proc and mark timed_out.
        await store.create_run(j_expired.id, "p1", "cos", explicit_id="r-expired", pid=expired_proc.pid)
        locks.write_lock(
            j_expired.id,
            run_id="r-expired",
            pid=expired_proc.pid,
            pgid=os.getpgid(expired_proc.pid),
            process_start_time=psutil.Process(expired_proc.pid).create_time(),
            started_at=now - timedelta(minutes=5),
            timeout_at=now - timedelta(seconds=1),
        )

        # 3. Live lock within timeout_at: must adopt into monitoring and allow kill_run.
        await store.create_run(j_adopted.id, "p1", "cos", explicit_id="r-adopted", pid=adopted_proc.pid)
        locks.write_lock(
            j_adopted.id,
            run_id="r-adopted",
            pid=adopted_proc.pid,
            pgid=os.getpgid(adopted_proc.pid),
            process_start_time=psutil.Process(adopted_proc.pid).create_time(),
            started_at=now,
            timeout_at=now + timedelta(minutes=5),
        )

        # 4. DB running row with no lockfile: must mark interrupted.
        await store.create_run(j_nolock.id, "p1", "cos", explicit_id="r-nolock")

        recovered = await runner.recover_on_startup(store)
        assert set(recovered) == {"r-reused", "r-expired", "r-adopted", "r-nolock"}

        # Unrelated process must still be alive!
        assert unrelated_proc.poll() is None
        assert locks.inspect(j_reused.id).state == "none"
        assert (await store.get_run("r-reused")).status == "interrupted"  # type: ignore[union-attr]

        # Expired process must have been killed and timed_out.
        assert expired_proc.wait(timeout=3) is not None
        assert locks.inspect(j_expired.id).state == "none"
        assert (await store.get_run("r-expired")).status == "timed_out"  # type: ignore[union-attr]

        # Adopted process stays alive and killable via kill_run.
        assert adopted_proc.poll() is None
        assert locks.inspect(j_adopted.id).state == "alive"
        assert await runner.kill_run("r-adopted") is True
        assert adopted_proc.wait(timeout=3) is not None
        assert locks.inspect(j_adopted.id).state == "none"
        assert (await store.get_run("r-adopted")).status == "killed"  # type: ignore[union-attr]

        assert (await store.get_run("r-nolock")).status == "interrupted"  # type: ignore[union-attr]
    finally:
        await runner.shutdown_all()
        for p in (unrelated_proc, expired_proc, adopted_proc):
            if p.poll() is None:
                p.kill()
                p.wait(timeout=3)
        await store.close()


async def test_runner_prefers_drill_venv_python_and_surfaces_drill_exception(tmp_path: Path) -> None:
    drills_dir = tmp_path / "drills"
    locks = ProcessLockManager(tmp_path / "locks")
    runner = SubprocessRunner(locks, drills_dir)

    drill = _make_script_drill(
        tmp_path,
        "err-drill",
        """
from __future__ import annotations

async def invoke(ctx, params):
    raise RuntimeError("boom in drill")
""",
    )
    # Symlink a fake .venv/bin/python pointing to sys.executable to verify .venv preference.
    venv_bin = drill.drill_dir / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    venv_python = venv_bin / "python"
    venv_python.symlink_to(sys.executable)

    assert runner.resolve_python(drill) == venv_python

    outcome = await runner.run_drill(
        drill,
        job_id="j-err",
        run_id="r-err",
        params={},
        timeout_seconds=10,
        callback_url="http://127.0.0.1:0",
        run_token="tok",
        dry_run=False,
    )
    assert outcome.exit_status == "failed"
    assert outcome.error_code == "drill_exception"
    assert "boom in drill" in (outcome.error_message or "")
    assert "RuntimeError: boom in drill" in outcome.stderr


async def test_runner_cancellation_kills_process_group_and_releases_lock(tmp_path: Path) -> None:
    drills_dir = tmp_path / "drills"
    locks = ProcessLockManager(tmp_path / "locks")
    runner = SubprocessRunner(locks, drills_dir, kill_grace_seconds=0.2)

    pid_file = tmp_path / "cancelled_child.pid"
    drill = _make_script_drill(
        tmp_path,
        "cancel-drill",
        f"""
from __future__ import annotations
import subprocess
from pathlib import Path

async def invoke(ctx, params):
    proc = subprocess.Popen(["sleep", "30"])
    Path({str(pid_file)!r}).write_text(str(proc.pid), encoding="utf-8")
    proc.wait()
    return {{"status": "ok", "notify": False}}
""",
    )

    task = asyncio.create_task(
        runner.run_drill(
            drill,
            job_id="j-cancel",
            run_id="r-cancel",
            params={},
            timeout_seconds=30,
            callback_url="http://127.0.0.1:0",
            run_token="tok",
            dry_run=False,
        )
    )
    for _ in range(40):
        if pid_file.exists() and locks.inspect("j-cancel").state == "alive":
            break
        await asyncio.sleep(0.05)
    assert locks.inspect("j-cancel").state == "alive"
    child_pid = int(pid_file.read_text(encoding="utf-8"))

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert locks.inspect("j-cancel").state == "none"
    for _ in range(20):
        if not psutil.pid_exists(child_pid):
            break
        await asyncio.sleep(0.05)
    assert not psutil.pid_exists(child_pid)


async def test_runner_handles_large_single_line_output_over_64kib(tmp_path: Path) -> None:
    drills_dir = tmp_path / "drills"
    locks = ProcessLockManager(tmp_path / "locks")
    runner = SubprocessRunner(locks, drills_dir)

    drill = _make_script_drill(
        tmp_path,
        "bigline-drill",
        """
from __future__ import annotations

async def invoke(ctx, params):
    print("X" * 75000, end="", flush=True)
    return {"status": "ok", "notify": False}
""",
    )
    outcome = await runner.run_drill(
        drill,
        job_id="j-big",
        run_id="r-big",
        params={},
        timeout_seconds=10,
        callback_url="http://127.0.0.1:0",
        run_token="tok",
        dry_run=True,
    )
    assert outcome.exit_status == "succeeded", outcome.stderr or outcome.error_message
    assert len(outcome.stdout) == 75000


async def test_runner_surfaces_non_json_serializable_return_as_structured_error(tmp_path: Path) -> None:
    drills_dir = tmp_path / "drills"
    locks = ProcessLockManager(tmp_path / "locks")
    runner = SubprocessRunner(locks, drills_dir)

    drill = _make_script_drill(
        tmp_path,
        "nonjson-drill",
        """
from __future__ import annotations

async def invoke(ctx, params):
    return {"status": "ok", "notify": True, "data": {"bad": object()}}
""",
    )
    outcome = await runner.run_drill(
        drill,
        job_id="j-nonjson",
        run_id="r-nonjson",
        params={},
        timeout_seconds=10,
        callback_url="http://127.0.0.1:0",
        run_token="tok",
        dry_run=True,
    )
    assert outcome.exit_status == "failed"
    assert outcome.error_code == "drill_exception"
    assert "TypeError" in (outcome.error_message or "")
