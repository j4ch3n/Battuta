"""Manifest skills are shared from a skill catalog with every delegated harness without overwriting host files."""

import os
from pathlib import Path

import click
import pytest

from bot_setup.harness_skills import claude_dir, install_harness_skills, skill_dirs
from bot_setup.manifest import parse_manifest


def manifest(names):
    return parse_manifest(f'''
[harness]
skills = {names!r}
[skills]
include = []
'''.replace("'", '"'), "fixture.toml")


def prepared(catalog: Path, name="research"):
    skill = catalog / name
    (skill / "references").mkdir(parents=True)
    (skill / "SKILL.md").write_text("skill")
    (skill / "references/notes.md").write_text("notes")
    return skill


def agy_skills(home: Path) -> Path:
    return home / ".gemini/antigravity-cli/skills"


def test_skills_reach_claude_and_agy(tmp_path):
    prepared(tmp_path / "catalog")
    home = tmp_path / "home"
    results = install_harness_skills(tmp_path / "catalog", manifest(["research"]), home)
    for root in (Path(os.environ["CLAUDE_CONFIG_DIR"]) / "skills", agy_skills(home)):
        assert (root / "research/SKILL.md").read_text() == "skill"
        assert (root / "research/references/notes.md").read_text() == "notes"
    assert all(created for _, created in results) and len(results) == 4


def test_existing_agy_skill_is_kept(tmp_path):
    prepared(tmp_path / "catalog")
    home = tmp_path / "home"
    target = agy_skills(home) / "research/SKILL.md"
    target.parent.mkdir(parents=True)
    target.write_text("customized")
    results = install_harness_skills(tmp_path / "catalog", manifest(["research"]), home)
    assert target.read_text() == "customized"
    assert (target, False) in results
    assert (Path(os.environ["CLAUDE_CONFIG_DIR"]) / "skills/research/SKILL.md").read_text() == "skill"


def test_existing_claude_files_are_preserved_and_reported(tmp_path):
    prepared(tmp_path / "catalog")
    target = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "skills/research/SKILL.md"
    target.parent.mkdir(parents=True)
    target.write_text("customized")
    results = install_harness_skills(tmp_path / "catalog", manifest(["research"]), tmp_path / "home")
    assert target.read_text() == "customized"
    assert (target, False) in results


def test_manifest_without_harness_section_installs_nothing(tmp_path):
    assert install_harness_skills(tmp_path, parse_manifest("[skills]\ninclude = []", "f.toml"), tmp_path) == []


def test_claude_section_is_rejected():
    with pytest.raises(click.ClickException):
        parse_manifest("[claude]\nskills=[]", "f.toml")


def test_unprepared_skill_fails_before_writing(tmp_path):
    with pytest.raises(click.ClickException):
        install_harness_skills(tmp_path / "catalog", manifest(["research"]), tmp_path / "home")
    assert not any(directory.exists() for directory in skill_dirs(tmp_path / "home"))


def test_claude_config_dir_overrides_home(monkeypatch, tmp_path):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    assert claude_dir(tmp_path) == tmp_path / ".claude"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "other"))
    assert claude_dir(tmp_path) == tmp_path / "other"


def test_skill_names_must_be_kebab_case():
    with pytest.raises(click.ClickException):
        manifest(["../research"])
