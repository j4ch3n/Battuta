from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from battuta_herald.sdk import HeraldCallbackError, HeraldContext

SRC = Path(__file__).resolve().parents[2] / "src" / "battuta_herald"


class _Resp:
    def __init__(self, status: int, payload: Any) -> None:
        self.status = status
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _Resp:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def _ctx(tmp_path: Path) -> HeraldContext:
    return HeraldContext(
        job_id="j-1",
        run_id="r-1",
        drill_id="d",
        drill_dir=tmp_path,
        dry_run=False,
        callback_url="http://127.0.0.1:8905",
        run_token="tok",
    )


async def test_read_job_output_issues_authorized_get_with_quoted_job_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[str, str, str]] = []
    output = {"job_id": "a/b", "run_id": "r-9", "finished_at": "t", "message": "m", "data": {"x": 1}}

    def fake_open(self: Any, req: urllib.request.Request, data: Any = None, timeout: Any = None) -> _Resp:
        seen.append((req.get_method(), req.full_url, req.get_header("Authorization") or ""))
        return _Resp(200, output)

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", fake_open)

    assert await _ctx(tmp_path).read_job_output("a/b") == output
    assert seen == [("GET", "http://127.0.0.1:8905/internal/runs/r-1/job-outputs/a%2Fb", "Bearer tok")]


async def test_read_job_output_surfaces_refusal_as_callback_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_open(self: Any, req: urllib.request.Request, data: Any = None, timeout: Any = None) -> _Resp:
        raise urllib.error.HTTPError(
            req.full_url, 403, "Forbidden", hdrs=None, fp=io.BytesIO(b'{"code":"job_output_forbidden","message":"no"}')  # type: ignore[arg-type]
        )

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", fake_open)

    with pytest.raises(HeraldCallbackError) as exc:
        await _ctx(tmp_path).read_job_output("other")
    assert (exc.value.status_code, exc.value.code) == (403, "job_output_forbidden")


def test_job_output_path_never_touches_database_directly() -> None:
    sdk_src = (SRC / "sdk.py").read_text(encoding="utf-8")
    assert "sqlite" not in sdk_src.lower() and "herald.db" not in sdk_src

    server_src = (SRC / "server.py").read_text(encoding="utf-8")
    start = server_src.index("async def run_job_output")
    handler = server_src[start : server_src.index("\n    async def ", start + 1)]
    assert "sqlite" not in handler.lower() and "herald.db" not in handler and "execute(" not in handler
