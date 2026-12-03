"""Manifest validation uses strict data and the actual staged index."""

import json
from pathlib import Path

import click
import pytest

from bot_setup import skills
from bot_setup.harness_skills import install_harness_skills
from bot_setup.manifest import load_manifest, load_profile, parse_manifest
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
    worker = tmp_path / "bots/worker-coder/bot.toml"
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


PONYTAIL = {"ponytail", "ponytail-audit", "ponytail-debt"}


@pytest.mark.parametrize("profile", ["worker-coder", "worker-researcher", "cos-bot", "manager-bot", "worker-influencer"])
def test_ponytail_skills_are_shared_by_coder_only(tmp_path, monkeypatch, profile):
    root = Path(__file__).resolve().parents[4]
    manifest = root / "bots" / profile / "bot.toml"
    expected = PONYTAIL if profile == "worker-coder" else set()
    selected = set(skills.load_selection(manifest, root / "skills-hub"))
    assert (selected & PONYTAIL) == expected
    parsed = load_manifest(manifest)
    assert (set(parsed.harness.skills if parsed.harness else []) & PONYTAIL) == expected
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    install_harness_skills(root / "skills-hub", parsed, tmp_path)
    target = tmp_path / "claude/skills"
    installed = {path.name for path in target.iterdir()} if target.exists() else set()
    assert (installed & PONYTAIL) == expected


BASE = '[setup]\nsteps = ["worker-profile"]\n[defaults]\nmodel = "a/base"\nthinking = "medium"\n[skills]\ninclude = ["todo"]\n'


def parse_with_base(profile: str, base: str = BASE):
    return parse_manifest(profile, Path("bots/worker-x/bot.toml"), lambda path: base)


def test_profile_scalars_replace_and_lists_extend_base():
    manifest = parse_with_base('extends = "../worker-base/base.toml"\n[defaults]\nthinking = "low"\n'
                               '[setup]\nsteps = ["browser"]\n[skills]\ninclude = ["research"]\n')
    assert (manifest.defaults.model, manifest.defaults.thinking) == ("a/base", "low")
    assert manifest.setup.steps == ["worker-profile", "browser"]
    assert manifest.skills.include == ["todo", "research"]


@pytest.mark.parametrize("profile,base", [
    ('extends = "../worker-base/base.toml"\n[skills]\ninclude = ["todo"]\n', BASE),
    ('extends = "../worker-base/other.toml"\n[skills]\ninclude = []\n', BASE),
    ('extends = "../worker-base/base.toml"\n[skills]\ninclude = []\n', 'extends = "base.toml"\n' + BASE),
    ('extends = "../worker-base/base.toml"\n[skills]\ninclude = []\n', "{"),
], ids=["repeated-list-entry", "not-base-toml", "nested-extends", "malformed-base"])
def test_invalid_extends_is_rejected(profile, base):
    with pytest.raises(click.ClickException, match="Invalid bot manifest"):
        parse_with_base(profile, base)


def test_extends_needs_a_readable_base():
    with pytest.raises(click.ClickException):
        parse_manifest('extends = "base.toml"\n[skills]\ninclude = []\n', Path("bot.toml"))


@pytest.mark.parametrize("section", ['[bot]\nrole = "cos"\nenv_prefix = "COS"\nmcp = ["not-a-server"]\n', '[bot]\nrole = "cos"\nenv_prefix = "COS"\n[harness]\nmcp = ["not-a-server"]\n'], ids=["bot", "harness"])
def test_unknown_mcp_server_ids_are_rejected(section):
    with pytest.raises(click.ClickException, match="Invalid bot manifest"):
        parse_manifest(section + "[skills]\ninclude = []\n", Path("fixture.toml"))


def test_declared_mcp_ids_are_validated_against_the_catalog(monkeypatch):
    from bot_setup import manifest as manifest_module
    monkeypatch.setattr(manifest_module, "BOT_SERVERS", {"fixture-bot": None})
    monkeypatch.setattr(manifest_module, "HARNESS_SERVERS", {"fixture-harness": None})
    parsed = parse_manifest('[bot]\nrole = "cos"\nenv_prefix = "COS"\nmcp = ["fixture-bot"]\n[harness]\nmcp = ["fixture-harness"]\n[skills]\ninclude = []\n', Path("fixture.toml"))
    assert parsed.bot.mcp == ["fixture-bot"]
    assert parsed.harness.mcp == ["fixture-harness"]


def test_harness_section_is_only_for_worker_profiles(tmp_path):
    profile = tmp_path / "bot.toml"
    profile.write_text('[bot]\nrole = "cos"\nenv_prefix = "COS"\n[setup]\nsteps = []\n[harness]\nskills = []\n[skills]\ninclude = []\n')
    with pytest.raises(click.ClickException, match="Only worker bots declare"):
        load_profile(profile, "cos")
