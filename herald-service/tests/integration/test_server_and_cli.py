from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from click.testing import CliRunner
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from battuta_herald.cli import main as cli_main
from battuta_herald.cli import reconcile_system_jobs
from battuta_herald.config import HeraldError, Settings
from battuta_herald.engine import HeraldEngine
from battuta_herald.locks import ProcessLockManager
from battuta_herald.drills import DrillRegistry
from battuta_herald.runner import SubprocessOutcome, SubprocessRunner
from battuta_herald.schemas import CronSchedule, DecisionResult, InvokeResult, JobCreate
from battuta_herald.server import create_app
from battuta_herald.store import HeraldStore

pytestmark = pytest.mark.integration

EXPECTED_MCP_TOOLS = {
    "herald_create_job",
    "herald_list_jobs",
    "herald_get_job",
    "herald_update_job",
    "herald_cancel_job",
    "herald_run_job_now",
    "herald_list_runs",
    "herald_get_run",
    "herald_kill_run",
    "herald_drill_init",
    "herald_drill_update",
    "herald_drill_prepare",
    "herald_drill_sync",
    "herald_drill_test",
    "herald_hello",
    "herald_get_drill",
    "herald_drill_list",
    "herald_drill_remove",
}


@pytest.fixture(autouse=True)
def cleanup_herald_loggers():
    yield
    for name, logger in list(logging.Logger.manager.loggerDict.items()):
        if isinstance(logger, logging.Logger) and name.startswith("battuta_herald."):
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                handler.close()


class FakeMail:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send(
        self,
        recipient_role: str,
        *,
        project: str,
        objective: str,
        body: str | None = None,
        delivery: str = "queue",
    ) -> dict[str, Any]:
        payload = {
            "recipient_role": recipient_role,
            "project": project,
            "objective": objective,
            "body": body,
            "delivery": delivery,
        }
        self.sent.append(payload)
        return {"ok": True}


class FakeDecision:
    def __init__(self, result: DecisionResult | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.result = result or DecisionResult(notify=True, notify_probability=0.9)

    async def decide(
        self,
        question: str,
        *,
        true_when: str,
        false_when: str,
        data: Any = None,
    ) -> DecisionResult:
        self.calls.append({"question": question, "true_when": true_when, "false_when": false_when, "data": data})
        return self.result


def _write_fake_uv(tmp_path: Path) -> str:
    uv_bin = tmp_path / "fake-uv"
    uv_bin.write_text(
        "#!/bin/sh\n"
        "exit 0\n",
        encoding="utf-8",
    )
    uv_bin.chmod(0o755)
    return str(uv_bin)


def _build_engine(tmp_path: Path) -> tuple[HeraldEngine, FakeMail, FakeDecision]:
    drills_dir = tmp_path / "drills"
    db_path = tmp_path / "herald.db"
    locks_dir = tmp_path / "locks"
    uv_bin = _write_fake_uv(tmp_path)
    settings = Settings(
        drills_dir=drills_dir,
        db_path=db_path,
        locks_dir=locks_dir,
        uv_bin=uv_bin,
    )
    store = HeraldStore(db_path)
    drills = DrillRegistry(drills_dir, uv_bin=uv_bin)
    runner = SubprocessRunner(ProcessLockManager(locks_dir), drills_dir, kill_grace_seconds=0.2)
    decision = FakeDecision()
    mail = FakeMail()
    engine = HeraldEngine(
        settings,
        store,
        drills,
        runner,
        decision,  # type: ignore[arg-type]
        mail,  # type: ignore[arg-type]
        tick_seconds=60.0,
    )
    return engine, mail, decision


def _body_of(result: Any) -> dict[str, Any]:
    assert not result.isError, result.content[0].text
    return json.loads(result.content[0].text)


def _error_of(result: Any) -> dict[str, Any]:
    assert result.isError
    return json.loads(result.content[0].text)


@pytest.fixture
async def herald_env(tmp_path: Path):
    engine, mail, decision = _build_engine(tmp_path)
    app = create_app(engine)
    started = asyncio.Event()
    stop = asyncio.Event()
    lifespan_exc: list[BaseException] = []

    async def _run_lifespan() -> None:
        try:
            async with app.router.lifespan_context(app):
                started.set()
                await stop.wait()
        except BaseException as exc:
            lifespan_exc.append(exc)
            started.set()

    lifespan_task = asyncio.create_task(_run_lifespan())
    await started.wait()
    if lifespan_exc:
        await lifespan_task
        raise lifespan_exc[0]

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://127.0.0.1:8905",
        ) as client:
            yield {
                "engine": engine,
                "mail": mail,
                "decision": decision,
                "app": app,
                "client": client,
                "tmp_path": tmp_path,
            }
    finally:
        stop.set()
        await lifespan_task
        await engine.store.close()


