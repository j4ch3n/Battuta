from __future__ import annotations

import shutil
import stat
import sys
import tomllib
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from battuta_herald.config import HeraldError
from battuta_herald.drills import DrillInfo, DrillRegistry, validate_invoke_ast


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


async def test_sync_drill_rejects_zip_slip_traversal_atomically(tmp_path: Path) -> None:
    bad_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("good-drill/manifest.toml", 'kind = "prompt"\ndescription = "ok"\n')
        zf.writestr("good-drill/prompt.md", "hi")
        zf.writestr("../escape.py", "print('pwn')")

    drills_dir = tmp_path / "drills"
    reg = DrillRegistry(drills_dir, uv_bin="true")
    with pytest.raises(HeraldError) as exc:
        await reg.sync_drills(zip_path=bad_zip)
    assert exc.value.code == "invalid_zip"
    assert not (tmp_path / "escape.py").exists()
    assert not (drills_dir / "good-drill").exists()


@pytest.mark.parametrize(
    "bad_entry",
    [
        "/etc/passwd",
        "good/../../escape.py",
        "good\\..\\..\\escape.py",
    ],
)
async def test_sync_drill_rejects_absolute_and_nested_traversal(tmp_path: Path, bad_entry: str) -> None:
    bad_zip = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr(bad_entry, "bad")

    reg = DrillRegistry(tmp_path / "drills", uv_bin="true")
    with pytest.raises(HeraldError) as exc:
        await reg.sync_drills(zip_path=bad_zip)
    assert exc.value.code == "invalid_zip"


async def test_sync_drill_rejects_symlink_entry(tmp_path: Path) -> None:
    sym_zip = tmp_path / "symlink.zip"
    with zipfile.ZipFile(sym_zip, "w") as zf:
        info = zipfile.ZipInfo("nudge/prompt.md")
        info.create_system = 3  # Unix
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")

    reg = DrillRegistry(tmp_path / "drills", uv_bin="true")
    with pytest.raises(HeraldError) as exc:
        await reg.sync_drills(zip_path=sym_zip)
    assert exc.value.code == "invalid_zip"
    assert not (tmp_path / "drills" / "nudge").exists()


async def test_atomic_drill_update_and_hot_register_prompt_drill(tmp_path: Path) -> None:
    # Ensure uv is NOT invoked for prompt drills even if uv_bin points to a nonexistent binary.
    reg = DrillRegistry(tmp_path / "drills", uv_bin="/nonexistent/uv-binary")
    info = await reg.init_drill("nudge", "prompt", "Timed nudge", params_schema={"type": "object"})
    assert isinstance(info, DrillInfo)
    assert info.prompt_file is not None
    assert Path(info.prompt_file).exists()
    assert info.drill_file is None
    assert info.pyproject_file is None

    await reg.update_drill("nudge", prompt="Encourage owner before {{ event }}!")
    ready = await reg.prepare_drill("nudge")
    assert ready.status == "ready"
    assert ready.errors == []
    assert reg.render_prompt("nudge", {"event": "keynote"}) == "Encourage owner before keynote!"

    with pytest.raises(HeraldError) as exc:
        reg.render_prompt("nudge", {})
    assert exc.value.code == "prompt_render_error"

    # No leftover temporary files from atomic writes.
    assert [p.name for p in info.drill_dir.iterdir() if p.name.endswith(".tmp")] == []


async def test_atomic_update_preserves_existing_file_on_replace_failure(tmp_path: Path) -> None:
    reg = DrillRegistry(tmp_path / "drills", uv_bin="true")
    info = await reg.init_drill("pr-watch", "script", "Watch PR checks")
    original_code = "async def invoke(ctx, params):\n    return {'status': 'ok', 'notify': False}\n"
    await reg.update_drill("pr-watch", code=original_code)

    with patch("battuta_herald.drills.os.replace", side_effect=OSError("disk full")):
        with pytest.raises(OSError, match="disk full"):
            await reg.update_drill("pr-watch", code="broken")

    assert info.drill_file is not None
    assert info.drill_file.read_text(encoding="utf-8") == original_code
    assert [p.name for p in info.drill_dir.iterdir() if p.name.endswith(".tmp")] == []


