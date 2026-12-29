"""Dependency setup is explicit, pinned and confined to installed profiles."""

import json
from pathlib import Path
from types import SimpleNamespace

import click
import pytest

from battuta_packaging import runtime


def test_install_is_frozen_and_install_local(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "validate_bundle", lambda root: {"node": "24.21.0", "packageManager": "pnpm@10.20.0", "deployment": "main", "packages": {"cos-bot": ["npm:example@1.2.3"], "manager-bot": [], "worker-coder": [], "worker-influencer": []}})
    calls = []
    def command(args, **kwargs):
        calls.append((args, kwargs))
        if args[-1] == "--version":
            return SimpleNamespace(stdout="v24.21.0\n" if str(args[0]).endswith("node") else "10.20.0\n")
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(runtime.subprocess, "run", command)
    monkeypatch.setattr(runtime.shutil, "which", lambda name, **kwargs: "/tools/" + name)
    monkeypatch.setattr(runtime, "pin_defuddle", lambda bot, **kwargs: calls.append((["pin", bot.name], {})))
    for profile in ("cos-bot", "manager-bot", "worker-coder", "worker-influencer"):
        pi = tmp_path / "bots" / profile / ".pi"
        pi.mkdir(parents=True)
        (pi / "settings.json").write_text("{}")
        (pi.parent / "bot.toml").touch()
    runtime.install_runtime(tmp_path, node=Path("/tools/node"))
    # One pin per profile, after that profile's installs and before the next profile.
    steps = [args[1] if args[0] == "pin" else args[-1] for args, _ in calls if args[0] == "pin" or "-l" in args]
    assert steps == ["npm:example@1.2.3", "cos-bot", "manager-bot", "worker-coder", "worker-influencer"]
    installs = [(args, options) for args, options in calls if "install" in args]
    assert any("--frozen-lockfile" in args and "--prod" in args for args, _ in installs)
    pi_args, options = next((args, opts) for args, opts in installs if "npm:example@1.2.3" in args)
    assert "-l" in pi_args
    assert options["env"]["PI_CODING_AGENT_DIR"] == str(tmp_path / "bots/cos-bot/.pi")
    assert json.loads((tmp_path / "bots/runtime.json").read_text())["node"] == "/tools/node"


def test_wrong_node_stops_before_install(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "validate_bundle", lambda root: {"node": "24.21.0"})
    monkeypatch.setattr(runtime.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="v22.0.0\n"))
    with pytest.raises(click.ClickException, match="Node"):
        runtime.install_runtime(tmp_path, node=Path("/tools/node"))
    assert not (tmp_path / "bots/runtime.json").exists()


def test_caravan_reader_installs_its_locked_production_dependencies_from_the_installed_root(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "validate_bundle", lambda root: {"node": "24.21.0", "packageManager": "pnpm@10.20.0", "deployment": "main", "packages": {}})
    calls = []
    def command(args, **kwargs):
        calls.append((args, kwargs))
        if args[-1] == "--version":
            return SimpleNamespace(stdout="v24.21.0\n" if str(args[0]).endswith("node") else "10.20.0\n")
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(runtime.subprocess, "run", command)
    monkeypatch.setattr(runtime.shutil, "which", lambda name, **kwargs: "/tools/" + name)
    (tmp_path / "bots").mkdir()
    runtime.install_runtime(tmp_path, node=Path("/tools/node"))
    caravan = [args for args, options in calls if options.get("cwd") == tmp_path / "battuta-caravan"]
    assert caravan == [["/tools/pnpm", "install", "--prod", "--frozen-lockfile"]]


def test_influencer_install_runs_no_caravan_dependency_install(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "validate_bundle", lambda root: {"node": "24.21.0", "packageManager": "pnpm@10.20.0", "deployment": "influencer", "packages": {}})
    calls = []
    def command(args, **kwargs):
        calls.append((args, kwargs))
        if args[-1] == "--version":
            return SimpleNamespace(stdout="v24.21.0\n" if str(args[0]).endswith("node") else "10.20.0\n")
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(runtime.subprocess, "run", command)
    monkeypatch.setattr(runtime.shutil, "which", lambda name, **kwargs: "/tools/" + name)
    (tmp_path / "bots").mkdir()
    runtime.install_runtime(tmp_path, node=Path("/tools/node"))
    assert not [args for args, options in calls if options.get("cwd") == tmp_path / "battuta-caravan"]
    assert json.loads((tmp_path / "bots/runtime.json").read_text())["node"] == "/tools/node"