async def test_health_and_dns_rebinding_protection(herald_env: dict[str, Any]) -> None:
    client: httpx.AsyncClient = herald_env["client"]

    assert (await client.get("/health", headers={"host": "127.0.0.1:8905"})).status_code == 200
    assert (await client.get("/health", headers={"host": "localhost:8905"})).status_code == 200
    assert (await client.get("/health", headers={"host": "[::1]:8905"})).status_code == 200
    assert (await client.get("/health", headers={"host": "[::1]"})).status_code == 200
    assert (await client.get("/health", headers={"host": "[::1]evil.example"})).status_code == 403
    assert (await client.get("/health", headers={"host": "[::1]:notaport"})).status_code == 403
    assert (await client.get("/health", headers={"host": "evil.example"})).status_code == 403
    assert (await client.post("/internal/drills/sync", headers={"host": "evil.example"})).status_code == 403
    assert (
        await client.post(
            "/mcp",
            headers={"host": "evil.example:8905", "content-type": "application/json"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        )
    ).status_code == 421


async def test_mcp_tool_roundtrip_drills_jobs_and_runs(herald_env: dict[str, Any]) -> None:
    client: httpx.AsyncClient = herald_env["client"]
    mail: FakeMail = herald_env["mail"]

    async with streamable_http_client(
        "http://127.0.0.1:8905/mcp",
        http_client=client,
    ) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            listed = await session.list_tools()
            assert {tool.name for tool in listed.tools} == EXPECTED_MCP_TOOLS

            init_res = _body_of(
                await session.call_tool(
                    "herald_drill_init",
                    {
                        "drill_id": "nudge-demo",
                        "kind": "prompt",
                        "description": "Reusable nudge",
                        "params_schema": {
                            "type": "object",
                            "properties": {"event": {"type": "string"}},
                            "required": ["event"],
                        },
                    },
                )
            )
            assert init_res["drill"]["status"] == "unprepared"
            assert init_res["drill"]["prompt_file"].endswith("nudge-demo/prompt.md")
            assert init_res["drill"]["params_schema"]["required"] == ["event"]

            _body_of(
                await session.call_tool(
                    "herald_drill_update",
                    {
                        "drill_id": "nudge-demo",
                        "prompt": "Reminder for {{event}}!",
                    },
                )
            )
            prep_res = _body_of(
                await session.call_tool("herald_drill_prepare", {"drill_id": "nudge-demo"})
            )
            assert prep_res["drill"]["status"] == "ready"

            listed_drills = _body_of(await session.call_tool("herald_drill_list", {}))
            assert [p["drill_id"] for p in listed_drills["drills"]] == ["nudge-demo"]
            assert listed_drills["drills"][0]["params_schema"]["required"] == ["event"]

            drill_detail = _body_of(
                await session.call_tool("herald_get_drill", {"drill_id": "nudge-demo"})
            )
            assert drill_detail["drill"]["drill_id"] == "nudge-demo"
            assert drill_detail["drill"]["params_schema"]["required"] == ["event"]
            assert drill_detail["drill"]["prompt_file"].endswith("nudge-demo/prompt.md")

            missing_drill = _error_of(
                await session.call_tool("herald_get_drill", {"drill_id": "does-not-exist"})
            )
            assert missing_drill["code"] == "drill_not_found"

            test_res = _body_of(
                await session.call_tool(
                    "herald_drill_test",
                    {"drill_id": "nudge-demo", "params": {"event": "keynote"}, "dry_run": True},
                )
            )
            assert test_res["status"] == "succeeded"
            assert test_res["notify"] is True
            assert "Reminder for keynote!" in test_res["would_send"]["body"]
            assert mail.sent == []

            created = _body_of(
                await session.call_tool(
                    "herald_create_job",
                    {
                        "name": "keynote-nudge",
                        "target_role": "cos",
                        "drill_id": "nudge-demo",
                        "params": {"event": "keynote"},
                        "schedule": {"type": "interval", "seconds": 300},
                    },
                )
            )
            assert created["action"] == "created"
            job_id = created["job"]["id"]

            fetched = _body_of(await session.call_tool("herald_get_job", {"job_id": job_id}))
            assert fetched["job"]["name"] == "keynote-nudge"

            updated = _body_of(
                await session.call_tool(
                    "herald_update_job",
                    {"job_id": job_id, "params": {"event": "board-meeting"}},
                )
            )
            assert updated["job"]["params"] == {"event": "board-meeting"}

            listed_jobs = _body_of(
                await session.call_tool("herald_list_jobs", {"target_role": "cos"})
            )
            assert len(listed_jobs["jobs"]) == 1

            hello = _body_of(await session.call_tool("herald_hello", {}))
            assert hello["service"] == "battuta-herald"
            assert len(hello["jobs"]) == 1
            assert hello["jobs"][0]["name"] == "keynote-nudge"
            assert hello["jobs"][0]["schedule"] == "interval 300s"
            assert "params" not in hello["jobs"][0]
            assert len(hello["drills"]) == 1
            assert set(hello["drills"][0].keys()) == {"drill_id", "kind", "status", "description"}
            assert "params_schema" not in hello["drills"][0]
            assert hello["running_runs"] == []

            # Active job blocks drill removal unless force=True.
            blocked_remove = _error_of(
                await session.call_tool("herald_drill_remove", {"drill_id": "nudge-demo"})
            )
            assert blocked_remove["code"] == "drill_in_use"

            ran = _body_of(
                await session.call_tool("herald_run_job_now", {"job_id": job_id})
            )
            run_id = ran["run"]["id"]
            assert ran["run"]["status"] == "succeeded"
            assert len(mail.sent) == 1
            assert "Reminder for board-meeting!" in mail.sent[0]["body"]

            runs = _body_of(await session.call_tool("herald_list_runs", {"job_id": job_id}))
            assert any(r["id"] == run_id for r in runs["runs"])

            got_run = _body_of(await session.call_tool("herald_get_run", {"run_id": run_id}))
            assert got_run["run"]["id"] == run_id

            cancelled = _body_of(await session.call_tool("herald_cancel_job", {"job_id": job_id}))
            assert cancelled["job"]["status"] == "cancelled"

            removed = _body_of(
                await session.call_tool("herald_drill_remove", {"drill_id": "nudge-demo"})
            )
            assert removed["removed"] is True


async def test_mcp_kill_run_terminates_active_script_run(herald_env: dict[str, Any]) -> None:
    client: httpx.AsyncClient = herald_env["client"]
    engine: HeraldEngine = herald_env["engine"]
    tmp_path: Path = herald_env["tmp_path"]
    pid_file = tmp_path / "slow.pid"

    async with streamable_http_client(
        "http://127.0.0.1:8905/mcp",
        http_client=client,
    ) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            _body_of(
                await session.call_tool(
                    "herald_drill_init",
                    {"drill_id": "slow-watch", "kind": "script", "description": "Slow script"},
                )
            )
            _body_of(
                await session.call_tool(
                    "herald_drill_update",
                    {
                        "drill_id": "slow-watch",
                        "code": (
                            "import asyncio, os\n"
                            "from pathlib import Path\n\n"
                            "async def invoke(ctx, params):\n"
                            f"    Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
                            "    await asyncio.sleep(30)\n"
                            "    return {'status': 'ok', 'notify': False}\n"
                        ),
                    },
                )
            )
            _body_of(await session.call_tool("herald_drill_prepare", {"drill_id": "slow-watch"}))
            created = _body_of(
                await session.call_tool(
                    "herald_create_job",
                    {
                        "name": "slow-job",
                        "target_role": "manager",
                        "drill_id": "slow-watch",
                        "schedule": {"type": "once", "delay_seconds": 3600},
                    },
                )
            )
            job = await engine.store.get_job(created["job"]["id"])
            assert job is not None

            run_task = asyncio.create_task(engine.execute_job(job))
            for _ in range(100):
                if pid_file.exists():
                    break
                await asyncio.sleep(0.05)
            assert pid_file.exists()

            running = _body_of(
                await session.call_tool("herald_list_runs", {"job_id": job.id, "status": "running"})
            )
            assert len(running["runs"]) == 1
            run_id = running["runs"][0]["id"]

            kill_res = _body_of(await session.call_tool("herald_kill_run", {"run_id": run_id}))
            assert kill_res["killed"] is True

            finished = await asyncio.wait_for(run_task, timeout=5.0)
            assert finished.status == "killed"


async def test_internal_callback_rejects_bad_token_and_handles_callbacks(
    herald_env: dict[str, Any],
) -> None:
    client: httpx.AsyncClient = herald_env["client"]
    engine: HeraldEngine = herald_env["engine"]
    decision: FakeDecision = herald_env["decision"]

    res = await client.post(
        "/internal/runs/r1/decide",
        headers={"Authorization": "Bearer wrong"},
        json={"prompt": "hi", "data": {}},
    )
    assert res.status_code == 401

    assert (await client.get("/internal/runs/r1/state/k")).status_code == 401

    # Prepare a ready drill so /schedule can target it.
    await engine.drills.init_drill("timed-nudge", "prompt", "Nudge")
    await engine.drills.update_drill("timed-nudge", prompt="Nudge: {{msg}}")
    await engine.drills.prepare_drill("timed-nudge")

    token = engine.register_run_token("run-cb-1", "job-parent-1", "manager", False)
    auth_headers = {"Authorization": f"Bearer {token}"}

    # State CRUD including explicit null value vs missing 404.
    assert (await client.get("/internal/runs/run-cb-1/state/missing", headers=auth_headers)).status_code == 404
    put_null = await client.put(
        "/internal/runs/run-cb-1/state/nullable",
        headers=auth_headers,
        json={"value": None},
    )
    assert put_null.status_code == 200
    get_null = await client.get("/internal/runs/run-cb-1/state/nullable", headers=auth_headers)
    assert get_null.status_code == 200
    assert get_null.json() == {"found": True, "value": None}

    await client.put(
        "/internal/runs/run-cb-1/state/cursor",
        headers=auth_headers,
        json={"value": {"last_id": "m-42"}},
    )
    got = await client.get("/internal/runs/run-cb-1/state/cursor", headers=auth_headers)
    assert got.status_code == 200 and got.json()["value"] == {"last_id": "m-42"}
    deleted = await client.delete("/internal/runs/run-cb-1/state/cursor", headers=auth_headers)
    assert deleted.status_code == 200 and deleted.json()["deleted"] is True

    # Decision callback.
    dec_res = await client.post(
        "/internal/runs/run-cb-1/decide",
        headers=auth_headers,
        json={
            "question": "Needs the owner now?",
            "true_when": "a CEO request",
            "false_when": "newsletters",
            "data": {"from": "ceo"},
        },
    )
    assert dec_res.status_code == 200
    assert dec_res.json()["notify"] is True
    assert dec_res.json()["notify_probability"] == 0.9
    assert len(decision.calls) == 1

    missing = await client.post(
        "/internal/runs/run-cb-1/decide",
        headers=auth_headers,
        json={"question": "  ", "true_when": "t", "false_when": "f"},
    )
    assert missing.status_code == 400

    # Generation callback: unavailable without a configured client, routed to it once one is set.
    assess_body = {"prompt": "Pick a number", "schema": {"type": "object"}, "data": {"x": 1}}
    unavailable = await client.post("/internal/runs/run-cb-1/assess", headers=auth_headers, json=assess_body)
    assert unavailable.status_code >= 400

    class _FakeAssessment:
        async def assess(self, prompt: str, *, schema: dict[str, Any] | None, data: Any = None) -> str:
            return json.dumps({"echo": prompt, "data": data, "schema": schema})

    engine.assessment = _FakeAssessment()  # type: ignore[assignment]
    assessed = await client.post("/internal/runs/run-cb-1/assess", headers=auth_headers, json=assess_body)
    assert assessed.status_code == 200
    assert json.loads(assessed.json()["text"]) == {"echo": "Pick a number", "data": {"x": 1}, "schema": {"type": "object"}}

    # Schedule callback defaults target_role to parent run's target_role ("manager").
    sched_res = await client.post(
        "/internal/runs/run-cb-1/schedule",
        headers=auth_headers,
        json={
            "name": "child-nudge-1",
            "drill_id": "timed-nudge",
            "params": {"msg": "prep"},
            "schedule": {"type": "once", "delay_seconds": 600},
            "idempotency_key": "evt-1",
        },
    )
    assert sched_res.status_code == 200
    child_job = sched_res.json()
    assert child_job["action"] == "created"
    assert child_job["target_role"] == "manager"

    cancel_res = await client.post(
        "/internal/runs/run-cb-1/cancel",
        headers=auth_headers,
        json={"job_id": child_job["id"]},
    )
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == "cancelled"


async def test_internal_drills_sync_hot_registers_on_disk_drill(herald_env: dict[str, Any]) -> None:
    client: httpx.AsyncClient = herald_env["client"]
    engine: HeraldEngine = herald_env["engine"]

    drill_dir = engine.drills.drills_dir / "hot-added"
    drill_dir.mkdir(parents=True)
    (drill_dir / "manifest.toml").write_text('kind = "prompt"\ndescription = "Hot"\n', encoding="utf-8")
    (drill_dir / "prompt.md").write_text("Hello hot drill", encoding="utf-8")

    assert engine.drills.get_drill("hot-added") is None

    res = await client.post("/internal/drills/sync", json={"drill_id": "hot-added"})
    assert res.status_code == 200
    drills = res.json()["drills"]
    assert len(drills) == 1
    assert drills[0]["drill_id"] == "hot-added"
    assert drills[0]["status"] == "ready"
    assert engine.drills.get_drill("hot-added") is not None


async def test_cli_sync_drill_unpacks_and_notifies_daemon_or_succeeds_offline(
    herald_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tmp_path: Path = herald_env["tmp_path"]
    engine: HeraldEngine = herald_env["engine"]
    app = herald_env["app"]

    zip_path = tmp_path / "bundle.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("zip-prompt/manifest.toml", 'kind = "prompt"\ndescription = "From zip"\n')
        zf.writestr("zip-prompt/prompt.md", "Hi {{name}}")

    monkeypatch.setenv("HERALD_DRILLS_DIR", str(engine.drills.drills_dir))
    monkeypatch.setenv("HERALD_DB_PATH", str(engine.settings.db_path))
    monkeypatch.setenv("HERALD_LOCKS_DIR", str(engine.settings.locks_dir))
    monkeypatch.setenv("HERALD_UV_BIN", engine.settings.uv_bin)

    # 1. When daemon is unreachable (offline install), sync-drill still unpacks & succeeds.
    monkeypatch.setenv("HERALD_PORT", "59999")
    runner = CliRunner()
    offline_res = await asyncio.to_thread(
        runner.invoke,
        cli_main,
        ["sync-drill", "--zip", str(zip_path)],
    )
    assert offline_res.exit_code == 0, offline_res.output
    assert (engine.drills.drills_dir / "zip-prompt" / "prompt.md").is_file()

    # 2. When daemon IS reachable, sync-drill hot-registers into the running engine.
    import battuta_herald.cli as cli_mod

    monkeypatch.setenv("HERALD_PORT", "8905")
    app_transport = httpx.ASGITransport(app=app)
    orig_client_cls = httpx.Client

    class _ASGISyncShim:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            del args, kwargs

        def __enter__(self) -> _ASGISyncShim:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def post(self, url: str, json: dict[str, Any] | None = None) -> httpx.Response:
            async def _send() -> httpx.Response:
                async with httpx.AsyncClient(
                    transport=app_transport,
                    base_url="http://127.0.0.1:8905",
                ) as ac:
                    return await ac.post(url, json=json)

            return asyncio.run(_send())

    del orig_client_cls
    # Ensure drill wasn't registered in-memory on the running engine yet.
    assert engine.drills.get_drill("zip-prompt") is None
    monkeypatch.setattr(cli_mod.httpx, "Client", _ASGISyncShim)

    online_res = await asyncio.to_thread(
        runner.invoke,
        cli_main,
        ["sync-drill", "--zip", str(zip_path)],
    )
    assert online_res.exit_code == 0, online_res.output
    reg = engine.drills.get_drill("zip-prompt")
    assert reg is not None and reg.status == "ready"


async def test_reconcile_system_jobs_is_idempotent_and_detects_conflict(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "herald.db"
    monkeypatch.setenv("HERALD_DB_PATH", str(db_path))
    monkeypatch.setenv("HERALD_DRILLS_DIR", str(tmp_path / "drills"))
    monkeypatch.setenv("HERALD_LOCKS_DIR", str(tmp_path / "locks"))
    monkeypatch.setenv("HERALD_OWNER_TIMEZONE", "America/New_York")

    runner = CliRunner()
    res1 = await asyncio.to_thread(runner.invoke, cli_main, ["reconcile-system-jobs"])
    assert res1.exit_code == 0, res1.output

    store = HeraldStore(db_path)
    await store.init()
    try:
        dream = await store.get_job("battuta-memory-dream")
        stance = await store.get_job("battuta-cos-stance-weekly")
        assert dream is not None
        assert dream.name == "battuta-memory-dream"
        assert dream.target_role == "cos"
        assert dream.drill_id == "nightly-memory-dream"
        assert dream.system_owned is True
        assert isinstance(dream.schedule, CronSchedule) and dream.schedule.expr == "30 5 * * *"

        assert stance is not None
        assert stance.name == "battuta-cos-stance-weekly"
        assert stance.target_role == "cos"
        assert stance.drill_id == "weekly-cos-stance"
        assert stance.system_owned is True
        assert isinstance(stance.schedule, CronSchedule) and stance.schedule.expr == "15 6 * * 1"

        for job_id, expr in (
            ("battuta-spark-triage", "*/5 * * * *"),
            ("battuta-spark-explore-morning", "0 10 * * *"),
            ("battuta-spark-explore-evening", "30 18 * * *"),
        ):
            job = await store.get_job(job_id)
            assert job is not None and job.system_owned
            assert isinstance(job.schedule, CronSchedule)
            assert (job.schedule.expr, job.schedule.timezone) == (expr, "America/New_York")

        # Second run is an idempotent no-op (even if operator paused a system job).
        await store.update_job(
            "battuta-memory-dream",
            JobUpdate := __import__("battuta_herald.schemas", fromlist=["JobUpdate"]).JobUpdate(enabled=False),
            now_utc=datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc),
        )
        res2 = await asyncio.to_thread(runner.invoke, cli_main, ["reconcile-system-jobs"])
        assert res2.exit_code == 0, res2.output
        dream_after = await store.get_job("battuta-memory-dream")
        assert dream_after is not None and dream_after.status == "paused"

        monkeypatch.setenv("HERALD_OWNER_TIMEZONE", "America/Chicago")
        with pytest.raises(HeraldError) as exc:
            await reconcile_system_jobs(store)
        assert exc.value.code == "ownership_conflict"
        monkeypatch.setenv("HERALD_OWNER_TIMEZONE", "America/New_York")

        # Tampered system job raises ownership conflict.
        assert store._conn is not None
        await store._conn.execute(
            "UPDATE jobs SET system_owned = 0 WHERE id = ?",
            ("battuta-memory-dream",),
        )
        await store._conn.commit()
        with pytest.raises(HeraldError) as exc:
            await reconcile_system_jobs(store)
        assert exc.value.code == "ownership_conflict"
    finally:
        await store.close()

    # Non-system job claiming the reserved name also fails via CLI.
    db_conflict = tmp_path / "conflict.db"
    conflict_store = HeraldStore(db_conflict)
    await conflict_store.init()
    try:
        await conflict_store.create_job(
            JobCreate(
                name="battuta-cos-stance-weekly",
                target_role="cos",
                drill_id="weekly-cos-stance",
                schedule=CronSchedule(type="cron", expr="0 9 * * *"),
            ),
            now_utc=datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc),
            system_owned=False,
        )
    finally:
        await conflict_store.close()

    monkeypatch.setenv("HERALD_DB_PATH", str(db_conflict))
    res_conflict = await asyncio.to_thread(runner.invoke, cli_main, ["reconcile-system-jobs"])
    assert res_conflict.exit_code != 0
    assert "conflict" in res_conflict.output.lower()


@pytest.mark.parametrize("zone", ["Not/A_Zone"])
async def test_reconciliation_requires_owner_timezone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, zone: str) -> None:
    monkeypatch.setenv("HERALD_OWNER_TIMEZONE", zone)
    store = HeraldStore(tmp_path / "herald.db")
    await store.init()
    try:
        with pytest.raises(HeraldError) as exc:
            await reconcile_system_jobs(store)
        assert exc.value.code == "invalid_config"
        assert await store.get_job("battuta-memory-dream") is None
    finally:
        await store.close()