async def test_script_lifecycle_with_uv_stub(tmp_path: Path) -> None:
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

    reg = DrillRegistry(tmp_path / "drills", uv_bin=str(uv_wrapper))
    info = await reg.init_drill(
        "email-watch",
        "script",
        "Watch emails",
        dependencies=["Jinja2>=3.1,<4"],
        params_schema={"account": "all"},
    )
    assert info.drill_file is not None and info.drill_file.exists()
    assert info.prompt_file is None
    assert (info.drill_dir / "templates").is_dir()

    pyproject_data = tomllib.loads(info.pyproject_file.read_text(encoding="utf-8"))
    assert pyproject_data["project"]["dependencies"] == ["Jinja2>=3.1,<4"]

    await reg.update_drill("email-watch", code="def invoke(ctx, params):\n    return {}\n")
    invalid = await reg.prepare_drill("email-watch")
    assert invalid.status == "invalid"
    assert any("async def invoke" in err for err in invalid.errors)

    await reg.update_drill(
        "email-watch",
        code="async def invoke(ctx, params):\n    return {'status': 'ok', 'notify': False}\n",
        description="Watch all email accounts",
    )
    ready = await reg.prepare_drill("email-watch")
    assert ready.status == "ready"
    assert ready.description == "Watch all email accounts"

    uv_calls = uv_log.read_text(encoding="utf-8").strip().splitlines()
    assert len(uv_calls) >= 3
    assert all(line.startswith("sync --project ") for line in uv_calls)


async def test_script_prompt_kind_is_rejected(tmp_path: Path) -> None:
    reg = DrillRegistry(tmp_path / "drills")
    with pytest.raises(HeraldError) as exc:
        await reg.init_drill("legacy", "script_prompt", "Old kind")
    assert exc.value.code == "invalid_drill_kind"


async def test_bad_template_fails_prepare(tmp_path: Path) -> None:
    fake_uv = tmp_path / "uv-ok"
    fake_uv.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_uv.chmod(0o755)
    reg = DrillRegistry(tmp_path / "drills", uv_bin=str(fake_uv))
    info = await reg.init_drill("notify-me", "script", "Notify")
    await reg.update_drill(
        "notify-me",
        code="async def invoke(ctx, params):\n    return {'status': 'ok', 'notify': False}\n",
    )
    (info.drill_dir / "templates" / "bad.j2").write_text("{% if %}", encoding="utf-8")
    prepared = await reg.prepare_drill("notify-me")
    assert prepared.status == "invalid"
    assert any("templates/bad.j2" in err for err in prepared.errors)


async def test_sync_drills_unpacks_zip_hot_registers_ignores_logs_and_prunes(tmp_path: Path) -> None:
    drills_dir = tmp_path / "drills"
    (drills_dir / "_logs").mkdir(parents=True)
    (drills_dir / "_logs" / "herald.log").write_text("daemon log", encoding="utf-8")

    bundle = tmp_path / "herald-drills.zip"
    with zipfile.ZipFile(bundle, "w") as zf:
        zf.writestr("timed-nudge/manifest.toml", 'kind = "prompt"\ndescription = "Nudge"\n')
        zf.writestr("timed-nudge/prompt.md", "Ping: {{ msg }}")
        zf.writestr("pr-watch/manifest.toml", 'kind = "script"\ndescription = "PRs"\n')
        zf.writestr(
            "pr-watch/pyproject.toml",
            '[project]\nname = "herald-drill-pr-watch"\nversion = "0.1.0"\nrequires-python = ">=3.12,<3.13"\ndependencies = []\n',
        )
        zf.writestr("pr-watch/drill.py", "async def invoke(ctx, params):\n    return {'notify': False}\n")

    reg = DrillRegistry(drills_dir, uv_bin="true")
    synced = await reg.sync_drills(zip_path=bundle)
    assert [p.drill_id for p in synced] == ["pr-watch", "timed-nudge"]
    assert all(p.status == "ready" for p in synced)
    assert reg.get_drill("timed-nudge") is not None
    assert reg.render_prompt("timed-nudge", {"msg": "standup"}) == "Ping: standup"
    assert [p.drill_id for p in reg.list_drills()] == ["pr-watch", "timed-nudge"]

    await reg.remove_drill("pr-watch")
    assert reg.get_drill("pr-watch") is None
    assert not (drills_dir / "pr-watch").exists()


