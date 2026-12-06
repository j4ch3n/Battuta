from __future__ import annotations

import os
import shutil
import stat
import sys
import tomllib
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from battuta_herald.config import HeraldError
from battuta_herald.plugins import PluginInfo, PluginRegistry, validate_invoke_ast


@pytest.mark.parametrize(
    "source",
    [
        "async def invoke(ctx, params):\n    return {'notify': False}\n",
        "async def invoke(ctx, /, params):\n    return {'notify': True}\n",
        "async def invoke(ctx, params=None, *, debug=False):\n    return {}\n",
    ],
)
def test_ast_validator_accepts_valid_two_arg_async_invoke(source: str) -> None:
    assert validate_invoke_ast(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "def invoke(ctx, params):\n    return {}\n",
        "async def invoke():\n    return {}\n",
        "async def invoke(ctx):\n    return {}\n",
        "async def invoke(ctx, params, extra):\n    return {}\n",
        "async def invoke(ctx, params, *, required_kw):\n    return {}\n",
        "class Helper:\n    async def invoke(ctx, params):\n        return {}\n",
        "async def other(ctx, params):\n    return {}\n",
        "async def invoke(ctx, params):\n    return {}\ndef invoke(ctx, params):\n    return {}\n",
        "async def invoke(ctx, params:\n    return {}\n",
    ],
)
def test_ast_validator_rejects_invalid_signatures(source: str) -> None:
    errors = validate_invoke_ast(source)
    assert len(errors) >= 1


async def test_sync_plugin_rejects_zip_slip_traversal_atomically(tmp_path: Path) -> None:
    bad_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("good-plugin/manifest.toml", 'kind = "prompt"\ndescription = "ok"\n')
        zf.writestr("good-plugin/prompt.md", "hi")
        zf.writestr("../escape.py", "print('pwn')")

    plugins_dir = tmp_path / "plugins"
    reg = PluginRegistry(plugins_dir, uv_bin="true")
    with pytest.raises(HeraldError) as exc:
        await reg.sync_plugins(zip_path=bad_zip)
    assert exc.value.code == "invalid_zip"
    assert not (tmp_path / "escape.py").exists()
    assert not (plugins_dir / "good-plugin").exists()


@pytest.mark.parametrize(
    "bad_entry",
    [
        "/etc/passwd",
        "good/../../escape.py",
        "good\\..\\..\\escape.py",
    ],
)
async def test_sync_plugin_rejects_absolute_and_nested_traversal(tmp_path: Path, bad_entry: str) -> None:
    bad_zip = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr(bad_entry, "bad")

    reg = PluginRegistry(tmp_path / "plugins", uv_bin="true")
    with pytest.raises(HeraldError) as exc:
        await reg.sync_plugins(zip_path=bad_zip)
    assert exc.value.code == "invalid_zip"


async def test_sync_plugin_rejects_symlink_entry(tmp_path: Path) -> None:
    sym_zip = tmp_path / "symlink.zip"
    with zipfile.ZipFile(sym_zip, "w") as zf:
        info = zipfile.ZipInfo("nudge/prompt.md")
        info.create_system = 3  # Unix
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")

    reg = PluginRegistry(tmp_path / "plugins", uv_bin="true")
    with pytest.raises(HeraldError) as exc:
        await reg.sync_plugins(zip_path=sym_zip)
    assert exc.value.code == "invalid_zip"
    assert not (tmp_path / "plugins" / "nudge").exists()


async def test_atomic_plugin_update_and_hot_register_prompt_plugin(tmp_path: Path) -> None:
    # Ensure uv is NOT invoked for prompt plugins even if uv_bin points to a nonexistent binary.
    reg = PluginRegistry(tmp_path / "plugins", uv_bin="/nonexistent/uv-binary")
    info = await reg.init_plugin("nudge", "prompt", "Timed nudge", params_schema={"type": "object"})
    assert isinstance(info, PluginInfo)
    assert info.prompt_file is not None
    assert Path(info.prompt_file).exists()
    assert info.plugin_file is None
    assert info.pyproject_file is None

    await reg.update_plugin("nudge", prompt="Encourage owner before {{ event }}!")
    ready = await reg.prepare_plugin("nudge")
    assert ready.status == "ready"
    assert ready.errors == []
    assert reg.render_prompt("nudge", {"event": "keynote"}) == "Encourage owner before keynote!"

    with pytest.raises(HeraldError) as exc:
        reg.render_prompt("nudge", {})
    assert exc.value.code == "prompt_render_error"

    # No leftover temporary files from atomic writes.
    assert [p.name for p in info.plugin_dir.iterdir() if p.name.endswith(".tmp")] == []


