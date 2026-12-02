"""Counts and instance identities must not select another bot's state."""

import pytest
import click
import os
from pathlib import Path
import shutil
import subprocess
from click.testing import CliRunner

from bot_setup import instances
from bot_setup.cli import main
from bot_setup.manifest import load_profile
from skill_fixtures import write_manifest


@pytest.mark.parametrize("kind,steps", [
    ("coder", ["worker-profile", "browser"]),
    ("researcher", ["worker-profile", "browser"]),
    ("influencer", ["worker-profile", "android"]),
])
def test_actual_worker_profiles(kind, steps):
    root = Path(__file__).resolve().parents[4]
    manifest = load_profile(root / f"bots/worker-{kind}/bot.toml", "worker")
    assert manifest.setup.steps == steps
    assert "prd" not in manifest.skills.include
    assert ("research" in manifest.skills.include) == (kind == "researcher")
    assert ("research" in (manifest.harness.skills if manifest.harness else [])) == (kind == "researcher")
    browser = any("pi-browser-use" in package for package in manifest.packages.pi)
    assert browser == ("browser" in steps) == ("browser-evidence" in manifest.skills.include)
    assert any("pi-droid" in package for package in manifest.packages.pi) == (kind == "influencer")


@pytest.mark.parametrize("values,expected", [
    ({}, []),
    ({"BATTUTA_WORKER_1_TYPE": "coder"}, ["worker-1"]),
    ({"BATTUTA_WORKER_10_TYPE": "coder", "BATTUTA_WORKER_2_TYPE": "coder"}, ["worker-2", "worker-10"]),
], ids=["none", "single", "numeric-order"])
def test_worker_names(tmp_path, values, expected):
    assert instances.worker_names(values, tmp_path / ".env") == expected


@pytest.mark.parametrize("key,value", [
    ("BATTUTA_WORKER_0_TYPE", "coder"), ("BATTUTA_WORKER_01_TYPE", "coder"),
    ("BATTUTA_WORKER_١_TYPE", "coder"), ("BATTUTA_WORKER_X_TYPE", "secret-sentinel"),
    ("BATTUTA_WORKER_1_TYPE", ""), ("BATTUTA_WORKER_1_TYPE", " "),
], ids=["zero", "leading-zero", "unicode-digit", "non-numeric", "empty-type", "blank-type"])
def test_invalid_selections_do_not_expose_values(tmp_path, key, value):
    with pytest.raises(click.ClickException) as error:
        instances.worker_names({key: value}, tmp_path / ".env")
    assert "BATTUTA_WORKER" in str(error.value)
    assert "secret-sentinel" not in str(error.value)


@pytest.mark.parametrize("bot,role,profile", [("cos-bot", "cos", "cos-bot"), ("manager-bot", "manager", "manager-bot")], ids=["cos", "manager"])
def test_instance_paths(tmp_path, bot, role, profile):
    root, home = tmp_path / "release", tmp_path / "home"
    write_manifest(root / "bots" / profile, role, [])
    assert instances.instance_paths(root, home, bot) == (role, root / "bots" / profile, home / ".battuta/pi-bots" / bot)


@pytest.mark.parametrize("kind", ["coder", "researcher", "influencer"])
def test_worker_type_selects_profile_and_private_instance(tmp_path, kind):
    for name in ("coder", "researcher", "influencer"):
        write_manifest(tmp_path / f"bots/worker-{name}", "worker", [], name)
    values = {"BATTUTA_WORKER_2_TYPE": kind}
    assert instances.instance_paths(tmp_path, tmp_path / "home", "worker-2", values) == (
        "worker", tmp_path / f"bots/worker-{kind}", tmp_path / "home/.battuta/pi-bots/worker-2"
    )


@pytest.mark.parametrize("values", [None, {"BATTUTA_WORKER_2_TYPE": "../cos-bot"}], ids=["no-selection", "path-type"])
def test_worker_paths_need_a_known_type(tmp_path, values):
    write_manifest(tmp_path / "bots/worker-coder", "worker", [])
    with pytest.raises(click.ClickException):
        instances.instance_paths(tmp_path, tmp_path / "home", "worker-2", values)


