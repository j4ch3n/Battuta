"""Host-local Streamable HTTP MCP server and authenticated drill callback API."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from mcp import types
from mcp.server.fastmcp.server import StreamableHTTPASGIApp
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from battuta_herald import tools
from battuta_herald.config import HeraldError, Settings
from battuta_herald.assessment import AssessmentClient
from battuta_herald.decision import DecisionClient
from battuta_herald.engine import HeraldEngine, RunContext
from battuta_herald.locks import ProcessLockManager
from battuta_herald.mail import AgentMailClient
from battuta_herald.drills import DrillRegistry
from battuta_herald.runner import SubprocessRunner
from battuta_herald.schemas import JobCreate
from battuta_herald.store import HeraldStore

LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
_MISSING = object()

_ERROR_STATUS_CODES: dict[str, int] = {
    "unauthorized_run_token": 401,
    "system_owned_protected": 403,
    "job_not_found": 404,
    "job_output_forbidden": 403,
    "job_output_not_found": 404,
    "run_not_found": 404,
    "drill_not_found": 404,
    "job_exists": 409,
    "job_conflict": 409,
    "drill_exists": 409,
    "decision_failed": 502,
    "decision_unavailable": 503,
}


def _extract_host_without_port(raw_host: str) -> str:
    host = raw_host.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        if end == -1:
            return ""
        rest = host[end + 1 :]
        if rest and not (rest.startswith(":") and rest[1:].isdigit()):
            return ""
        return host[: end + 1]
    return host.rsplit(":", 1)[0]


def _local(request: Request) -> bool:
    """Refuse DNS-rebinding requests: the Host header must name this machine."""
    return _extract_host_without_port(request.headers.get("host", "")) in LOCAL_HOSTS


def _forbidden_response() -> JSONResponse:
    return JSONResponse(
        {"code": "forbidden", "message": "Host header must be localhost"},
        status_code=403,
    )


def _error_response(error: HeraldError) -> JSONResponse:
    status = _ERROR_STATUS_CODES.get(error.code, 400)
    return JSONResponse({"code": error.code, "message": error.message}, status_code=status)


def _extract_bearer_token(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if len(auth) >= 7 and auth[:7].lower() == "bearer ":
        return auth[7:].strip()
    return ""


async def _parse_json_dict(request: Request, *, allow_empty: bool = False) -> dict[str, Any]:
    raw = await request.body()
    if not raw.strip():
        if allow_empty:
            return {}
        raise HeraldError("invalid_input", "Request body must be a JSON object")
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise HeraldError("invalid_input", f"Malformed JSON body: {exc}") from exc
    if not isinstance(parsed, dict):
        raise HeraldError("invalid_input", "Request body must be a JSON object")
    return parsed


def _authorize_run(request: Request, engine: HeraldEngine) -> tuple[RunContext | None, JSONResponse | None]:
    if not _local(request):
        return None, _forbidden_response()
    run_id = request.path_params["run_id"]
    token = _extract_bearer_token(request)
    try:
        return engine.verify_run_token(run_id, token), None
    except HeraldError as exc:
        return None, _error_response(exc)


def _mcp_run_context(protocol: Server, engine: HeraldEngine) -> RunContext | None:
    """Return the run a /mcp call's bearer token belongs to.

    None means an operator call (no Authorization Bearer header at all). A bearer that is not a live run
    token is refused with `unauthorized`, never treated as an operator call.
    """
    try:
        request = protocol.request_context.request
    except LookupError:
        return None
    if not isinstance(request, Request):
        return None
    scheme = request.headers.get("authorization", "").split(None, 1)[:1]
    if [part.lower() for part in scheme] != ["bearer"]:
        return None
    run_ctx = engine.find_run_token(_extract_bearer_token(request))
    if run_ctx is None:
        raise HeraldError("unauthorized", "Invalid or expired run token")
    return run_ctx


def create_app(engine: HeraldEngine) -> Starlette:
    """Create the Starlette app serving `/mcp`, `/health`, and `/internal/*` endpoints."""
    protocol = Server("battuta-herald")

    @protocol.list_tools()
    async def list_tools() -> list[types.Tool]:
        return tools.TOOLS

    @protocol.call_tool(validate_input=False)
    async def call_tool(name: str, arguments: dict[str, Any] | None) -> types.CallToolResult:
        try:
            content = await tools.dispatch(
                name, arguments or {}, engine=engine, run_ctx=_mcp_run_context(protocol, engine)
            )
            return types.CallToolResult(content=content)
        except HeraldError as error:
            body = {"code": error.code, "message": error.message}
        except Exception as exc:
            body = {"code": "internal_error", "message": f"herald service failed: {type(exc).__name__}"}
        return types.CallToolResult(
            isError=True,
            content=[types.TextContent(type="text", text=json.dumps(body))],
        )

    manager = StreamableHTTPSessionManager(
        app=protocol,
        json_response=False,
        security_settings=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[
                "127.0.0.1:*",
                "localhost:*",
                "[::1]:*",
                "127.0.0.1",
                "localhost",
                "[::1]",
            ],
            allowed_origins=[],
        ),
    )

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        await engine.start()
        try:
            async with manager.run():
                yield
        finally:
            try:
                await engine.stop()
            finally:
                await engine.store.close()

    async def health(request: Request) -> JSONResponse:
        if not _local(request):
            return _forbidden_response()
        return JSONResponse({"status": "ok"})

    async def run_decide(request: Request) -> JSONResponse:
        _, err = _authorize_run(request, engine)
        if err is not None:
            return err
        try:
            payload = await _parse_json_dict(request)
            fields: dict[str, str] = {}
            for name in ("question", "true_when", "false_when"):
                value = payload.get(name)
                if not isinstance(value, str) or not value.strip():
                    raise HeraldError("invalid_input", f"{name} must be a non-empty string")
                fields[name] = value
            decision = await engine.decision.decide(
                fields["question"],
                true_when=fields["true_when"],
                false_when=fields["false_when"],
                data=payload.get("data"),
            )
            return JSONResponse(decision.model_dump(mode="json"))
        except HeraldError as exc:
            return _error_response(exc)

    async def run_assess(request: Request) -> JSONResponse:
        _, err = _authorize_run(request, engine)
        if err is not None:
            return err
        try:
            if engine.assessment is None:
                raise HeraldError("assessment_unavailable", "Assessment client is not configured")
            payload = await _parse_json_dict(request)
            prompt = payload.get("prompt")
            schema = payload.get("schema")
            if not isinstance(prompt, str) or not prompt.strip():
                raise HeraldError("invalid_input", "prompt must be a non-empty string")
            if schema is not None and not isinstance(schema, dict):
                raise HeraldError("invalid_input", "schema must be a JSON object or null")
            text = await engine.assessment.assess(prompt, schema=schema, data=payload.get("data"))
            return JSONResponse({"text": text})
        except HeraldError as exc:
            return _error_response(exc)

    async def run_state(request: Request) -> JSONResponse:
        run_ctx, err = _authorize_run(request, engine)
        if err is not None:
            return err
        assert run_ctx is not None
        key = request.path_params["key"]
        try:
            if request.method == "GET":
                value = await engine.store.state_get(run_ctx.job_id, key, default=_MISSING)
                if value is _MISSING:
                    return JSONResponse({"found": False}, status_code=404)
                return JSONResponse({"found": True, "value": value})

            if request.method == "PUT":
                payload = await _parse_json_dict(request)
                if "value" not in payload:
                    raise HeraldError("invalid_input", "PUT state payload requires a 'value' key")
                await engine.store.state_set(
                    run_ctx.job_id,
                    key,
                    payload["value"],
                    now_utc=engine._now(),
                )
                return JSONResponse({"ok": True})

            deleted = await engine.store.state_delete(run_ctx.job_id, key)
            return JSONResponse({"deleted": deleted})
        except HeraldError as exc:
            return _error_response(exc)

    async def run_job_output(request: Request) -> JSONResponse:
        run_ctx, err = _authorize_run(request, engine)
        if err is not None:
            return err
        assert run_ctx is not None
        job_id = request.path_params["job_id"]
        try:
            own_job = await engine.store.get_job(run_ctx.job_id)
            allowed = own_job.params.get("read_job_id") if own_job is not None else None
            if not isinstance(allowed, str) or not allowed or allowed != job_id:
                raise HeraldError("job_output_forbidden", "This job may not read that job's output")
            runs = await engine.store.list_runs(job_id=job_id, status="succeeded", limit=1)
            if not runs:
                raise HeraldError("job_output_not_found", f"Job {job_id!r} has no succeeded run")
            run = runs[0]
            return JSONResponse(
                {
                    "job_id": run.job_id,
                    "run_id": run.id,
                    "finished_at": run.finished_at.isoformat() if run.finished_at else None,
                    "message": run.message,
                    "data": run.data,
                }
            )
        except HeraldError as exc:
            return _error_response(exc)

    async def run_schedule(request: Request) -> JSONResponse:
        run_ctx, err = _authorize_run(request, engine)
        if err is not None:
            return err
        assert run_ctx is not None
        try:
            payload = await _parse_json_dict(request)
            payload.setdefault("target_role", run_ctx.target_role)
            child_params = payload.get("params")
            if isinstance(child_params, dict) and "read_job_id" in child_params:
                raise HeraldError(
                    "job_output_forbidden",
                    "read_job_id is operator-configured and cannot be set by a scheduled job",
                )
            try:
                req = JobCreate.model_validate(payload)
            except ValidationError as exc:
                raise HeraldError("invalid_input", str(exc)) from exc
            drill = engine.drills.get_drill(req.drill_id)
            if drill is None:
                raise HeraldError("drill_not_found", f"Drill {req.drill_id!r} not found")
            if drill.status != "ready":
                raise HeraldError(
                    "drill_not_ready",
                    f"Drill {req.drill_id!r} is not ready (status={drill.status})",
                )
            req = tools.with_drill_default_enabled(req, payload, drill)
            if req.timeout_seconds > engine.settings.max_timeout_seconds:
                raise HeraldError(
                    "invalid_timeout",
                    f"timeout_seconds must be in 5..{engine.settings.max_timeout_seconds}",
                )
            job, action = await engine.store.create_job(req, now_utc=engine._now())
            return JSONResponse({"action": action, **job.model_dump(mode="json")})
        except HeraldError as exc:
            return _error_response(exc)

    async def run_cancel(request: Request) -> JSONResponse:
        _, err = _authorize_run(request, engine)
        if err is not None:
            return err
        try:
            payload = await _parse_json_dict(request)
            job_id = payload.get("job_id")
            if not isinstance(job_id, str) or not job_id.strip():
                raise HeraldError("invalid_input", "job_id must be a non-empty string")
            job = await engine.store.cancel_job(job_id, now_utc=engine._now())
            return JSONResponse(job.model_dump(mode="json"))
        except HeraldError as exc:
            return _error_response(exc)

    async def drills_sync(request: Request) -> JSONResponse:
        if not _local(request):
            return _forbidden_response()
        try:
            payload = await _parse_json_dict(request, allow_empty=True)
            zip_raw = payload.get("zip_path")
            drill_id = payload.get("drill_id")
            if zip_raw is not None and not isinstance(zip_raw, str):
                raise HeraldError("invalid_input", "zip_path must be a string")
            if drill_id is not None and not isinstance(drill_id, str):
                raise HeraldError("invalid_input", "drill_id must be a string")
            synced = await engine.drills.sync_drills(
                zip_path=Path(zip_raw) if zip_raw else None,
                drill_id=drill_id,
            )
            return JSONResponse({"drills": [p.model_dump(mode="json") for p in synced]})
        except HeraldError as exc:
            return _error_response(exc)

    return Starlette(
        lifespan=lifespan,
        routes=[
            Route("/mcp", endpoint=StreamableHTTPASGIApp(manager)),
            Route("/health", endpoint=health, methods=["GET"]),
            Route("/internal/runs/{run_id}/decide", endpoint=run_decide, methods=["POST"]),
            Route("/internal/runs/{run_id}/assess", endpoint=run_assess, methods=["POST"]),
            Route(
                "/internal/runs/{run_id}/state/{key}",
                endpoint=run_state,
                methods=["GET", "PUT", "DELETE"],
            ),
            Route("/internal/runs/{run_id}/job-outputs/{job_id}", endpoint=run_job_output, methods=["GET"]),
            Route("/internal/runs/{run_id}/schedule", endpoint=run_schedule, methods=["POST"]),
            Route("/internal/runs/{run_id}/cancel", endpoint=run_cancel, methods=["POST"]),
            Route("/internal/drills/sync", endpoint=drills_sync, methods=["POST"]),
        ],
    )


def build_app(settings: Settings) -> Starlette:
    """Construct a `HeraldEngine` from `settings` and return its ASGI `Starlette` app."""
    store = HeraldStore(settings.db_path)
    drills = DrillRegistry(settings.drills_dir, uv_bin=settings.uv_bin)
    runner = SubprocessRunner(
        ProcessLockManager(settings.locks_dir), settings.drills_dir,
        spark_local_token=settings.spark_local_token, owner_timezone=settings.owner_timezone,
    )
    decision = DecisionClient(settings.llm_proxy_key)
    assessment = AssessmentClient(settings.llm_proxy_key, settings.assessment_model)
    mail = AgentMailClient(settings.supabase_url, settings.supabase_secret_key)
    engine = HeraldEngine(settings, store, drills, runner, decision, mail, assessment=assessment)
    return create_app(engine)