async def test_sync_drill_preserve_existing_notifies_only_installed_drills(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import zipfile

    import battuta_herald.cli as cli

    drills_dir = tmp_path / "drills"
    (drills_dir / "timed-nudge").mkdir(parents=True)
    (drills_dir / "timed-nudge" / "manifest.toml").write_text("host-customized", encoding="utf-8")
    bundle = tmp_path / "herald-drills.zip"
    with zipfile.ZipFile(bundle, "w") as zf:
        zf.writestr("timed-nudge/manifest.toml", 'kind = "prompt"\ndescription = "Nudge"\n')
        zf.writestr("timed-nudge/prompt.md", "Ping")
        zf.writestr("standup-nudge/manifest.toml", 'kind = "prompt"\ndescription = "Standup"\n')
        zf.writestr("standup-nudge/prompt.md", "Standup")
    monkeypatch.setenv("HERALD_DRILLS_DIR", str(drills_dir))
    monkeypatch.setenv("HERALD_DB_PATH", str(tmp_path / "herald.db"))
    notified: list[str | None] = []
    monkeypatch.setattr(
        cli, "_notify_running_daemon", lambda settings, drill_id: notified.append(drill_id) or False
    )

    result = await asyncio.to_thread(
        CliRunner().invoke, cli_main, ["sync-drill", "--zip", str(bundle), "--preserve-existing"]
    )

    assert result.exit_code == 0, result.output
    assert notified == ["standup-nudge"]
    assert (drills_dir / "timed-nudge" / "manifest.toml").read_text(encoding="utf-8") == "host-customized"
    assert (drills_dir / "standup-nudge" / "prompt.md").exists()


async def test_reconciliation_defaults_owner_timezone_to_london(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HERALD_OWNER_TIMEZONE", raising=False)
    store = HeraldStore(tmp_path / "herald.db")
    await store.init()
    try:
        outcomes = await reconcile_system_jobs(store)
        assert ("battuta-spark-triage", "created") in outcomes
        triage = await store.get_job("battuta-spark-triage")
        assert triage is not None
        assert triage.schedule.timezone == "Europe/London"
    finally:
        await store.close()


async def test_reconcile_system_jobs_provisions_only_the_system_drills(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Test-controlled SYSTEM_JOBS fixture; persistence stays on the real SQLite store.
    import battuta_herald.cli as cli

    monkeypatch.setattr(
        cli,
        "SYSTEM_JOBS",
        (
            cli._SystemJobSpec("battuta-memory-dream", "battuta-memory-dream", "cos", "nightly-memory-dream", "30 5 * * *"),
            cli._SystemJobSpec("battuta-spark-triage", "battuta-spark-triage", "cos", "spark-triage", "*/5 * * * *", owner_timezone=True),
        ),
    )
    store = HeraldStore(tmp_path / "herald.db")
    await store.init()
    try:
        outcomes = await reconcile_system_jobs(store, owner_timezone="Europe/London")
        assert sorted(outcomes) == sorted(
            [
                ("battuta-memory-dream", "created"),
                ("battuta-spark-triage", "created"),
            ]
        )
        jobs = await store.list_jobs()
        assert {job.drill_id for job in jobs} == {"nightly-memory-dream", "spark-triage"}
        assert all(job.system_owned for job in jobs)
        again = await reconcile_system_jobs(store, owner_timezone="Europe/London")
        assert {status for _, status in again} == {"unchanged"}
        assert len(await store.list_jobs()) == len(jobs)
    finally:
        await store.close()


async def test_reconcile_system_jobs_leaves_existing_retired_drill_jobs_untouched(tmp_path: Path) -> None:
    store = HeraldStore(tmp_path / "herald.db")
    await store.init()
    try:
        now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
        planner, _ = await store.create_job(
            JobCreate(
                name="fake-retired-drill",
                target_role="cos",
                drill_id="retired-drill",
                params={"force_lead_time": 30},
                schedule=CronSchedule(expr="0 5 * * *"),
            ),
            now_utc=now,
        )
        paused, _ = await store.create_job(
            JobCreate(
                name="fake-retired-drill-paused",
                target_role="cos",
                drill_id="retired-drill",
                schedule=CronSchedule(expr="0 6 * * *"),
                enabled=False,
            ),
            now_utc=now,
        )

        await reconcile_system_jobs(store, now_utc=now, owner_timezone="Europe/London")
        await reconcile_system_jobs(store, now_utc=now, owner_timezone="Europe/London")

        assert await store.get_job(planner.id) == planner
        assert await store.get_job(paused.id) == paused
        assert planner.system_owned is False and paused.status == "paused"
    finally:
        await store.close()


async def test_invalid_timezone_does_not_block_other_cli_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import battuta_herald.cli as cli

    monkeypatch.setenv("HERALD_OWNER_TIMEZONE", "Not/A_Zone")
    monkeypatch.setenv("HERALD_DB_PATH", str(tmp_path / "herald.db"))
    served = []
    monkeypatch.setattr(cli, "build_app", lambda settings: served.append(settings.owner_timezone))
    monkeypatch.setattr(cli.uvicorn, "run", lambda *args, **kwargs: None)

    async def sync(settings, zip_paths, drill_id, preserve_existing=False):
        assert settings.owner_timezone == "Not/A_Zone"
        return []

    monkeypatch.setattr(cli, "_sync_local_drills", sync)
    monkeypatch.setattr(cli, "_notify_running_daemon", lambda *args: False)
    runner = CliRunner()
    serve = await asyncio.to_thread(runner.invoke, cli_main, ["serve"])
    assert serve.exit_code == 0, serve.output
    assert served == ["Not/A_Zone"]
    synced = await asyncio.to_thread(runner.invoke, cli_main, ["sync-drill"])
    assert synced.exit_code == 0, synced.output
    store = HeraldStore(tmp_path / "herald.db")
    await store.init()
    existing, _ = await store.create_job(
        JobCreate(name="existing-job", target_role="cos", drill_id="timed-nudge", schedule=CronSchedule(expr="0 9 * * *")),
        now_utc=datetime.now(timezone.utc),
    )
    await store.close()
    rejected = await asyncio.to_thread(runner.invoke, cli_main, ["reconcile-system-jobs"])
    assert rejected.exit_code != 0
    assert "invalid_config" in rejected.output
    store = HeraldStore(tmp_path / "herald.db")
    await store.init()
    try:
        assert await store.get_job("battuta-memory-dream") is None
        assert await store.get_job(existing.id) == existing
    finally:
        await store.close()


async def _spark_job(herald_env, monkeypatch, drill_id, fake_request):
    """Run a bundled Spark drill in-process, with a fake Spark API, as a job of the real engine."""
    import shutil

    engine = herald_env["engine"]
    source = Path(__file__).resolve().parents[2] / "drills" / drill_id
    shutil.copytree(source, engine.drills.drills_dir / drill_id)
    await engine.drills.sync_drills(drill_id=drill_id)
    spec = importlib.util.spec_from_file_location("spark_test", source / "drill.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "request", fake_request)
    monkeypatch.setenv("SPARK_LOCAL_TOKEN", "test-secret")

    class FailedDecision:
        async def decide(self, *args, **kwargs):
            raise RuntimeError("unavailable")

    async def run_drill(*args, **kwargs):
        result = await module.invoke(FailedDecision(), {})
        return SubprocessOutcome(exit_status="succeeded", result=InvokeResult.model_validate(result))

    monkeypatch.setattr(engine.runner, "run_drill", run_drill)
    job, _ = await engine.store.create_job(
        JobCreate(name=f"test-{drill_id}", target_role="cos", drill_id=drill_id, schedule=CronSchedule(expr="0 10 * * *")),
        now_utc=datetime.now(timezone.utc),
    )
    return job


@pytest.mark.parametrize("drill_id", ["spark-triage", "spark-explore"])
async def test_spark_failure_reporting(herald_env, monkeypatch, drill_id):
    import urllib.error

    engine = herald_env["engine"]
    calls = []
    def failing_request(*args):
        calls.append(args)
        raise urllib.error.URLError("unavailable")

    job = await _spark_job(herald_env, monkeypatch, drill_id, failing_request)
    run = await engine.execute_job(job)
    assert len(calls) == 1
    # An unreachable Spark API is a recorded failure, alerted once within the cooldown.
    assert (run.status, run.error_code) == ("failed", "spark_unreachable")
    assert (await engine.execute_job(job)).status == "failed"
    assert len(herald_env["mail"].sent) == 1


async def test_fis264_a_persistent_decision_failure_fails_and_alerts_once(herald_env, monkeypatch):
    engine = herald_env["engine"]

    def new_owner_text(*args):
        return {"idleMinutes": 20, "lastOwnerCursor": "old", "workerRunning": False, "hasUnprocessed": True,
                "turns": [{"role": "owner", "text": "hello", "cursor": "old"}], "unprocessedOwnerCursors": ["old"]}

    # _spark_job's decision always raises.
    job = await _spark_job(herald_env, monkeypatch, "spark-triage", new_owner_text)
    runs = [await engine.execute_job(job) for _ in range(3)]
    assert [run.status for run in runs] == ["failed"] * 3
    assert len(herald_env["mail"].sent) == 1


@pytest.mark.parametrize("drill_id", ["spark-triage", "spark-explore"])
async def test_fis264_a_spark_failure_alert_is_capped_per_job_and_error_for_6h(herald_env, monkeypatch, drill_id):
    import urllib.error

    engine = herald_env["engine"]
    start = datetime.now(timezone.utc)
    clock = [start]
    monkeypatch.setattr(engine, "_clock", lambda: clock[0])
    error = [urllib.error.URLError("unavailable")]

    def failing_request(*args):
        raise error[0]

    job = await _spark_job(herald_env, monkeypatch, drill_id, failing_request)

    async def alerts_after(elapsed, code):
        clock[0] = start + elapsed
        assert (await engine.execute_job(job)).error_code == code
        return len(herald_env["mail"].sent)

    assert await alerts_after(timedelta(), "spark_unreachable") == 1
    assert await alerts_after(timedelta(hours=5, minutes=59), "spark_unreachable") == 1
    error[0] = urllib.error.HTTPError("http://127.0.0.1:8907/state", 401, "denied", {}, None)
    assert await alerts_after(timedelta(hours=5, minutes=59), "spark_rejected") == 2
    error[0] = urllib.error.URLError("unavailable")
    assert await alerts_after(timedelta(hours=6, minutes=1), "spark_unreachable") == 3


@pytest.mark.parametrize("drill_id", ["spark-triage", "spark-explore"])
async def test_fis264_a_spark_failure_alert_cap_survives_a_successful_run(herald_env, monkeypatch, drill_id):
    import urllib.error

    engine = herald_env["engine"]
    reachable = [False]

    def flapping_request(*args):
        if not reachable[0]:
            raise urllib.error.URLError("unavailable")
        return {"idleMinutes": None, "lastOwnerCursor": None, "workerRunning": False, "hasUnprocessed": False}

    job = await _spark_job(herald_env, monkeypatch, drill_id, flapping_request)
    assert (await engine.execute_job(job)).status == "failed"
    reachable[0] = True
    assert (await engine.execute_job(job)).status == "succeeded"
    reachable[0] = False
    assert (await engine.execute_job(job)).status == "failed"
    assert len(herald_env["mail"].sent) == 1


async def test_mcp_drill_sync_force_remove_and_error_responses(herald_env: dict[str, Any]) -> None:
    client: httpx.AsyncClient = herald_env["client"]
    engine: HeraldEngine = herald_env["engine"]
    tmp_path: Path = herald_env["tmp_path"]

    zip_path = tmp_path / "sync-tool.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("from-mcp-zip/manifest.toml", 'kind = "prompt"\ndescription = "Zip tool"\n')
        zf.writestr("from-mcp-zip/prompt.md", "Synced prompt")

    async with streamable_http_client(
        "http://127.0.0.1:8905/mcp",
        http_client=client,
    ) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()

            synced = _body_of(
                await session.call_tool("herald_drill_sync", {"zip_path": str(zip_path)})
            )
            assert [p["drill_id"] for p in synced["drills"]] == ["from-mcp-zip"]
            assert synced["drills"][0]["status"] == "ready"

            created = _body_of(
                await session.call_tool(
                    "herald_create_job",
                    {
                        "name": "active-zip-job",
                        "target_role": "cos",
                        "drill_id": "from-mcp-zip",
                        "schedule": {"type": "once", "delay_seconds": 600},
                    },
                )
            )
            assert created["action"] == "created"

            # force=True removes the drill even while an active job references it.
            removed = _body_of(
                await session.call_tool(
                    "herald_drill_remove",
                    {"drill_id": "from-mcp-zip", "force": True},
                )
            )
            assert removed == {"drill_id": "from-mcp-zip", "removed": True}
            assert engine.drills.get_drill("from-mcp-zip") is None

            missing_job = _error_of(
                await session.call_tool("herald_get_job", {"job_id": "does-not-exist"})
            )
            assert missing_job["code"] == "job_not_found"

            unknown_tool = _error_of(await session.call_tool("herald_no_such_tool", {}))
            assert unknown_tool["code"] == "unknown_tool"

            bad_args = _error_of(
                await session.call_tool("herald_list_runs", {"limit": 0})
            )
            assert bad_args["code"] == "invalid_input"


async def test_sdk_herald_context_roundtrip_and_callback_protections(
    herald_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    import urllib.error
    import urllib.request

    from battuta_herald.sdk import HeraldContext

    monkeypatch.setenv("HERALD_OWNER_TIMEZONE", "America/New_York")

    engine: HeraldEngine = herald_env["engine"]
    app = herald_env["app"]
    client: httpx.AsyncClient = herald_env["client"]
    tmp_path: Path = herald_env["tmp_path"]

    await engine.drills.init_drill("timed-nudge", "prompt", "Nudge")
    await engine.drills.update_drill("timed-nudge", prompt="Nudge: {{msg}}")
    await engine.drills.prepare_drill("timed-nudge")

    # Also test system-owned job cannot be cancelled via callback.
    await reconcile_system_jobs(engine.store)

    token = engine.register_run_token("run-sdk-e2e", "job-sdk-parent", "cos", False)

    # Non-local Host on internal run route is rejected with 403.
    bad_host = await client.post(
        "/internal/runs/run-sdk-e2e/decide",
        headers={"host": "evil.example", "Authorization": f"Bearer {token}"},
        json={"prompt": "hi", "data": {}},
    )
    assert bad_host.status_code == 403

    loop = asyncio.get_running_loop()

    class _FakeUrllibResp:
        def __init__(self, status: int, body: bytes) -> None:
            self.status = status
            self._body = body

        def read(self) -> bytes:
            return self._body

        def __enter__(self) -> _FakeUrllibResp:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

    def asgi_opener_open(
        self: urllib.request.OpenerDirector,
        req: urllib.request.Request | str,
        data: bytes | None = None,
        timeout: float | None = 30.0,
    ) -> _FakeUrllibResp:
        del self, data, timeout
        assert isinstance(req, urllib.request.Request)
        headers = {k: v for k, v in req.header_items()}
        fut = asyncio.run_coroutine_threadsafe(
            client.request(req.get_method(), req.selector, headers=headers, content=req.data),
            loop,
        )
        resp = fut.result(timeout=5.0)
        if resp.status_code >= 400:
            raise urllib.error.HTTPError(
                req.full_url,
                resp.status_code,
                "Error",
                hdrs=None,  # type: ignore[arg-type]
                fp=io.BytesIO(resp.content),
            )
        return _FakeUrllibResp(resp.status_code, resp.content)

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", asgi_opener_open)

    ctx = HeraldContext(
        job_id="job-sdk-parent",
        run_id="run-sdk-e2e",
        drill_id="calendar-planner",
        drill_dir=tmp_path,
        dry_run=False,
        callback_url="http://127.0.0.1:8905",
        run_token=token,
    )

    assert await ctx.state.get("missing", "default-val") == "default-val"
    await ctx.state.set("seen", ["a", "b"])
    assert await ctx.state.get("seen") == ["a", "b"]
    assert await ctx.state.delete("seen") is True

    decision = await ctx.decide("Notify?", true_when="a deadline", false_when="noise", data={"items": 2})
    assert decision.notify is True and decision.notify_probability == 0.9

    scheduled = await ctx.schedule(
        {
            "name": "sdk-child-nudge",
            "drill_id": "timed-nudge",
            "params": {"msg": "hello"},
            "schedule": {"type": "once", "delay_seconds": 120},
        }
    )
    assert scheduled["target_role"] == "cos"

    cancelled = await ctx.cancel_job(scheduled["id"])
    assert cancelled["status"] == "cancelled"

    from battuta_herald.sdk import HeraldCallbackError

    with pytest.raises(HeraldCallbackError) as exc:
        await ctx.cancel_job("battuta-memory-dream")
    assert exc.value.status_code == 403
    assert exc.value.code == "system_owned_protected"
    del app


async def test_cli_sync_drill_rejects_invalid_drill(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drills_dir = tmp_path / "drills"
    bad_drill = drills_dir / "broken-script"
    bad_drill.mkdir(parents=True)
    (bad_drill / "manifest.toml").write_text('kind = "script"\ndescription = "Broken"\n', encoding="utf-8")
    (bad_drill / "pyproject.toml").write_text('[project]\nname = "broken"\nversion = "0.1.0"\n', encoding="utf-8")
    (bad_drill / "drill.py").write_text("def invoke(ctx):\n    return {}\n", encoding="utf-8")

    monkeypatch.setenv("HERALD_DRILLS_DIR", str(drills_dir))
    monkeypatch.setenv("HERALD_DB_PATH", str(tmp_path / "herald.db"))
    monkeypatch.setenv("HERALD_LOCKS_DIR", str(tmp_path / "locks"))
    monkeypatch.setenv("HERALD_UV_BIN", _write_fake_uv(tmp_path))

    runner = CliRunner()
    res = await asyncio.to_thread(
        runner.invoke,
        cli_main,
        ["sync-drill", "--drill-id", "broken-script"],
    )
    assert res.exit_code != 0
    assert "broken-script" in res.output


async def test_run_schedule_enforces_max_timeout_and_lifespan_closes_store(
    tmp_path: Path,
) -> None:
    drills_dir = tmp_path / "drills"
    db_path = tmp_path / "herald.db"
    locks_dir = tmp_path / "locks"
    uv_bin = _write_fake_uv(tmp_path)
    settings = Settings(
        drills_dir=drills_dir,
        db_path=db_path,
        locks_dir=locks_dir,
        max_timeout_seconds=60,
        uv_bin=uv_bin,
    )
    store = HeraldStore(db_path)
    drills = DrillRegistry(drills_dir, uv_bin=uv_bin)
    runner = SubprocessRunner(ProcessLockManager(locks_dir), drills_dir, kill_grace_seconds=0.2)
    engine = HeraldEngine(
        settings,
        store,
        drills,
        runner,
        FakeDecision(),  # type: ignore[arg-type]
        FakeMail(),  # type: ignore[arg-type]
        tick_seconds=60.0,
    )
    app = create_app(engine)

    async with app.router.lifespan_context(app):
        assert store._conn is not None
        await engine.drills.init_drill("timed-nudge", "prompt", "Nudge")
        await engine.drills.update_drill("timed-nudge", prompt="Nudge!")
        await engine.drills.prepare_drill("timed-nudge")

        token = engine.register_run_token("run-timeout-check", "job-p", "cos", False)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://127.0.0.1:8905",
        ) as client:
            bad = await client.post(
                "/internal/runs/run-timeout-check/schedule",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "name": "too-long-timeout",
                    "drill_id": "timed-nudge",
                    "schedule": {"type": "once", "delay_seconds": 60},
                    "timeout_seconds": 120,
                },
            )
            assert bad.status_code == 400
            assert bad.json()["code"] == "invalid_timeout"

    assert store._conn is None


async def _seed_job_with_run(
    engine: HeraldEngine,
    name: str,
    params: dict[str, Any],
    *,
    run_status: str | None = "succeeded",
    message: str = "hello",
    data: dict[str, Any] | None = None,
):
    job, _ = await engine.store.create_job(
        JobCreate(
            name=name,
            target_role="cos",
            drill_id="timed-nudge",
            params=params,
            schedule=CronSchedule(type="cron", expr="0 9 * * *"),
        ),
        now_utc=datetime.now(timezone.utc),
    )
    run = None
    if run_status is not None:
        run = await engine.store.create_run(
            job.id, "timed-nudge", "cos", log_path="/secret/log", pid=123, pgid=123
        )
        run = await engine.store.finish_run(
            run.id, status=run_status, message=message, data=data, error_code=None
        )
    return job, run


async def test_job_output_read_limited_to_read_job_id(herald_env: dict[str, Any]) -> None:
    client: httpx.AsyncClient = herald_env["client"]
    engine: HeraldEngine = herald_env["engine"]

    source, _ = await _seed_job_with_run(engine, "source-job", {}, message="old", data={"v": 0})
    # newest succeeded run wins; a later failed run is ignored.
    latest = await engine.store.create_run(source.id, "timed-nudge", "cos", log_path="/secret/log", pid=7)
    latest = await engine.store.finish_run(latest.id, status="succeeded", message="new", data={"v": 2})
    failed = await engine.store.create_run(source.id, "timed-nudge", "cos")
    await engine.store.finish_run(failed.id, status="failed", message="bad", error_code="x")
    other, _ = await _seed_job_with_run(engine, "other-job", {}, data={"secret": 1})
    reader, _ = await _seed_job_with_run(
        engine, "reader-job", {"read_job_id": source.id}, run_status=None
    )
    plain, _ = await _seed_job_with_run(engine, "plain-job", {}, run_status=None)

    token = engine.register_run_token("run-reader", reader.id, "cos", False)
    headers = {"Authorization": f"Bearer {token}"}

    ok = await client.get(f"/internal/runs/run-reader/job-outputs/{source.id}", headers=headers)
    assert ok.status_code == 200
    assert ok.json() == {
        "job_id": source.id,
        "run_id": latest.id,
        "finished_at": ok.json()["finished_at"],
        "message": "new",
        "data": {"v": 2},
    }
    assert set(ok.json()) == {"job_id", "run_id", "finished_at", "message", "data"}
    assert ok.json()["finished_at"]

    # a different job (including its own) is refused
    for forbidden in (other.id, reader.id, "nope"):
        res = await client.get(f"/internal/runs/run-reader/job-outputs/{forbidden}", headers=headers)
        assert res.status_code == 403
        assert res.json()["code"] == "job_output_forbidden"

    # a job without read_job_id is refused
    plain_token = engine.register_run_token("run-plain", plain.id, "cos", False)
    res = await client.get(
        f"/internal/runs/run-plain/job-outputs/{source.id}",
        headers={"Authorization": f"Bearer {plain_token}"},
    )
    assert res.status_code == 403 and res.json()["code"] == "job_output_forbidden"

    # token is required
    assert (await client.get(f"/internal/runs/run-reader/job-outputs/{source.id}")).status_code == 401


async def test_job_output_not_found_without_succeeded_run(herald_env: dict[str, Any]) -> None:
    client: httpx.AsyncClient = herald_env["client"]
    engine: HeraldEngine = herald_env["engine"]

    source, _ = await _seed_job_with_run(engine, "failed-only", {}, run_status="failed")
    empty, _ = await _seed_job_with_run(engine, "no-runs", {}, run_status=None)
    for target in (source, empty):
        reader, _ = await _seed_job_with_run(
            engine, f"reader-{target.name}", {"read_job_id": target.id}, run_status=None
        )
        token = engine.register_run_token(f"run-{target.name}", reader.id, "cos", False)
        res = await client.get(
            f"/internal/runs/run-{target.name}/job-outputs/{target.id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == 404
        assert res.json()["code"] == "job_output_not_found"


async def test_scheduled_child_cannot_set_read_job_id(
    herald_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    client: httpx.AsyncClient = herald_env["client"]
    engine: HeraldEngine = herald_env["engine"]
    # Stub drill lookup so the schedule route sees a ready drill without registering one.
    monkeypatch.setattr(
        engine.drills, "get_drill", lambda drill_id: SimpleNamespace(status="ready", default_enabled=True)
    )

    target, _ = await _seed_job_with_run(engine, "private-job", {}, data={"secret": 1})
    # operator-configured reader: may read exactly its configured job.
    reader, _ = await _seed_job_with_run(
        engine, "operator-reader", {"read_job_id": target.id}, run_status=None
    )
    parent, _ = await _seed_job_with_run(engine, "parent-drill", {}, run_status=None)
    parent_token = engine.register_run_token("run-parent", parent.id, "cos", False)
    parent_headers = {"Authorization": f"Bearer {parent_token}"}

    for params in (
        {"read_job_id": target.id},
        {"read_job_id": "anything", "msg": "x"},
        {"read_job_id": ""},
        {"read_job_id": None},
    ):
        name = f"child-{len(await engine.store.list_jobs())}"
        res = await client.post(
            "/internal/runs/run-parent/schedule",
            headers=parent_headers,
            json={
                "name": name,
                "drill_id": "timed-nudge",
                "params": params,
                "schedule": {"type": "once", "delay_seconds": 600},
            },
        )
        assert res.status_code == 403, res.text
        assert res.json()["code"] == "job_output_forbidden"
        assert "read_job_id" in res.json()["message"]
        assert all(j.name != name for j in await engine.store.list_jobs())

    # a child without read_job_id is still accepted but gets no read access.
    ok = await client.post(
        "/internal/runs/run-parent/schedule",
        headers=parent_headers,
        json={
            "name": "plain-child",
            "drill_id": "timed-nudge",
            "params": {"msg": "hi"},
            "schedule": {"type": "once", "delay_seconds": 600},
        },
    )
    assert ok.status_code == 200
    child_token = engine.register_run_token("run-child", ok.json()["id"], "cos", False)
    denied = await client.get(
        f"/internal/runs/run-child/job-outputs/{target.id}",
        headers={"Authorization": f"Bearer {child_token}"},
    )
    assert denied.status_code == 403 and denied.json()["code"] == "job_output_forbidden"

    # the operator-configured job still reads exactly its configured job.
    reader_token = engine.register_run_token("run-reader", reader.id, "cos", False)
    reader_headers = {"Authorization": f"Bearer {reader_token}"}
    allowed = await client.get(f"/internal/runs/run-reader/job-outputs/{target.id}", headers=reader_headers)
    assert allowed.status_code == 200 and allowed.json()["data"] == {"secret": 1}
    for other in (parent.id, reader.id, ok.json()["id"]):
        res = await client.get(f"/internal/runs/run-reader/job-outputs/{other}", headers=reader_headers)
        assert res.status_code == 403 and res.json()["code"] == "job_output_forbidden"


async def _child_mcp_call(
    herald_env: dict[str, Any], run_token: str, tool: str, arguments: dict[str, Any]
) -> Any:
    """Call an /mcp tool the way a scheduled child's drill subprocess could: holding its own run token."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=herald_env["app"]),
        base_url="http://127.0.0.1:8905",
        headers={"Authorization": f"Bearer {run_token}"},
    ) as child_client:
        async with streamable_http_client("http://127.0.0.1:8905/mcp", http_client=child_client) as (
            read,
            write,
            _,
        ):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await session.call_tool(tool, arguments)


async def test_scheduled_child_cannot_set_read_job_id_via_mcp_update_job(herald_env: dict[str, Any]) -> None:
    client: httpx.AsyncClient = herald_env["client"]
    engine: HeraldEngine = herald_env["engine"]

    target, _ = await _seed_job_with_run(engine, "private-job", {}, data={"secret": 1})
    child, _ = await _seed_job_with_run(engine, "scheduled-child", {"msg": "hi"}, run_status=None)
    child_token = engine.register_run_token("run-child", child.id, "cos", False)

    result = await _child_mcp_call(
        herald_env, child_token, "herald_update_job",
        {"job_id": child.id, "params": {"read_job_id": target.id}},
    )

    stored = await engine.store.get_job(child.id)
    assert stored is not None
    assert "read_job_id" not in stored.params, f"child set read_job_id via /mcp: {stored.params}"
    assert result.isError and json.loads(result.content[0].text)["code"] == "job_output_forbidden"
    denied = await client.get(
        f"/internal/runs/run-child/job-outputs/{target.id}",
        headers={"Authorization": f"Bearer {child_token}"},
    )
    assert denied.status_code == 403


async def test_scheduled_child_cannot_set_read_job_id_via_mcp_create_job(
    herald_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    engine: HeraldEngine = herald_env["engine"]
    # Test-only stub: the drill is not registered on disk, so make get_drill report a ready drill.
    monkeypatch.setattr(
        engine.drills, "get_drill", lambda drill_id: SimpleNamespace(status="ready", default_enabled=True)
    )

    target, _ = await _seed_job_with_run(engine, "private-job", {}, data={"secret": 1})
    parent, _ = await _seed_job_with_run(engine, "parent-drill", {}, run_status=None)
    parent_token = engine.register_run_token("run-parent", parent.id, "cos", False)

    result = await _child_mcp_call(
        herald_env, parent_token, "herald_create_job",
        {
            "name": "sneaky-child",
            "target_role": "cos",
            "drill_id": "timed-nudge",
            "params": {"read_job_id": target.id},
            "schedule": {"type": "once", "delay_seconds": 600},
        },
    )

    created = [j for j in await engine.store.list_jobs() if j.name == "sneaky-child"]
    assert not created, f"child created a job with read_job_id via /mcp: {[j.params for j in created]}"
    assert result.isError and json.loads(result.content[0].text)["code"] == "job_output_forbidden"


async def test_scheduled_child_cannot_read_other_job_logs_or_runs_via_mcp(herald_env: dict[str, Any]) -> None:
    engine: HeraldEngine = herald_env["engine"]

    target, run = await _seed_job_with_run(engine, "private-job", {}, data={"secret": 1})
    assert run is not None
    child, _ = await _seed_job_with_run(engine, "scheduled-child", {}, run_status=None)  # no read_job_id
    child_token = engine.register_run_token("run-child", child.id, "cos", False)

    listed = await _child_mcp_call(herald_env, child_token, "herald_list_runs", {"job_id": target.id})
    got = await _child_mcp_call(herald_env, child_token, "herald_get_run", {"run_id": run.id})

    assert listed.isError, f"child listed another job's runs via /mcp: {listed.content[0].text}"
    assert got.isError, f"child read another job's run/log tail via /mcp: {got.content[0].text}"


async def test_drill_token_cannot_list_or_get_other_job_runs_via_mcp(herald_env: dict[str, Any]) -> None:
    engine: HeraldEngine = herald_env["engine"]

    target, target_run = await _seed_job_with_run(engine, "private-job", {}, data={"secret": 1})
    assert target_run is not None
    child, own_run = await _seed_job_with_run(engine, "scheduled-child", {})
    assert own_run is not None
    child_token = engine.register_run_token(own_run.id, child.id, "cos", False)

    other_list = await _child_mcp_call(herald_env, child_token, "herald_list_runs", {"job_id": target.id})
    other_get = await _child_mcp_call(herald_env, child_token, "herald_get_run", {"run_id": target_run.id})
    unfiltered = await _child_mcp_call(herald_env, child_token, "herald_list_runs", {})
    jobs = await _child_mcp_call(herald_env, child_token, "herald_list_jobs", {})
    own_list = await _child_mcp_call(herald_env, child_token, "herald_list_runs", {"job_id": child.id})
    own_get = await _child_mcp_call(herald_env, child_token, "herald_get_run", {"run_id": own_run.id})

    assert other_list.isError, f"listed another job's runs: {other_list.content[0].text}"
    assert json.loads(other_list.content[0].text)["code"] == "job_output_forbidden"
    assert other_get.isError, f"read another job's run: {other_get.content[0].text}"
    assert json.loads(other_get.content[0].text)["code"] == "job_output_forbidden"
    assert [r["id"] for r in json.loads(unfiltered.content[0].text)["runs"]] == [own_run.id]
    assert [j["id"] for j in json.loads(jobs.content[0].text)["jobs"]] == [child.id]
    assert not own_list.isError and [r["id"] for r in json.loads(own_list.content[0].text)["runs"]] == [own_run.id]
    assert not own_get.isError and json.loads(own_get.content[0].text)["run"]["id"] == own_run.id


async def test_token_less_operator_mcp_calls_unchanged(herald_env: dict[str, Any]) -> None:
    client: httpx.AsyncClient = herald_env["client"]
    engine: HeraldEngine = herald_env["engine"]

    first, first_run = await _seed_job_with_run(engine, "first-job", {}, data={"a": 1})
    second, second_run = await _seed_job_with_run(engine, "second-job", {}, data={"b": 2})
    assert first_run is not None and second_run is not None

    async def operator_call(tool: str, arguments: dict[str, Any]) -> Any:
        async with streamable_http_client("http://127.0.0.1:8905/mcp", http_client=client) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await session.call_tool(tool, arguments)

    jobs = await operator_call("herald_list_jobs", {})
    all_runs = await operator_call("herald_list_runs", {})
    first_runs = await operator_call("herald_list_runs", {"job_id": first.id})
    got = await operator_call("herald_get_run", {"run_id": second_run.id})

    assert not any(r.isError for r in (jobs, all_runs, first_runs, got))
    assert {j["id"] for j in json.loads(jobs.content[0].text)["jobs"]} == {first.id, second.id}
    assert {r["id"] for r in json.loads(all_runs.content[0].text)["runs"]} == {first_run.id, second_run.id}
    assert [r["id"] for r in json.loads(first_runs.content[0].text)["runs"]] == [first_run.id]
    assert json.loads(got.content[0].text)["run"]["job_id"] == second.id


async def _scoped_pair(engine: HeraldEngine):
    """Seed a private target job (with a run) and a scheduled child (with a run + live run token)."""
    target, target_run = await _seed_job_with_run(engine, "private-job", {}, data={"secret": 1})
    child, own_run = await _seed_job_with_run(engine, "scheduled-child", {})
    assert target_run is not None and own_run is not None
    child_token = engine.register_run_token(own_run.id, child.id, "cos", False)
    return target, target_run, child, own_run, child_token


def _code_of(result: Any) -> str:
    assert result.isError, f"expected a refusal, got: {result.content[0].text}"
    return json.loads(result.content[0].text)["code"]


async def test_mcp_hello_scoped_to_run_token_job(herald_env: dict[str, Any]) -> None:
    engine: HeraldEngine = herald_env["engine"]
    target, target_run, child, own_run, child_token = await _scoped_pair(engine)
    now = datetime.now(timezone.utc)
    await engine.drills.init_drill("timed-nudge", "prompt", "own drill")
    await engine.drills.init_drill("other-drill", "prompt", "someone else's drill")
    await engine.store.create_run(target.id, "timed-nudge", "cos", started_at=now, status="running")
    await engine.store.create_run(child.id, "timed-nudge", "cos", started_at=now, status="running")

    hello = _body_of(await _child_mcp_call(herald_env, child_token, "herald_hello", {}))

    assert [j["id"] for j in hello["jobs"]] == [child.id]
    assert {r["job_id"] for r in hello["running_runs"]} == {child.id}
    assert [d["drill_id"] for d in hello["drills"]] == ["timed-nudge"]


async def test_mcp_get_job_refuses_other_job_with_run_token(herald_env: dict[str, Any]) -> None:
    engine: HeraldEngine = herald_env["engine"]
    target, _, child, _, child_token = await _scoped_pair(engine)

    other = await _child_mcp_call(herald_env, child_token, "herald_get_job", {"job_id": target.id})
    own = await _child_mcp_call(herald_env, child_token, "herald_get_job", {"job_id": child.id})

    assert _code_of(other) == "job_output_forbidden"
    assert json.loads(own.content[0].text)["job"]["id"] == child.id and not own.isError


async def test_mcp_update_job_refuses_other_job_with_run_token(herald_env: dict[str, Any]) -> None:
    engine: HeraldEngine = herald_env["engine"]
    target, _, child, _, child_token = await _scoped_pair(engine)

    other = await _child_mcp_call(
        herald_env, child_token, "herald_update_job", {"job_id": target.id, "params": {"msg": "pwn"}}
    )
    own = await _child_mcp_call(
        herald_env, child_token, "herald_update_job", {"job_id": child.id, "params": {"msg": "mine"}}
    )

    assert _code_of(other) == "job_output_forbidden"
    assert (await engine.store.get_job(target.id)).params == {}  # type: ignore[union-attr]
    assert not own.isError and (await engine.store.get_job(child.id)).params == {"msg": "mine"}  # type: ignore[union-attr]


async def test_mcp_cancel_job_refuses_other_job_with_run_token(herald_env: dict[str, Any]) -> None:
    engine: HeraldEngine = herald_env["engine"]
    target, _, child, _, child_token = await _scoped_pair(engine)

    other = await _child_mcp_call(herald_env, child_token, "herald_cancel_job", {"job_id": target.id})
    status_after_refusal = (await engine.store.get_job(target.id)).status  # type: ignore[union-attr]
    own = await _child_mcp_call(herald_env, child_token, "herald_cancel_job", {"job_id": child.id})

    assert _code_of(other) == "job_output_forbidden"
    assert status_after_refusal == "active"
    assert not own.isError and (await engine.store.get_job(child.id)).status == "cancelled"  # type: ignore[union-attr]


async def test_mcp_run_job_now_refuses_other_job_with_run_token(herald_env: dict[str, Any]) -> None:
    engine: HeraldEngine = herald_env["engine"]
    target, _, child, _, child_token = await _scoped_pair(engine)
    runs_before = len(await engine.store.list_runs(job_id=target.id))

    other = await _child_mcp_call(
        herald_env, child_token, "herald_run_job_now", {"job_id": target.id, "dry_run": True}
    )

    assert _code_of(other) == "job_output_forbidden"
    assert len(await engine.store.list_runs(job_id=target.id)) == runs_before
    own = await _child_mcp_call(
        herald_env, child_token, "herald_run_job_now", {"job_id": child.id, "dry_run": True}
    )
    assert not own.isError and json.loads(own.content[0].text)["run"]["job_id"] == child.id


async def test_mcp_kill_run_refuses_other_job_run_with_run_token(
    herald_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    engine: HeraldEngine = herald_env["engine"]
    target, target_run, _, own_run, child_token = await _scoped_pair(engine)
    killed: list[str] = []

    async def fake_kill(run_id: str) -> bool:
        killed.append(run_id)
        return True

    monkeypatch.setattr(engine.runner, "kill_run", fake_kill)

    other = await _child_mcp_call(herald_env, child_token, "herald_kill_run", {"run_id": target_run.id})
    own = await _child_mcp_call(herald_env, child_token, "herald_kill_run", {"run_id": own_run.id})

    assert _code_of(other) == "job_output_forbidden"
    assert killed == [own_run.id] and not own.isError


async def test_mcp_create_job_idempotency_key_cannot_overwrite_other_job(
    herald_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    engine: HeraldEngine = herald_env["engine"]
    # Test-only stub: the drill is not registered on disk, so make get_drill report a ready drill.
    monkeypatch.setattr(
        engine.drills, "get_drill", lambda drill_id: SimpleNamespace(status="ready", default_enabled=True)
    )
    now = datetime.now(timezone.utc)
    schedule = CronSchedule(type="cron", expr="0 9 * * *")
    target, _ = await engine.store.create_job(
        JobCreate(name="private-job", target_role="cos", drill_id="timed-nudge", params={"a": 1},
                  schedule=schedule, idempotency_key="shared-key"),
        now_utc=now,
    )
    child, _ = await engine.store.create_job(
        JobCreate(name="scheduled-child", target_role="cos", drill_id="timed-nudge", schedule=schedule,
                  idempotency_key="own-key"),
        now_utc=now,
    )
    child_run = await engine.store.create_run(child.id, "timed-nudge", "cos")
    child_token = engine.register_run_token(child_run.id, child.id, "cos", False)

    def args(name: str, key: str | None) -> dict[str, Any]:
        return {"name": name, "target_role": "cos", "drill_id": "timed-nudge", "params": {"x": 1},
                "schedule": {"type": "once", "delay_seconds": 600}, "idempotency_key": key}

    clobber = await _child_mcp_call(herald_env, child_token, "herald_create_job", args("clobbered", "shared-key"))
    fresh = await _child_mcp_call(herald_env, child_token, "herald_create_job", args("fresh-child", None))
    own = await _child_mcp_call(herald_env, child_token, "herald_create_job", args("renamed-child", "own-key"))

    assert _code_of(clobber) == "job_output_forbidden"
    stored = await engine.store.get_job(target.id)
    assert stored is not None and stored.name == "private-job" and stored.params == {"a": 1}
    assert not fresh.isError and json.loads(fresh.content[0].text)["action"] == "created"
    assert not own.isError and json.loads(own.content[0].text)["job"]["id"] == child.id


async def test_mcp_get_drill_and_drill_list_scoped_to_own_drill(herald_env: dict[str, Any]) -> None:
    engine: HeraldEngine = herald_env["engine"]
    _, _, _, _, child_token = await _scoped_pair(engine)  # child job runs drill "timed-nudge"
    await engine.drills.init_drill("timed-nudge", "prompt", "own drill")
    await engine.drills.init_drill("other-drill", "prompt", "someone else's drill")

    other = await _child_mcp_call(herald_env, child_token, "herald_get_drill", {"drill_id": "other-drill"})
    own = await _child_mcp_call(herald_env, child_token, "herald_get_drill", {"drill_id": "timed-nudge"})
    listed = _body_of(await _child_mcp_call(herald_env, child_token, "herald_drill_list", {}))

    assert _code_of(other) == "job_output_forbidden"
    assert not own.isError and json.loads(own.content[0].text)["drill"]["drill_id"] == "timed-nudge"
    assert [d["drill_id"] for d in listed["drills"]] == ["timed-nudge"]


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("herald_drill_init", {"drill_id": "new-drill", "kind": "prompt", "description": "d"}),
        ("herald_drill_update", {"drill_id": "timed-nudge", "prompt": "rewritten"}),
        ("herald_drill_prepare", {"drill_id": "timed-nudge"}),
        ("herald_drill_sync", {}),
        ("herald_drill_test", {"drill_id": "timed-nudge", "dry_run": True}),
        ("herald_drill_remove", {"drill_id": "timed-nudge", "force": True}),
    ],
)
async def test_mcp_drill_authoring_tools_refused_for_run_token(
    herald_env: dict[str, Any], tool: str, arguments: dict[str, Any]
) -> None:
    engine: HeraldEngine = herald_env["engine"]
    _, _, _, _, child_token = await _scoped_pair(engine)
    await engine.drills.init_drill("timed-nudge", "prompt", "own drill")
    await engine.drills.prepare_drill("timed-nudge")
    drill_dir = herald_env["tmp_path"] / "drills" / "timed-nudge"
    before = (drill_dir / "prompt.md").read_text(encoding="utf-8")

    result = await _child_mcp_call(herald_env, child_token, tool, arguments)

    assert _code_of(result) == "job_output_forbidden"
    assert (drill_dir / "prompt.md").read_text(encoding="utf-8") == before
    assert engine.drills.get_drill("new-drill") is None


@pytest.mark.parametrize("kind", ["garbage", "revoked"])
@pytest.mark.parametrize(
    ("tool", "arguments"),
    [("herald_hello", {}), ("herald_list_jobs", {}), ("herald_list_runs", {}), ("herald_drill_list", {})],
)
async def test_mcp_unknown_or_revoked_bearer_is_refused_not_treated_as_operator(
    herald_env: dict[str, Any], kind: str, tool: str, arguments: dict[str, Any]
) -> None:
    engine: HeraldEngine = herald_env["engine"]
    _, _, child, own_run, child_token = await _scoped_pair(engine)
    if kind == "revoked":
        engine._revoke_run_token(own_run.id)
        bearer = child_token
    else:
        bearer = "not-a-run-token"

    result = await _child_mcp_call(herald_env, bearer, tool, arguments)

    assert _code_of(result) == "unauthorized"


async def test_token_less_operator_calls_unchanged_for_job_drill_and_hello_tools(herald_env: dict[str, Any]) -> None:
    client: httpx.AsyncClient = herald_env["client"]
    engine: HeraldEngine = herald_env["engine"]
    other, other_run = await _seed_job_with_run(engine, "other-job", {}, data={"x": 1})
    own, own_run = await _seed_job_with_run(engine, "own-job", {})
    assert other_run is not None and own_run is not None
    await engine.drills.init_drill("timed-nudge", "prompt", "own drill")
    await engine.drills.init_drill("other-drill", "prompt", "other drill")

    async def operator_call(tool: str, arguments: dict[str, Any]) -> Any:
        async with streamable_http_client("http://127.0.0.1:8905/mcp", http_client=client) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await session.call_tool(tool, arguments)

    got_job = _body_of(await operator_call("herald_get_job", {"job_id": other.id}))
    assert got_job["job"]["id"] == other.id
    _body_of(await operator_call("herald_update_job", {"job_id": other.id, "params": {"msg": "operator"}}))
    stored = await engine.store.get_job(other.id)
    assert stored is not None and stored.params == {"msg": "operator"}
    run_now = _body_of(await operator_call("herald_run_job_now", {"job_id": other.id, "dry_run": True}))
    assert run_now["run"]["job_id"] == other.id
    hello = _body_of(await operator_call("herald_hello", {}))
    assert {j["id"] for j in hello["jobs"]} >= {other.id, own.id}
    assert {d["drill_id"] for d in hello["drills"]} >= {"timed-nudge", "other-drill"}
    drills = _body_of(await operator_call("herald_drill_list", {}))
    assert {d["drill_id"] for d in drills["drills"]} >= {"timed-nudge", "other-drill"}
    other_drill = _body_of(await operator_call("herald_get_drill", {"drill_id": "other-drill"}))
    assert other_drill["drill"]["drill_id"] == "other-drill"
    _body_of(await operator_call("herald_cancel_job", {"job_id": other.id}))
    cancelled = await engine.store.get_job(other.id)
    assert cancelled is not None and cancelled.status == "cancelled"


async def test_token_less_operator_create_job_with_read_job_id_unchanged(
    herald_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    client: httpx.AsyncClient = herald_env["client"]
    engine: HeraldEngine = herald_env["engine"]
    # Test-only stub: the drill is not registered on disk, so make get_drill report a ready drill.
    monkeypatch.setattr(
        engine.drills, "get_drill", lambda drill_id: SimpleNamespace(status="ready", default_enabled=True)
    )
    target, _ = await _seed_job_with_run(engine, "private-job", {}, data={"secret": 1})

    async with streamable_http_client("http://127.0.0.1:8905/mcp", http_client=client) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            created = await session.call_tool(
                "herald_create_job",
                {
                    "name": "operator-reader",
                    "target_role": "cos",
                    "drill_id": "timed-nudge",
                    "params": {"read_job_id": target.id},
                    "schedule": {"type": "once", "delay_seconds": 600},
                },
            )
    body = _body_of(created)
    stored = await engine.store.get_job(body["job"]["id"])
    assert stored is not None and stored.params == {"read_job_id": target.id}


async def test_a_drill_with_default_enabled_false_is_not_scheduled_active(
    herald_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A scheduled job that does not say whether it is enabled takes its drill's default_enabled, as an MCP create does."""
    client: httpx.AsyncClient = herald_env["client"]
    engine: HeraldEngine = herald_env["engine"]
    monkeypatch.setattr(
        engine.drills, "get_drill", lambda drill_id: SimpleNamespace(status="ready", default_enabled=False)
    )
    token = engine.register_run_token("run-default-off", "job-parent-off", "manager", False)

    res = await client.post(
        "/internal/runs/run-default-off/schedule",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "name": "child-default-off",
            "drill_id": "timed-nudge",
            "params": {},
            "schedule": {"type": "once", "delay_seconds": 600},
        },
    )

    assert res.status_code == 200
    assert res.json()["status"] == "paused"


@pytest.mark.parametrize(
    "name, drill_default, payload, status",
    [
        pytest.param("child-drill-on", True, {}, "active", id="drill-default-on"),
        pytest.param("child-explicit-on", False, {"enabled": True}, "active", id="explicit-enabled-wins"),
    ],
)
async def test_a_scheduled_job_takes_its_drill_default_unless_it_says_otherwise(
    herald_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    drill_default: bool,
    payload: dict[str, Any],
    status: str,
) -> None:
    client: httpx.AsyncClient = herald_env["client"]
    engine: HeraldEngine = herald_env["engine"]
    monkeypatch.setattr(
        engine.drills, "get_drill", lambda drill_id: SimpleNamespace(status="ready", default_enabled=drill_default)
    )
    token = engine.register_run_token("run-default-check", "job-parent-check", "manager", False)

    res = await client.post(
        "/internal/runs/run-default-check/schedule",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "name": name,
            "drill_id": "timed-nudge",
            "params": {},
            "schedule": {"type": "once", "delay_seconds": 600},
            **payload,
        },
    )

    assert res.status_code == 200
    assert res.json()["status"] == status