@pytest.mark.parametrize("state,returncode", [("device\n", 0), ("offline\n", 0), ("", 1)], ids=["ready", "offline", "no-device"])
def test_mobile_device_preflight_requires_ready_device(monkeypatch, state, returncode):
    from types import SimpleNamespace

    monkeypatch.setattr(shutil, "which", lambda *args, **kwargs: "/bin/adb")
    seen = []
    def run(args, **kwargs):
        seen.append((args, kwargs["env"]))
        return SimpleNamespace(stdout=state, returncode=returncode)
    monkeypatch.setattr(subprocess, "run", run)
    env = {"ANDROID_SERIAL": "selected"}
    if state == "device\n" and returncode == 0:
        instances.validate_mobile_device(env)
    else:
        with pytest.raises(click.ClickException):
            instances.validate_mobile_device(env)
    assert seen == [(["/bin/adb", "get-state"], env)]


@pytest.mark.parametrize("bot", ["worker-0", "worker-01", "../cos-bot", "worker/1", "unknown"])
def test_invalid_instance(tmp_path, bot):
    with pytest.raises(click.ClickException):
        instances.instance_paths(tmp_path, tmp_path, bot)


@pytest.mark.parametrize("kind", ["coder", "general"])
def test_workers_cli(tmp_path, kind):
    profile = tmp_path / "bots/worker-coder"
    write_manifest(profile, "worker", [])
    env_file = tmp_path / ".env"
    env_file.write_text(f"BATTUTA_WORKER_1_TYPE=coder\nBATTUTA_WORKER_2_TYPE={kind}\n")
    result = CliRunner().invoke(main, ["workers", "--root", str(tmp_path), "--env-file", str(env_file)])
    if kind != "coder":
        assert result.exit_code != 0
        assert "worker-1\n" not in result.output
        return
    assert result.exit_code == 0, result.output
    assert result.output.splitlines() == ["worker-1", "worker-2"]


def test_instance_lock_excludes_duplicates_and_releases_on_close(tmp_path):
    first = instances.acquire_instance_lock(tmp_path / "worker-1")
    try:
        with pytest.raises(click.ClickException):
            instances.acquire_instance_lock(tmp_path / "worker-1")
        other = instances.acquire_instance_lock(tmp_path / "worker-2")
        os.close(other)
        assert os.get_inheritable(first)
    finally:
        os.close(first)
    os.close(instances.acquire_instance_lock(tmp_path / "worker-1"))


def test_instance_lock_refuses_symlink(tmp_path):
    pi = tmp_path / "worker-1/.pi"
    pi.mkdir(parents=True)
    (pi / "instance.lock").symlink_to(tmp_path / "other")
    with pytest.raises(click.ClickException):
        instances.acquire_instance_lock(pi.parent)


@pytest.mark.parametrize("kind", ["coder", "researcher", "influencer"])
def test_worker_environment_names_the_selected_type(tmp_path, kind):
    for name in ("coder", "researcher", "influencer"):
        write_manifest(tmp_path / f"bots/worker-{name}", "worker", [], name)
    values = {"BATTUTA_WORKER_1_TYPE": "coder", "BATTUTA_WORKER_2_TYPE": kind}
    assert instances.worker_environment(tmp_path, values, tmp_path / ".env", "worker-2") == {"BATTUTA_WORKER_TYPE": kind}


@pytest.mark.parametrize("values", [{}, {"BATTUTA_WORKER_1_TYPE": "general"}], ids=["unselected", "unknown-type"])
def test_worker_environment_refuses_without_a_known_type(tmp_path, values):
    write_manifest(tmp_path / "bots/worker-coder", "worker", [])
    with pytest.raises(click.ClickException):
        instances.worker_environment(tmp_path, values, tmp_path / ".env", "worker-1")
