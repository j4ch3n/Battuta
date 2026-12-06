"""Lightweight subprocess entrypoint executing `async def invoke(ctx, params)`."""

from __future__ import annotations

import asyncio
import dataclasses
import importlib.util
import inspect
import json
import sys
import traceback
from pathlib import Path
from typing import Any

_SHIM_DIR = str(Path(__file__).resolve().parent)
if _SHIM_DIR not in sys.path:
    sys.path.insert(0, _SHIM_DIR)

import sdk  # noqa: E402


def _write_result(result_file: Path, payload: dict[str, Any]) -> None:
    result_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _coerce_result_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if hasattr(raw, "model_dump") and callable(raw.model_dump):
        dumped = raw.model_dump(mode="json")
        if isinstance(dumped, dict):
            return dumped
    if dataclasses.is_dataclass(raw) and not isinstance(raw, type):
        return dataclasses.asdict(raw)
    raise TypeError(f"invoke() must return a dict or InvokeResult, got {type(raw).__name__}")


def _load_plugin_module(plugin_file: Path) -> Any:
    spec = importlib.util.spec_from_file_location("herald_user_plugin", str(plugin_file))
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not create module spec for {plugin_file}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["herald_user_plugin"] = module
    spec.loader.exec_module(module)
    return module


def main() -> int:
    raw_input = sys.stdin.read()
    config = json.loads(raw_input)

    plugin_file = Path(config["plugin_file"])
    plugin_dir = Path(config["plugin_dir"])
    result_file = Path(config["result_file"])

    plugin_dir_str = str(plugin_dir)
    if plugin_dir_str not in sys.path:
        sys.path.insert(0, plugin_dir_str)

    ctx = sdk.HeraldContext(
        job_id=str(config["job_id"]),
        run_id=str(config["run_id"]),
        plugin_id=str(config["plugin_id"]),
        plugin_dir=plugin_dir,
        dry_run=bool(config["dry_run"]),
        callback_url=str(config["callback_url"]),
        run_token=str(config["run_token"]),
    )
    params = dict(config.get("params") or {})

    try:
        module = _load_plugin_module(plugin_file)
        invoke_fn = getattr(module, "invoke", None)
        if invoke_fn is None or not inspect.iscoroutinefunction(invoke_fn):
            raise TypeError("plugin.py must define 'async def invoke(ctx, params)'")
    except Exception as exc:
        tb = traceback.format_exc()
        print(tb, file=sys.stderr, flush=True)
        _write_result(
            result_file,
            {
                "ok": False,
                "error_code": "plugin_load_error",
                "error_message": f"{type(exc).__name__}: {exc}",
                "traceback": tb,
            },
        )
        return 1

    try:
        raw_result = asyncio.run(invoke_fn(ctx, params))
        result_dict = _coerce_result_dict(raw_result)
        _write_result(result_file, {"ok": True, "result": result_dict})
    except Exception as exc:
        tb = traceback.format_exc()
        print(tb, file=sys.stderr, flush=True)
        _write_result(
            result_file,
            {
                "ok": False,
                "error_code": "plugin_exception",
                "error_message": f"{type(exc).__name__}: {exc}",
                "traceback": tb,
            },
        )
        return 1

    sys.stdout.flush()
    sys.stderr.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
