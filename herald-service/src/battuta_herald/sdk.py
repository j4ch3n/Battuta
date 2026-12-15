"""Zero-dependency drill runtime SDK (`HeraldContext`) for Herald subprocesses."""

from __future__ import annotations

import asyncio
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class HeraldCallbackError(RuntimeError):
    """Error raised when a Herald localhost callback fails."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


@dataclass(frozen=True)
class DecisionResult:
    """Decision returned by `await ctx.decide(...)`."""

    notify: bool
    notify_probability: float


@dataclass(frozen=True)
class CmdResult:
    """Captured result returned by `await ctx.run_cmd(...)`."""

    returncode: int
    stdout: str
    stderr: str


class _CallbackClient:
    """Minimal stdlib HTTP+JSON client using `urllib.request` in `asyncio.to_thread`."""

    def __init__(self, base_url: str, run_token: str, timeout_seconds: float = 30.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._run_token = run_token
        self._timeout_seconds = timeout_seconds
        # Localhost callbacks must never route through host HTTP_PROXY / ALL_PROXY env vars.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _request_sync(
        self,
        method: str,
        path: str,
        payload: Any | None = None,
        *,
        allow_404: bool = False,
    ) -> tuple[int, Any]:
        url = f"{self._base_url}{path}"
        headers = {
            "Authorization": f"Bearer {self._run_token}",
            "Accept": "application/json",
        }
        data: bytes | None = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=self._timeout_seconds) as resp:
                raw = resp.read().decode("utf-8")
                parsed = json.loads(raw) if raw else {}
                return resp.status, parsed
        except urllib.error.HTTPError as exc:
            raw_err = exc.read().decode("utf-8", errors="replace")
            if allow_404 and exc.code == 404:
                return 404, None
            code = "callback_http_error"
            message = raw_err or str(exc)
            try:
                err_obj = json.loads(raw_err)
                if isinstance(err_obj, dict):
                    code = str(err_obj.get("error_code") or err_obj.get("code") or code)
                    message = str(err_obj.get("error_message") or err_obj.get("message") or err_obj.get("detail") or message)
            except ValueError:
                pass
            raise HeraldCallbackError(exc.code, code, message) from exc
        except urllib.error.URLError as exc:
            raise HeraldCallbackError(0, "callback_unreachable", f"Failed to reach Herald callback: {exc.reason}") from exc

    async def request(
        self,
        method: str,
        path: str,
        payload: Any | None = None,
        *,
        allow_404: bool = False,
    ) -> tuple[int, Any]:
        return await asyncio.to_thread(self._request_sync, method, path, payload, allow_404=allow_404)


class _StateClient:
    """Per-job persistent JSON state accessor backed by Herald's callback API."""

    def __init__(self, client: _CallbackClient, run_id: str) -> None:
        self._client = client
        self._run_id = urllib.parse.quote(run_id, safe="")

    def _key_path(self, key: str) -> str:
        encoded_key = urllib.parse.quote(key, safe="")
        return f"/internal/runs/{self._run_id}/state/{encoded_key}"

    async def get(self, key: str, default: Any = None) -> Any:
        """Fetch JSON state for `key`, returning `default` if absent."""
        status, data = await self._client.request("GET", self._key_path(key), allow_404=True)
        if status == 404 or data is None:
            return default
        if isinstance(data, dict):
            if "found" in data:
                return data.get("value") if data["found"] else default
            if "value" in data:
                return data["value"]
        return data

    async def set(self, key: str, value: Any) -> None:
        """Persist JSON-serializable `value` for `key`."""
        await self._client.request("PUT", self._key_path(key), {"value": value})

    async def delete(self, key: str) -> bool:
        """Delete `key`, returning whether a value existed."""
        status, data = await self._client.request("DELETE", self._key_path(key), allow_404=True)
        if status == 404:
            return False
        if isinstance(data, dict) and "deleted" in data:
            return bool(data["deleted"])
        return True


class HeraldOutputError(ValueError):
    """Model output did not validate against the pydantic model passed to `ctx.generate`."""

    code = "assessment_invalid_output"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


# Pydantic keywords the API does not enforce: they are removed from the wire schema and stated in the prompt instead.
_LIMIT_PHRASES = {
    "minLength": "min length",
    "maxLength": "max length",
    "minItems": "min items",
    "maxItems": "max items",
    "minimum": "minimum",
    "maximum": "maximum",
    "exclusiveMinimum": "greater than",
    "exclusiveMaximum": "less than",
}


