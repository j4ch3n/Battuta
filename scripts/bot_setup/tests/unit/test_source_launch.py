"""Worker selection must apply before source launch or private provisioning."""

import json
import os
from pathlib import Path

import click
import pytest

from bot_setup.source_launch import run_source_worker
from bot_setup import source_launch
from bot_setup import configure
from skill_fixtures import unselected_worker_checkout, write_manifest, UNSELECTED


def test_source_setup_configures_each_selected_type_once(tmp_path, monkeypatch):
    for kind in ("coder", "researcher", "influencer"):
        write_manifest(tmp_path / f"bots/worker-{kind}", "worker", [], kind)
    env_file = tmp_path / ".env"
    env_file.write_text("BATTUTA_WORKER_1_TYPE=coder\nBATTUTA_WORKER_2_TYPE=coder\nBATTUTA_WORKER_3_TYPE=researcher\n")
    prepared = []
    monkeypatch.setattr(configure, "configure_worker", lambda root, **kwargs: prepared.append(kwargs["profile"]))
    configure.configure_source(tmp_path, role="worker", env_file=env_file)
    assert prepared == [tmp_path / "bots/worker-coder", tmp_path / "bots/worker-researcher"]


def test_unknown_type_names_valid_types(tmp_path):
    for kind in ("coder", "researcher", "influencer"):
        write_manifest(tmp_path / f"bots/worker-{kind}", "worker", [], kind)
    env_file = tmp_path / ".env"
    env_file.write_text("BATTUTA_WORKER_1_TYPE=general\n")
    with pytest.raises(click.ClickException, match="'general'.*coder, influencer, researcher"):
        configure.configure_source(tmp_path, role="worker", env_file=env_file)


@pytest.mark.parametrize("kind,browser,android", [("coder", True, False), ("researcher", True, False), ("influencer", False, True)])
def test_launch_checks_follow_selected_profile_steps(tmp_path, monkeypatch, kind, browser, android):
    root = tmp_path / "source"
    for name in ("coder", "researcher", "influencer"):
        write_manifest(root / f"bots/worker-{name}", "worker", [], name)
    cli = root / "assignment-worker/node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js"
    cli.parent.mkdir(parents=True)
    cli.touch()
    env_file = root / ".env"
    env_file.write_text(f"SUPABASE_URL=https://example.com\nSUPABASE_SECRET_KEY=fixture\nBATTUTA_WORKER_1_TYPE={kind}\n")
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    private = tmp_path / "home/.battuta/pi-bots/worker-1"
    selected, checks = [], []
    monkeypatch.setattr(source_launch, "worker_environment", lambda *args: {})
    monkeypatch.setattr(source_launch, "validate_mobile_device", lambda *args: checks.append("android"))
    monkeypatch.setattr(source_launch, "acquire_instance_lock", lambda *args: None)
    monkeypatch.setattr(source_launch, "prepare_launch_worker", lambda root, profile, *args, **kwargs: selected.append(profile))
    monkeypatch.setattr(source_launch, "assignment_environment", lambda *args: {})
    monkeypatch.setattr(source_launch, "validate_browser", lambda *args, **kwargs: checks.append("browser") or {})
    monkeypatch.setattr(os, "chdir", lambda path: selected.append(path))
    monkeypatch.setattr(os, "execve", lambda *args: None)
    # A prepared worker already holds the Claude catalog snapshot for its manifest model.
    (private / ".pi").mkdir(parents=True)
    (private / ".pi/models-store.json").write_text(json.dumps({"claude-directsdk": {"models": [{"id": "claude-haiku-5-5"}], "checkedAt": 1}}))
    run_source_worker(root, bot_dir=private, env_file=env_file, node=Path("/node"))
    assert selected == [root / f"bots/worker-{kind}"] * 2
    assert checks == ["android"] * android + ["browser"] * browser


@pytest.mark.parametrize("selection,worker", UNSELECTED)
def test_unselected_worker_stops_before_provisioning(tmp_path, monkeypatch, selection, worker):
    root, env_file = unselected_worker_checkout(tmp_path, selection)
    bot = tmp_path / "private" / worker
    monkeypatch.setattr(os, "execve", lambda *args: pytest.fail("Unselected worker executed"))
    with pytest.raises(click.ClickException, match="BATTUTA_WORKER"):
        run_source_worker(root, bot_dir=bot, env_file=env_file, node=Path("/node"))
    assert not bot.exists()


def test_fresh_worker_without_catalog_snapshot_stops_before_exec(tmp_path, monkeypatch):
    root = tmp_path / "source"
    write_manifest(root / "bots/worker-marketer", "worker", [], "marketer")
    cli = root / "assignment-worker/node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js"
    cli.parent.mkdir(parents=True)
    cli.touch()
    env_file = root / ".env"
    env_file.write_text("SUPABASE_URL=https://example.com\nSUPABASE_SECRET_KEY=fixture\nBATTUTA_WORKER_1_TYPE=marketer\n")
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    private = tmp_path / "home/.battuta/pi-bots/worker-1"
    monkeypatch.setattr(source_launch, "worker_environment", lambda *args: {})
    monkeypatch.setattr(source_launch, "acquire_instance_lock", lambda *args: None)
    monkeypatch.setattr(source_launch, "prepare_launch_worker", lambda *args, **kwargs: None)
    monkeypatch.setattr(source_launch, "assignment_environment", lambda *args: {})
    monkeypatch.setattr(os, "execve", lambda *args: pytest.fail("Pi started without a catalog snapshot"))
    with pytest.raises(click.ClickException, match="catalog preparation"):
        run_source_worker(root, bot_dir=private, env_file=env_file, node=Path("/node"))