async def test_atomic_update_preserves_existing_file_on_replace_failure(tmp_path: Path) -> None:
    reg = PluginRegistry(tmp_path / "plugins", uv_bin="true")
    info = await reg.init_plugin("pr-watch", "script", "Watch PR checks")
    original_code = "async def invoke(ctx, params):\n    return {'status': 'ok', 'notify': False}\n"
    await reg.update_plugin("pr-watch", code=original_code)

    with patch("battuta_herald.plugins.os.replace", side_effect=OSError("disk full")):
        with pytest.raises(OSError, match="disk full"):
            await reg.update_plugin("pr-watch", code="broken")

    assert info.plugin_file is not None
    assert info.plugin_file.read_text(encoding="utf-8") == original_code
    assert [p.name for p in info.plugin_dir.iterdir() if p.name.endswith(".tmp")] == []


async def test_script_and_script_prompt_lifecycle_with_uv_stub(tmp_path: Path) -> None:
    uv_log = tmp_path / "uv_calls.txt"
    fake_uv = tmp_path / "fake_uv.py"
    fake_uv.write_text(
        "import sys\n"
        f"with open({str(uv_log)!r}, 'a', encoding='utf-8') as f:\n"
        "    f.write(' '.join(sys.argv[1:]) + '\\n')\n",
        encoding="utf-8",
    )
    uv_wrapper = tmp_path / "uv-stub"
    uv_wrapper.write_text(f"#!/bin/sh\nexec {sys.executable} {fake_uv} \"$@\"\n", encoding="utf-8")
    uv_wrapper.chmod(0o755)

    reg = PluginRegistry(tmp_path / "plugins", uv_bin=str(uv_wrapper))
    info = await reg.init_plugin(
        "email-watch",
        "script_prompt",
        "Watch emails",
        dependencies=["httpx>=0.27,<1"],
        params_schema={"account": "all"},
    )
    assert info.plugin_file is not None and info.plugin_file.exists()
    assert info.prompt_file is not None and info.prompt_file.exists()
    assert info.pyproject_file is not None and info.pyproject_file.exists()

    pyproject_data = tomllib.loads(info.pyproject_file.read_text(encoding="utf-8"))
    assert pyproject_data["project"]["dependencies"] == ["httpx>=0.27,<1"]

    # Bad AST marks plugin invalid with diagnostics on prepare_plugin.
    await reg.update_plugin("email-watch", code="def invoke(ctx, params):\n    return {}\n")
    invalid = await reg.prepare_plugin("email-watch")
    assert invalid.status == "invalid"
    assert any("async def invoke" in err for err in invalid.errors)

    # Fixing code + updating prompt & dependencies marks ready.
    await reg.update_plugin(
        "email-watch",
        code="async def invoke(ctx, params):\n    return {'status': 'ok', 'data': {'count': 2}}\n",
        prompt="Emails: {{ data.count }}",
        dependencies=["httpx>=0.27,<1", "pydantic>=2,<3"],
        description="Watch all email accounts",
    )
    ready = await reg.prepare_plugin("email-watch")
    assert ready.status == "ready"
    assert ready.description == "Watch all email accounts"
    assert reg.render_prompt("email-watch", {"data": {"count": 2}}) == "Emails: 2"

    uv_calls = uv_log.read_text(encoding="utf-8").strip().splitlines()
    assert len(uv_calls) >= 3
    assert all(line.startswith("sync --project ") for line in uv_calls)


async def test_sync_plugins_unpacks_zip_hot_registers_ignores_logs_and_prunes(tmp_path: Path) -> None:
    plugins_dir = tmp_path / "plugins"
    (plugins_dir / "_logs").mkdir(parents=True)
    (plugins_dir / "_logs" / "herald.log").write_text("daemon log", encoding="utf-8")

    bundle = tmp_path / "herald-plugins.zip"
    with zipfile.ZipFile(bundle, "w") as zf:
        zf.writestr("timed-nudge/manifest.toml", 'kind = "prompt"\ndescription = "Nudge"\n')
        zf.writestr("timed-nudge/prompt.md", "Ping: {{ msg }}")
        zf.writestr("pr-watch/manifest.toml", 'kind = "script"\ndescription = "PRs"\n')
        zf.writestr(
            "pr-watch/pyproject.toml",
            '[project]\nname = "herald-plugin-pr-watch"\nversion = "0.1.0"\nrequires-python = ">=3.12,<3.13"\ndependencies = []\n',
        )
        zf.writestr("pr-watch/plugin.py", "async def invoke(ctx, params):\n    return {'notify': False}\n")

    reg = PluginRegistry(plugins_dir, uv_bin="true")
    synced = await reg.sync_plugins(zip_path=bundle)
    assert [p.plugin_id for p in synced] == ["pr-watch", "timed-nudge"]
    assert all(p.status == "ready" for p in synced)
    assert reg.get_plugin("timed-nudge") is not None
    assert reg.render_prompt("timed-nudge", {"msg": "standup"}) == "Ping: standup"
    assert [p.plugin_id for p in reg.list_plugins()] == ["pr-watch", "timed-nudge"]

    await reg.remove_plugin("pr-watch")
    assert reg.get_plugin("pr-watch") is None
    assert not (plugins_dir / "pr-watch").exists()

    remaining = await reg.sync_plugins()
    assert [p.plugin_id for p in remaining] == ["timed-nudge"]