def _model_schema(model: Any) -> tuple[dict[str, Any], list[str]]:
    """Return a self-contained wire schema for a pydantic model class, plus prompt lines for its limits."""
    if not isinstance(model, type) or not hasattr(model, "model_json_schema") or not hasattr(model, "model_validate_json"):
        raise TypeError("ctx.generate model must be a pydantic BaseModel class")
    raw = model.model_json_schema()
    defs = raw.get("$defs", {})
    limits: dict[str, list[str]] = {}

    def where(path: str) -> str:
        return path or "value"

    def walk(node: Any, path: str, stack: tuple[str, ...]) -> Any:
        if isinstance(node, list):
            return [walk(item, path, stack) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            name = str(node["$ref"]).rsplit("/", 1)[-1]
            if name in stack or name not in defs:
                raise ValueError(f"ctx.generate model schema cannot resolve or recurse into {name!r}")
            merged = {**defs[name], **{k: v for k, v in node.items() if k != "$ref"}}
            return walk(merged, path, (*stack, name))
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key == "$defs":
                continue
            if key in _LIMIT_PHRASES:
                limits.setdefault(where(path), []).append(f"{_LIMIT_PHRASES[key]} {value}")
            elif key == "properties" and isinstance(value, dict):
                out[key] = {k: walk(v, f"{path}.{k}" if path else k, stack) for k, v in value.items()}
            elif key == "items" and isinstance(value, dict):
                out[key] = walk(value, f"{path}[]", stack)
            else:
                out[key] = walk(value, path, stack)
        return out

    schema = walk(raw, "", ())
    lines = [f"- {path}: {', '.join(phrases)}" for path, phrases in limits.items()]
    return schema, lines


def _prompt_with_limits(prompt: str, limit_lines: list[str]) -> str:
    if not limit_lines:
        return prompt
    return prompt + "\n\nOutput limits (every value must satisfy them):\n" + "\n".join(limit_lines)


def _validation_summary(exc: ValueError) -> str:
    """Field paths and messages only: pydantic's own text can echo the rejected input."""
    errors = getattr(exc, "errors", None)
    if not callable(errors):
        return "generated output did not match the model"
    return "; ".join(f"{'.'.join(str(p) for p in e['loc']) or 'value'}: {e['msg']}" for e in errors())


class HeraldContext:
    """Execution context passed as `ctx` to `async def invoke(ctx, params)`."""

    def __init__(
        self,
        *,
        job_id: str,
        run_id: str,
        drill_id: str,
        drill_dir: Path,
        dry_run: bool,
        callback_url: str,
        run_token: str,
        callback_timeout_seconds: float = 30.0,
    ) -> None:
        self._job_id = job_id
        self._run_id = run_id
        self._drill_id = drill_id
        self._drill_dir = Path(drill_dir)
        self._dry_run = bool(dry_run)
        self._client = _CallbackClient(callback_url, run_token, timeout_seconds=callback_timeout_seconds)
        self._state = _StateClient(self._client, run_id)

    @property
    def job_id(self) -> str:
        return self._job_id

    @property
    def run_id(self) -> str:
        return self._run_id

    @property
    def drill_id(self) -> str:
        return self._drill_id

    @property
    def drill_dir(self) -> Path:
        return self._drill_dir

    @property
    def dry_run(self) -> bool:
        return self._dry_run

    @property
    def state(self) -> _StateClient:
        return self._state

    async def decide(
        self,
        question: str,
        *,
        true_when: str,
        false_when: str,
        data: Any = None,
    ) -> DecisionResult:
        """Ask Herald's Gemini Decision API one yes/no question about `data`."""
        encoded_run = urllib.parse.quote(self._run_id, safe="")
        payload = {"question": question, "true_when": true_when, "false_when": false_when, "data": data}
        _, resp = await self._client.request("POST", f"/internal/runs/{encoded_run}/decide", payload)
        return DecisionResult(
            notify=bool(resp["notify"]),
            notify_probability=float(resp["notify_probability"]),
        )

    async def generate(self, prompt: str, *, model: Any = None, data: Any = None) -> Any:
        """Return the model's text, or with `model` (a pydantic BaseModel class) a validated instance of it.

        Length and range limits on `model` are stated in the prompt and enforced when the output is validated.
        """
        schema: dict[str, Any] | None = None
        if model is not None:
            schema, limit_lines = _model_schema(model)
            prompt = _prompt_with_limits(prompt, limit_lines)
        encoded_run = urllib.parse.quote(self._run_id, safe="")
        payload = {"prompt": prompt, "schema": schema, "data": data}
        _, resp = await self._client.request("POST", f"/internal/runs/{encoded_run}/assess", payload)
        text = resp.get("text") if isinstance(resp, dict) else None
        if not isinstance(text, str):
            raise HeraldCallbackError(200, "callback_invalid_response", "Generation response had no text")
        if model is None:
            return text
        try:
            return model.model_validate_json(text)
        except ValueError as exc:  # pydantic's ValidationError is a ValueError
            raise HeraldOutputError(_validation_summary(exc)) from None

    async def schedule(self, job: dict[str, Any]) -> dict[str, Any]:
        """Create or upsert a follow-up Herald job (defaults `target_role` to parent job)."""
        encoded_run = urllib.parse.quote(self._run_id, safe="")
        _, resp = await self._client.request("POST", f"/internal/runs/{encoded_run}/schedule", job)
        return dict(resp)

    async def cancel_job(self, job_id: str) -> dict[str, Any]:
        """Cancel a Herald job by `job_id`."""
        encoded_run = urllib.parse.quote(self._run_id, safe="")
        _, resp = await self._client.request(
            "POST",
            f"/internal/runs/{encoded_run}/cancel",
            {"job_id": job_id},
        )
        return dict(resp)

    async def read_job_output(self, job_id: str) -> dict[str, Any]:
        """Read the latest succeeded run output of the single job named in this job's operator-configured `read_job_id` param."""
        encoded_run = urllib.parse.quote(self._run_id, safe="")
        encoded_job = urllib.parse.quote(job_id, safe="")
        _, resp = await self._client.request("GET", f"/internal/runs/{encoded_run}/job-outputs/{encoded_job}")
        return dict(resp)

    async def run_cmd(
        self,
        cmd: list[str],
        *,
        timeout: float | None = None,
        env: dict[str, str] | None = None,
        cwd: str | Path | None = None,
    ) -> CmdResult:
        """Run a host CLI asynchronously and return captured stdout, stderr, and returncode."""
        merged_env = {**os.environ, **env} if env is not None else None
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=merged_env,
            cwd=str(cwd) if cwd is not None else None,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except BaseException:
            if proc.returncode is None:
                proc.kill()
                await proc.communicate()
            raise
        return CmdResult(
            returncode=proc.returncode if proc.returncode is not None else -1,
            stdout=stdout_b.decode("utf-8", errors="replace"),
            stderr=stderr_b.decode("utf-8", errors="replace"),
        )
