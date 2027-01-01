"""First-run defaults never replace operator settings or escape private homes."""

from concurrent.futures import ThreadPoolExecutor
import json

import click
import pytest
from pydantic import ValidationError

from bot_setup.manifest import parse_manifest, Defaults
from bot_setup.runtime import check_claude_catalog, resolve_agent_dir, initialize_settings_if_missing, model_args


def manifest(directory, role="cos"):
    return parse_manifest(f'''
[bot]
role = "{role}"
env_prefix = "TEST"
[runtime]
pi_coding_agent_dir = "{directory}"
[skills]
include = []
''', "fixture.toml")


@pytest.mark.parametrize("role,instance,directory,want", [
    ("cos", "cos-bot", "custom-cos/.pi", "custom-cos/.pi"),
    ("manager", "manager-bot", "manager-bot/.pi", "manager-bot/.pi"),
    ("worker", "worker-2", "workers/{instance}/.pi", "workers/worker-2/.pi"),
], ids=["cos-custom", "manager-default", "worker-instance"])
def test_paths_use_manifest_under_fixed_base(tmp_path, role, instance, directory, want):
    assert resolve_agent_dir(manifest(directory, role), instance, tmp_path) == tmp_path / ".battuta/pi-bots" / want


@pytest.mark.parametrize("directory", ["/outside/.pi", "../outside/.pi", "{unknown}/.pi", "cos-bot/../other/.pi"], ids=["absolute", "parent-escape", "unknown-placeholder", "dot-dot-segment"])
def test_invalid_paths_are_rejected(tmp_path, directory):
    with pytest.raises(click.ClickException):
        resolve_agent_dir(manifest(directory), "cos-bot", tmp_path)
    assert not (tmp_path / ".battuta").exists()


def test_worker_instances_cannot_share_one_directory(tmp_path):
    with pytest.raises(click.ClickException):
        resolve_agent_dir(manifest("shared/.pi", "worker"), "worker-1", tmp_path)


def test_symlinked_ancestor_is_rejected(tmp_path):
    (tmp_path / ".battuta").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(click.ClickException):
        resolve_agent_dir(manifest("cos-bot/.pi"), "cos-bot", tmp_path)


def test_missing_settings_created_privately_and_concurrently(tmp_path):
    directory = tmp_path / "bot/.pi"
    defaults = Defaults(model="anthropic/claude-haiku-5-5", thinking="high")
    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(lambda _: initialize_settings_if_missing(directory, defaults), range(16)))
    path = directory / "settings.json"
    assert json.loads(path.read_text()) == {"defaultThinkingLevel": "high"}
    assert path.stat().st_mode & 0o777 == 0o600
    assert list(directory.iterdir()) == [path]


@pytest.mark.parametrize("original", ["{}", '{ "defaultModel": "personal", "theme": "light" }\n'])
def test_existing_settings_are_not_backfilled_or_reformatted(tmp_path, original):
    path = tmp_path / "settings.json"
    path.write_text(original)
    initialize_settings_if_missing(tmp_path, Defaults(model="anthropic/claude-haiku-5-5", thinking="low"))
    assert path.read_text() == original


@pytest.mark.parametrize("kind", ["malformed", "symlink", "directory"])
def test_unsafe_existing_settings_fail_without_replacement(tmp_path, kind):
    path = tmp_path / "settings.json"
    if kind == "malformed":
        path.write_text("private-sentinel")
    elif kind == "symlink":
        path.symlink_to(tmp_path / "outside")
    else:
        path.mkdir()
    with pytest.raises(click.ClickException) as error:
        initialize_settings_if_missing(tmp_path, Defaults(model="anthropic/claude-haiku-5-5", thinking="low"))
    assert "private-sentinel" not in str(error.value)
    if kind == "malformed":
        assert path.read_text() == "private-sentinel"
    elif kind == "symlink":
        assert path.is_symlink()
        assert not (tmp_path / "outside").exists()
    else:
        assert path.is_dir()


def test_model_args_pass_manifest_model():
    defaults = Defaults(model="anthropic/claude-sonnet-5-5", thinking="low")
    assert model_args(defaults) == ["--model", "anthropic/claude-sonnet-5-5"]


@pytest.mark.parametrize("model", ["haiku", "anthropic/", "/x", "", "a b/c"], ids=["no-provider", "no-id", "no-provider-slash", "empty", "space"])
def test_defaults_model_must_be_provider_and_id(model):
    with pytest.raises(ValidationError):
        Defaults(model=model, thinking="low")


def test_defaults_reject_difficulty():
    with pytest.raises(ValidationError):
        Defaults(difficulty="easy", model="anthropic/claude-haiku-5-5", thinking="low")


def _catalog(path, provider, models):
    (path / "models-store.json").write_text(json.dumps({provider: {"models": models, "checkedAt": 1}}), encoding="utf-8")


def test_claude_catalog_check_stops_when_the_snapshot_is_missing(tmp_path):
    with pytest.raises(click.ClickException, match="catalog preparation"):
        check_claude_catalog(tmp_path, "claude-directsdk/claude-haiku-5-5")


def test_claude_catalog_check_stops_when_the_provider_list_is_empty(tmp_path):
    _catalog(tmp_path, "claude-directsdk", [])
    with pytest.raises(click.ClickException, match="no claude-directsdk models"):
        check_claude_catalog(tmp_path, "claude-directsdk/claude-haiku-5-5")


def test_claude_catalog_check_passes_when_other_models_are_listed_without_the_manifest_model(tmp_path):
    _catalog(tmp_path, "claude-directsdk", [{"id": "claude-opus-5-6"}])
    check_claude_catalog(tmp_path, "claude-directsdk/claude-haiku-5-5")


def test_claude_catalog_check_passes_when_the_model_is_listed(tmp_path):
    _catalog(tmp_path, "claude-directsdk", [{"id": "claude-opus-5-6"}, {"id": "claude-haiku-5-5"}])
    check_claude_catalog(tmp_path, "claude-directsdk/claude-haiku-5-5")


def test_claude_catalog_check_ignores_other_providers(tmp_path):
    check_claude_catalog(tmp_path, "anthropic/claude-haiku-5-5")
