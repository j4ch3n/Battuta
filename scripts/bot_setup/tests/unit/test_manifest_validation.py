"""Manifest validation uses strict data and the actual staged index."""

import json
from pathlib import Path

import click
import pytest

from bot_setup import skills
from bot_setup.manifest import load_profile, parse_manifest
from skill_fixtures import manifest_catalog


@pytest.mark.parametrize("text", ["{", "null", "[]", "", '[skills]\ninclude=[]\nrole="cos"', '[skills]\ninclude="research"', '[skills]\ninclude=[1]', '[skills]\ninclude=["research","research"]', '[skills]\ninclude=["missing"]', '[skills]\ninclude=["../research"]', '[skills]\ninclude=["/research"]', '[skills]\ninclude=["Research"]'],
                         ids=["unclosed-brace", "null", "array", "empty", "unknown-key", "include-string", "include-integer", "duplicate-name", "missing-skill", "parent-path", "absolute-path", "uppercase-name"])
def test_invalid_manifest_is_rejected(tmp_path, text):
    hub, manifest = manifest_catalog(tmp_path)
    manifest.write_text(text)
    with pytest.raises(click.ClickException):
        skills.load_selection(manifest, hub)


@pytest.mark.parametrize("names", [["note-taking", "research"], []], ids=["two-in-order", "empty"])
def test_selection_preserves_order_and_accepts_empty(tmp_path, names):
    hub, manifest = manifest_catalog(tmp_path)
    manifest.write_text("[skills]\ninclude = " + json.dumps(names))
    assert skills.load_selection(manifest, hub) == names


def test_escaping_or_missing_entry_is_rejected(tmp_path):
    hub, manifest = manifest_catalog(tmp_path)
    entry = hub / "research/SKILL.md"
    entry.unlink()
    with pytest.raises(click.ClickException):
        skills.load_selection(manifest, hub)
    outside = tmp_path / "outside.md"
    outside.write_text("outside")
    entry.symlink_to(outside)
    with pytest.raises(click.ClickException):
        skills.load_selection(manifest, hub)


def test_all_profiles_include_worker(tmp_path):
    manifest_catalog(tmp_path)
    skills.check_manifests(tmp_path)
    worker = tmp_path / "bots/worker/bot.toml"
    worker.parent.mkdir()
    worker.write_text('[skills]\ninclude=["missing"]')
    with pytest.raises(click.ClickException):
        skills.check_manifests(tmp_path)


@pytest.mark.parametrize("role,outbound,peer", [
    ("cos", "communicate-with-manager", "communicate-with-cos"),
    ("manager", "communicate-with-cos", "communicate-with-manager"),
])
def test_communication_profiles_select_only_their_outbound_skill(role, outbound, peer):
    root = Path(__file__).parents[4]
    selected = skills.load_selection(root / f"bots/{role}-bot/bot.toml", root / "skills-hub")
    assert outbound in selected
    assert peer not in selected


WORKER_HEAD = '[bot]\nrole="worker"\nenv_prefix="WORKER"\n[skills]\ninclude=[]\n[worker]\ncapabilities=[]\n'
WORKER_TYPES = "[worker.types.general]\ncapabilities=[]\n"


def test_worker_inactivity_limit_defaults_to_eight_minutes():
    manifest = parse_manifest(WORKER_HEAD + WORKER_TYPES, Path("bot.toml"))
    assert manifest.worker.claude_inactivity_timeout_ms == 480_000


@pytest.mark.parametrize("value", [1, 90_000, 600_000])
def test_worker_inactivity_limit_accepts_positive_integers(value):
    manifest = parse_manifest(WORKER_HEAD + f"claude_inactivity_timeout_ms = {value}\n" + WORKER_TYPES, Path("bot.toml"))
    assert manifest.worker.claude_inactivity_timeout_ms == value


@pytest.mark.parametrize("value", ["0", "-1", '"480000"', "480000.5", "true"], ids=["zero", "negative", "string", "float", "boolean"])
def test_worker_inactivity_limit_rejects_non_positive_or_non_integer_values(value):
    with pytest.raises(click.ClickException):
        parse_manifest(WORKER_HEAD + f"claude_inactivity_timeout_ms = {value}\n" + WORKER_TYPES, Path("bot.toml"))


@pytest.mark.parametrize("text", [
    'claude_inactivity_timeout_ms = 480000\n[bot]\nrole="cos"\nenv_prefix="COS"\n[skills]\ninclude=[]\n',
    '[bot]\nrole="manager"\nenv_prefix="MANAGER"\nclaude_inactivity_timeout_ms = 480000\n[skills]\ninclude=[]\n',
    WORKER_HEAD + "[worker.types.general]\ncapabilities=[]\nclaude_inactivity_timeout_ms = 480000\n",
], ids=["top-level", "bot-section", "worker-type"])
def test_inactivity_limit_outside_worker_section_is_rejected(text):
    with pytest.raises(click.ClickException):
        parse_manifest(text, Path("bot.toml"))


@pytest.mark.parametrize("role,step", [("cos", "telegram"), ("manager", "github")])
def test_worker_section_is_rejected_outside_worker_profiles(tmp_path, role, step):
    manifest = tmp_path / "bot.toml"
    manifest.write_text(f'[bot]\nrole="{role}"\nenv_prefix="X"\n[setup]\nsteps=["{step}"]\n[skills]\ninclude=[]\n[worker]\ncapabilities=[]\n' + WORKER_TYPES)
    with pytest.raises(click.ClickException, match=r"\[worker\]"):
        load_profile(manifest, role)


def test_worker_section_is_accepted_in_worker_profiles(tmp_path):
    manifest = tmp_path / "bot.toml"
    manifest.write_text(WORKER_HEAD.replace("[skills]", '[setup]\nsteps=["worker-profile"]\n[skills]') + "claude_inactivity_timeout_ms = 5\n" + WORKER_TYPES)
    assert load_profile(manifest, "worker").worker.claude_inactivity_timeout_ms == 5
