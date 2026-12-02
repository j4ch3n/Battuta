"""Configuration, not a model, determines the worker's immutable capability set."""

import json

import click
import pytest

from bot_setup import instances
from bot_setup.manifest import load_manifest
from skill_fixtures import write_manifest


def profile(tmp_path, capabilities, kind="coder", catalog=None):
    path = tmp_path / f"bots/worker-{kind}"
    manifest = write_manifest(path, "worker", [], kind)
    text = manifest.read_text()
    start = text.index("[worker]")
    end = text.index("\n[", start + 1)
    manifest.write_text(text[:start] + f"[worker]\ncapabilities = {capabilities}" + text[end:])
    (path / "abilities.json").write_text(json.dumps(catalog or {}))
    return tmp_path


def test_capabilities_come_from_selected_profile(tmp_path):
    catalog = {"test_one": {}, "test_two": {}}
    profile(tmp_path, '["test_one"]', "coder", catalog)
    profile(tmp_path, '["test_two", "test_one"]', "researcher", catalog)
    values = {"BATTUTA_WORKER_1_TYPE": "coder", "BATTUTA_WORKER_2_TYPE": "researcher"}
    assert json.loads(instances.worker_environment(tmp_path, values, tmp_path / ".env", "worker-1")["BATTUTA_WORKER_CAPABILITIES"]) == ["test_one"]
    assert json.loads(instances.worker_environment(tmp_path, values, tmp_path / ".env", "worker-2")["BATTUTA_WORKER_CAPABILITIES"]) == ["test_one", "test_two"]


@pytest.mark.parametrize("capabilities,kind", [("[]", "missing"), ('["mobile_browse"]', "coder")],
                         ids=["type-not-defined", "unknown-capability"])
def test_bad_type_or_unknown_capability_refuses(tmp_path, capabilities, kind):
    root = profile(tmp_path, capabilities)
    with pytest.raises(click.ClickException):
        instances.worker_environment(root, {"BATTUTA_WORKER_1_TYPE": kind}, tmp_path / ".env", "worker-1")


@pytest.mark.parametrize("capabilities", ['"text"', "[1]", "false"])
def test_manifest_rejects_malformed_capabilities(tmp_path, capabilities):
    root = profile(tmp_path, capabilities)
    with pytest.raises(click.ClickException):
        load_manifest(root / "bots/worker-coder/bot.toml")


def test_unconfigured_instance_refuses(tmp_path):
    root = profile(tmp_path, "[]")
    with pytest.raises(click.ClickException):
        instances.worker_environment(root, {}, tmp_path / ".env", "worker-1")


def test_unknown_capabilities_are_not_printed(tmp_path):
    secret = "private-credential-sentinel"
    root = profile(tmp_path, f'["{secret}"]')
    with pytest.raises(click.ClickException) as error:
        instances.worker_environment(root, {"BATTUTA_WORKER_1_TYPE": "coder"}, tmp_path / ".env", "worker-1")
    assert secret not in str(error.value)