async def test_prepare_plugin_records_uv_sync_failure_and_timeout(tmp_path: Path) -> None:
    slow_uv = tmp_path / "slow_uv"
    slow_uv.write_text(f"#!/bin/sh\nexec {sys.executable} -c 'import time; time.sleep(5)'\n", encoding="utf-8")
    slow_uv.chmod(0o755)

    reg = PluginRegistry(tmp_path / "plugins", uv_bin="true", uv_timeout_seconds=0.1)
    await reg.init_plugin("slow-plugin", "script", "Slow sync")
    reg_slow = PluginRegistry(tmp_path / "plugins", uv_bin=str(slow_uv), uv_timeout_seconds=0.1)
    timed_out = await reg_slow.prepare_plugin("slow-plugin")
    assert timed_out.status == "invalid"
    assert any("timed out" in err.lower() for err in timed_out.errors)

    reg_missing = PluginRegistry(tmp_path / "plugins", uv_bin="/nonexistent/uv")
    missing = await reg_missing.prepare_plugin("slow-plugin")
    assert missing.status == "invalid"
    assert len(missing.errors) >= 1


async def test_validation_and_error_cases(tmp_path: Path) -> None:
    reg = PluginRegistry(tmp_path / "plugins", uv_bin="true")
    with pytest.raises(HeraldError) as exc:
        await reg.init_plugin("Bad_ID", "prompt", "Invalid")
    assert exc.value.code == "invalid_plugin_id"

    await reg.init_plugin("nudge", "prompt", "Nudge")
    with pytest.raises(HeraldError) as dup:
        await reg.init_plugin("nudge", "prompt", "Dup")
    assert dup.value.code == "plugin_exists"

    with pytest.raises(HeraldError) as mismatch:
        await reg.update_plugin("nudge", code="async def invoke(ctx, params): return {}")
    assert mismatch.value.code == "invalid_plugin_update"

    with pytest.raises(HeraldError) as missing:
        await reg.prepare_plugin("does-not-exist")
    assert missing.value.code == "plugin_not_found"


async def test_init_cleanup_on_uv_failure_and_fresh_prompt_read(tmp_path: Path) -> None:
    bad_reg = PluginRegistry(tmp_path / "plugins", uv_bin="/nonexistent/uv")
    with pytest.raises(HeraldError) as exc:
        await bad_reg.init_plugin("retry-me", "script", "Script")
    assert exc.value.code == "uv_sync_failed"
    assert not (tmp_path / "plugins" / "retry-me").exists()

    good_reg = PluginRegistry(tmp_path / "plugins", uv_bin="true")
    await good_reg.init_plugin("retry-me", "script", "Script")
    ready = await good_reg.sync_plugins(plugin_id="retry-me")
    assert len(ready) == 1 and ready[0].status == "ready"

    await good_reg.init_plugin("fresh-prompt", "prompt", "Fresh")
    await good_reg.update_plugin("fresh-prompt", prompt="Hello {{ target }}")
    await good_reg.prepare_plugin("fresh-prompt")
    assert good_reg.render_prompt("fresh-prompt", {"self": "ignored", "target": "world"}) == "Hello world"

    # Direct file edit on disk takes effect immediately without re-preparing.
    prompt_path = tmp_path / "plugins" / "fresh-prompt" / "prompt.md"
    prompt_path.write_text("Updated {{ target }}!", encoding="utf-8")
    assert good_reg.render_prompt("fresh-prompt", {"target": "earth"}) == "Updated earth!"


async def test_manifest_round_trips_emoji_and_single_sync_prunes_deleted(tmp_path: Path) -> None:
    reg = PluginRegistry(tmp_path / "plugins", uv_bin="true")
    desc = "Timed nudge 🔔🚀"
    await reg.init_plugin(
        "emoji-nudge",
        "prompt",
        desc,
        params_schema={"🔔": {"default": "🚀"}},
    )
    prepared = await reg.prepare_plugin("emoji-nudge")
    assert prepared.status == "ready"
    assert prepared.description == desc
    parsed = tomllib.loads(prepared.manifest_file.read_text(encoding="utf-8"))
    assert parsed["description"] == desc
    assert parsed["params_schema"] == {"🔔": {"default": "🚀"}}

    shutil.rmtree(prepared.plugin_dir)
    with pytest.raises(HeraldError) as exc:
        await reg.sync_plugins(plugin_id="emoji-nudge")
    assert exc.value.code == "plugin_not_found"
    assert reg.get_plugin("emoji-nudge") is None