def _bundle_with_timed_nudge_and_pr_watch(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("timed-nudge/manifest.toml", 'kind = "prompt"\ndescription = "Nudge"\n')
        zf.writestr("timed-nudge/prompt.md", "Ping: {{ msg }}")
        zf.writestr("pr-watch/manifest.toml", 'kind = "script"\ndescription = "PRs"\n')
        zf.writestr(
            "pr-watch/pyproject.toml",
            '[project]\nname = "herald-drill-pr-watch"\nversion = "0.1.0"\nrequires-python = ">=3.12,<3.13"\ndependencies = []\n',
        )
        zf.writestr("pr-watch/drill.py", "async def invoke(ctx, params):\n    return {'notify': False}\n")
    return path


async def test_sync_drills_preserve_existing_leaves_present_drill_untouched(tmp_path: Path) -> None:
    drills_dir = tmp_path / "drills"
    (drills_dir / "timed-nudge").mkdir(parents=True)
    (drills_dir / "timed-nudge" / "manifest.toml").write_text("host-customized", encoding="utf-8")
    bundle = _bundle_with_timed_nudge_and_pr_watch(tmp_path / "herald-drills.zip")

    reg = DrillRegistry(drills_dir, uv_bin="true")
    synced = await reg.sync_drills(zip_path=bundle, preserve_existing=True)

    assert [p.drill_id for p in synced] == ["pr-watch"]
    assert (drills_dir / "timed-nudge" / "manifest.toml").read_text(encoding="utf-8") == "host-customized"
    assert not (drills_dir / "timed-nudge" / "prompt.md").exists()
    assert reg.get_drill("timed-nudge") is None


async def test_sync_drills_preserve_existing_keeps_retired_and_custom_drills(tmp_path: Path) -> None:
    drills_dir = tmp_path / "drills"
    retired = drills_dir / "calendar-planner"
    retired.mkdir(parents=True)
    (retired / "manifest.toml").write_text("host-installed", encoding="utf-8")
    custom = drills_dir / "my-custom"
    custom.mkdir()
    (custom / "manifest.toml").write_text('kind = "prompt"\ndescription = "Mine"\n', encoding="utf-8")
    (custom / "prompt.md").write_text("Mine: {{ msg }}", encoding="utf-8")
    (drills_dir / "timed-nudge").mkdir()
    (drills_dir / "timed-nudge" / "manifest.toml").write_text("host-customized", encoding="utf-8")
    bundle = _bundle_with_timed_nudge_and_pr_watch(tmp_path / "herald-drills.zip")

    def snapshot() -> dict[str, bytes]:
        return {str(f.relative_to(drills_dir)): f.read_bytes() for f in sorted(drills_dir.rglob("*")) if f.is_file()}

    reg = DrillRegistry(drills_dir, uv_bin="true")
    # On-disk drills outside the archive are rescanned on every sync (existing behaviour, not changed here).
    synced = {p.drill_id: p for p in await reg.sync_drills(zip_path=bundle, preserve_existing=True)}

    assert "timed-nudge" not in synced  # present on host: preserved, not written or prepared
    assert synced["pr-watch"].status == "ready"  # absent on host: installed from the archive
    assert synced["my-custom"].status == "ready"
    assert (retired / "manifest.toml").read_bytes() == b"host-installed"
    assert (drills_dir / "timed-nudge" / "manifest.toml").read_bytes() == b"host-customized"
    assert not (drills_dir / "timed-nudge" / "prompt.md").exists()
    assert (custom / "prompt.md").read_bytes() == b"Mine: {{ msg }}"

    before = snapshot()
    again = {p.drill_id for p in await reg.sync_drills(zip_path=bundle, preserve_existing=True)}

    assert not {"pr-watch", "timed-nudge"} & again  # every archive drill now exists on host
    assert snapshot() == before


async def test_sync_drills_without_preserve_overwrites_present_drill(tmp_path: Path) -> None:
    drills_dir = tmp_path / "drills"
    (drills_dir / "timed-nudge").mkdir(parents=True)
    (drills_dir / "timed-nudge" / "manifest.toml").write_text("host-customized", encoding="utf-8")
    bundle = _bundle_with_timed_nudge_and_pr_watch(tmp_path / "herald-drills.zip")

    reg = DrillRegistry(drills_dir, uv_bin="true")
    synced = await reg.sync_drills(zip_path=bundle)

    assert [p.drill_id for p in synced] == ["pr-watch", "timed-nudge"]
    assert "host-customized" not in (drills_dir / "timed-nudge" / "manifest.toml").read_text(encoding="utf-8")


async def test_sync_drills_preserve_existing_still_rejects_unsafe_members(tmp_path: Path) -> None:
    drills_dir = tmp_path / "drills"
    (drills_dir / "timed-nudge").mkdir(parents=True)
    bundle = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(bundle, "w") as zf:
        zf.writestr("timed-nudge/../escape.txt", "x")

    reg = DrillRegistry(drills_dir, uv_bin="true")
    with pytest.raises(HeraldError):
        await reg.sync_drills(zip_path=bundle, preserve_existing=True)
    assert not (drills_dir / "escape.txt").exists()

    remaining = await reg.sync_drills()
    assert [p.drill_id for p in remaining] == ["timed-nudge"]


async def test_prepare_drill_records_uv_sync_failure_and_timeout(tmp_path: Path) -> None:
    slow_uv = tmp_path / "slow_uv"
    slow_uv.write_text(f"#!/bin/sh\nexec {sys.executable} -c 'import time; time.sleep(5)'\n", encoding="utf-8")
    slow_uv.chmod(0o755)

    reg = DrillRegistry(tmp_path / "drills", uv_bin="true", uv_timeout_seconds=0.1)
    await reg.init_drill("slow-drill", "script", "Slow sync")
    reg_slow = DrillRegistry(tmp_path / "drills", uv_bin=str(slow_uv), uv_timeout_seconds=0.1)
    timed_out = await reg_slow.prepare_drill("slow-drill")
    assert timed_out.status == "invalid"
    assert any("timed out" in err.lower() for err in timed_out.errors)

    reg_missing = DrillRegistry(tmp_path / "drills", uv_bin="/nonexistent/uv")
    missing = await reg_missing.prepare_drill("slow-drill")
    assert missing.status == "invalid"
    assert len(missing.errors) >= 1


async def test_validation_and_error_cases(tmp_path: Path) -> None:
    reg = DrillRegistry(tmp_path / "drills", uv_bin="true")
    with pytest.raises(HeraldError) as exc:
        await reg.init_drill("Bad_ID", "prompt", "Invalid")
    assert exc.value.code == "invalid_drill_id"

    await reg.init_drill("nudge", "prompt", "Nudge")
    with pytest.raises(HeraldError) as dup:
        await reg.init_drill("nudge", "prompt", "Dup")
    assert dup.value.code == "drill_exists"

    with pytest.raises(HeraldError) as mismatch:
        await reg.update_drill("nudge", code="async def invoke(ctx, params): return {}")
    assert mismatch.value.code == "invalid_drill_update"

    with pytest.raises(HeraldError) as missing:
        await reg.prepare_drill("does-not-exist")
    assert missing.value.code == "drill_not_found"


async def test_init_cleanup_on_uv_failure_and_fresh_prompt_read(tmp_path: Path) -> None:
    bad_reg = DrillRegistry(tmp_path / "drills", uv_bin="/nonexistent/uv")
    with pytest.raises(HeraldError) as exc:
        await bad_reg.init_drill("retry-me", "script", "Script")
    assert exc.value.code == "uv_sync_failed"
    assert not (tmp_path / "drills" / "retry-me").exists()

    good_reg = DrillRegistry(tmp_path / "drills", uv_bin="true")
    await good_reg.init_drill("retry-me", "script", "Script")
    ready = await good_reg.sync_drills(drill_id="retry-me")
    assert len(ready) == 1 and ready[0].status == "ready"

    await good_reg.init_drill("fresh-prompt", "prompt", "Fresh")
    await good_reg.update_drill("fresh-prompt", prompt="Hello {{ target }}")
    await good_reg.prepare_drill("fresh-prompt")
    assert good_reg.render_prompt("fresh-prompt", {"self": "ignored", "target": "world"}) == "Hello world"

    # Direct file edit on disk takes effect immediately without re-preparing.
    prompt_path = tmp_path / "drills" / "fresh-prompt" / "prompt.md"
    prompt_path.write_text("Updated {{ target }}!", encoding="utf-8")
    assert good_reg.render_prompt("fresh-prompt", {"target": "earth"}) == "Updated earth!"


async def test_manifest_round_trips_emoji_and_single_sync_prunes_deleted(tmp_path: Path) -> None:
    reg = DrillRegistry(tmp_path / "drills", uv_bin="true")
    desc = "Timed nudge 🔔🚀"
    await reg.init_drill(
        "emoji-nudge",
        "prompt",
        desc,
        params_schema={"🔔": {"default": "🚀"}},
    )
    prepared = await reg.prepare_drill("emoji-nudge")
    assert prepared.status == "ready"
    assert prepared.description == desc
    parsed = tomllib.loads(prepared.manifest_file.read_text(encoding="utf-8"))
    assert parsed["description"] == desc
    assert parsed["params_schema"] == {"🔔": {"default": "🚀"}}

    shutil.rmtree(prepared.drill_dir)
    with pytest.raises(HeraldError) as exc:
        await reg.sync_drills(drill_id="emoji-nudge")
    assert exc.value.code == "drill_not_found"
    assert reg.get_drill("emoji-nudge") is None
