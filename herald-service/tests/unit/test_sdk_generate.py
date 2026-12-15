"""`ctx.generate` in the drill SDK: schema normalisation, prompt limits and in-process validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest
from pydantic import BaseModel, Field

from battuta_herald.sdk import HeraldCallbackError, HeraldContext, HeraldOutputError

_UNENFORCED = {"minLength", "maxLength", "minItems", "maxItems", "minimum", "maximum"}


class Inner(BaseModel):
    code: str = Field(min_length=2, max_length=5)


class Item(BaseModel):
    index: int = Field(ge=1, le=200)
    angle: str = Field(max_length=40)
    note: Optional[str] = Field(default=None, max_length=10)
    inner: Inner


class Batch(BaseModel):
    items: list[Item] = Field(max_length=3)


class Recursive(BaseModel):
    child: Optional["Recursive"] = None


def _ctx(tmp_path: Path, response: Any) -> tuple[HeraldContext, list[dict[str, Any]]]:
    ctx = HeraldContext(
        job_id="j-1",
        run_id="r-1",
        drill_id="d",
        drill_dir=tmp_path,
        dry_run=False,
        callback_url="http://127.0.0.1:8905",
        run_token="tok",
    )
    sent: list[dict[str, Any]] = []

    async def fake_request(method: str, path: str, payload: Any = None, *, allow_404: bool = False) -> tuple[int, Any]:
        sent.append({"method": method, "path": path, "payload": payload})
        return 200, response

    ctx._client.request = fake_request  # type: ignore[method-assign]
    return ctx, sent


def _keys(node: Any) -> set[str]:
    if isinstance(node, dict):
        return set(node) | {k for v in node.values() for k in _keys(v)}
    if isinstance(node, list):
        return {k for v in node for k in _keys(v)}
    return set()


async def test_text_mode_posts_prompt_without_schema(tmp_path: Path) -> None:
    ctx, sent = _ctx(tmp_path, {"text": "Hello"})
    assert await ctx.generate("Say hi", data={"x": 1}) == "Hello"
    assert sent[0]["path"].endswith("/assess")
    assert sent[0]["payload"] == {"prompt": "Say hi", "schema": None, "data": {"x": 1}}


async def test_model_mode_sends_wire_schema_without_unenforced_keywords(tmp_path: Path) -> None:
    ctx, sent = _ctx(tmp_path, {"text": "{}"})
    with pytest.raises(HeraldOutputError):
        await ctx.generate("Triage", model=Batch)
    schema = sent[0]["payload"]["schema"]
    assert schema["type"] == "object"
    assert not (_keys(schema) & _UNENFORCED)
    assert "$defs" not in schema and "$ref" not in _keys(schema)


async def test_model_mode_states_limits_in_prompt(tmp_path: Path) -> None:
    ctx, sent = _ctx(tmp_path, {"text": "{}"})
    with pytest.raises(HeraldOutputError):
        await ctx.generate("Triage", model=Batch)
    prompt = sent[0]["payload"]["prompt"]
    assert prompt.startswith("Triage")
    assert "items[].angle" in prompt and "40" in prompt
    assert "items[].index" in prompt and "200" in prompt
    assert "items: " in prompt and "3" in prompt


async def test_valid_output_is_returned_as_validated_instance(tmp_path: Path) -> None:
    body = {"items": [{"index": 1, "angle": "short", "note": None, "inner": {"code": "ab"}}]}
    ctx, _ = _ctx(tmp_path, {"text": json.dumps(body)})
    result = await ctx.generate("Triage", model=Batch)
    assert isinstance(result, Batch)
    assert result.items[0].angle == "short"


@pytest.mark.parametrize(
    "text",
    [
        json.dumps({"items": [{"index": 1, "angle": "x" * 41, "inner": {"code": "ab"}}]}),
        json.dumps({"items": [{"index": 201, "angle": "ok", "inner": {"code": "ab"}}]}),
        json.dumps({"items": [{"index": 1, "angle": "ok", "note": "n" * 11, "inner": {"code": "ab"}}]}),
        json.dumps({"items": [{"index": 1, "angle": "ok", "inner": {"code": "a"}}]}),
        json.dumps({"items": [{"index": 1, "angle": "ok", "inner": {"code": "ab"}}] * 4}),
        "Here is the JSON: " + json.dumps({"items": []}),
        json.dumps({"items": "nope"}),
        "",
    ],
)
async def test_output_outside_limits_or_not_json_raises_a_validation_error(tmp_path: Path, text: str) -> None:
    ctx, _ = _ctx(tmp_path, {"text": text})
    with pytest.raises(HeraldOutputError) as exc:
        await ctx.generate("Triage", model=Batch)
    assert exc.value.code == "assessment_invalid_output"


async def test_missing_text_in_response_is_a_callback_error(tmp_path: Path) -> None:
    ctx, _ = _ctx(tmp_path, {"no_text": True})
    with pytest.raises(HeraldCallbackError):
        await ctx.generate("Say hi")


async def test_non_pydantic_model_is_rejected_before_any_request(tmp_path: Path) -> None:
    ctx, sent = _ctx(tmp_path, {"text": "{}"})
    with pytest.raises(TypeError):
        await ctx.generate("p", model={"type": "object"})
    assert sent == []


async def test_recursive_model_is_rejected_before_any_request(tmp_path: Path) -> None:
    ctx, sent = _ctx(tmp_path, {"text": "{}"})
    with pytest.raises(ValueError):
        await ctx.generate("p", model=Recursive)
    assert sent == []
