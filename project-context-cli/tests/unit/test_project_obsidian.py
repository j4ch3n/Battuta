"""Obsidian folder binding, validation, and frontmatter note index."""

import json

import pytest
import yaml

from battuta_project.cli import main


@pytest.fixture
def vault(home, monkeypatch):
    path = home / "Vault"
    (path / "Personal").mkdir(parents=True)
    monkeypatch.setenv("OBSIDIAN_FOLDER", str(path))
    return path


def config(root, name):
    return yaml.safe_load((root / name / "project.yaml").read_text())


def test_init_creates_and_binds_folder(invoke, vault, root):
    output = invoke("init", "atlas", "--obsidian", "Projects/Atlas")
    assert (vault / "Projects/Atlas").is_dir()
    assert config(root, "atlas")["obsidian"] == {"folder": "Projects/Atlas"}
    assert str(vault / "Projects/Atlas") in output
    assert invoke("obsidian", "path", "atlas").strip() == str(vault / "Projects/Atlas")


def test_bind_adopts_existing_folder_without_touching_notes(invoke, vault, root):
    invoke("init", "atlas")
    note = vault / "Atlas/plan.md"
    note.parent.mkdir()
    note.write_text("# Plan\n")
    output = invoke("obsidian", "bind", "atlas", str(vault / "Atlas"))
    assert config(root, "atlas")["obsidian"] == {"folder": "Atlas"}
    assert "Notes without a summary: 1" in output
    assert note.read_text() == "# Plan\n"


@pytest.mark.parametrize("folder", ["../Outside", "Atlas/../../x", ".obsidian", "Atlas/.hidden", "/tmp/elsewhere"])
def test_bind_rejects_folders_outside_or_hidden_in_vault(runner, invoke, vault, root, folder):
    invoke("init", "atlas")
    result = runner.invoke(main, ["obsidian", "bind", "atlas", folder])
    assert result.exit_code != 0
    assert config(root, "atlas")["obsidian"] == {"folder": None}


@pytest.mark.parametrize("folder", ["Atlas", "Atlas/Sub", "."], ids=["same", "child", "vault-root"])
def test_folder_belongs_to_one_project(runner, invoke, vault, root, folder):
    invoke("init", "atlas", "--obsidian", "Atlas")
    invoke("init", "harbor")
    result = runner.invoke(main, ["obsidian", "bind", "harbor", folder])
    assert result.exit_code != 0
    assert config(root, "harbor")["obsidian"] == {"folder": None}
    invoke("obsidian", "bind", "atlas", "Atlas")  # rebinding its own folder is allowed


def test_init_with_overlapping_folder_creates_no_project(runner, invoke, vault, root):
    invoke("init", "atlas", "--obsidian", "Atlas")
    result = runner.invoke(main, ["init", "harbor", "--obsidian", "Atlas"])
    assert result.exit_code != 0
    assert not (root / "harbor").exists()


def test_missing_vault_configuration_fails_without_side_effects(runner, invoke, home, root, monkeypatch):
    monkeypatch.delenv("OBSIDIAN_FOLDER", raising=False)
    result = runner.invoke(main, ["init", "atlas", "--obsidian", "Atlas"])
    assert result.exit_code != 0 and "OBSIDIAN_FOLDER" in result.output
    assert not (root / "atlas").exists()


@pytest.mark.parametrize("bound", [False, True], ids=["unbound", "folder-deleted"])
def test_path_reports_unusable_binding(runner, invoke, vault, bound):
    invoke("init", "atlas", *(["--obsidian", "Atlas"] if bound else []))
    if bound:
        (vault / "Atlas").rmdir()
    result = runner.invoke(main, ["obsidian", "path", "atlas"])
    assert result.exit_code != 0


@pytest.fixture
def indexed(invoke, vault):
    invoke("init", "atlas", "--obsidian", "Atlas")
    folder = vault / "Atlas"
    files = {
        "findings/export.md": "---\nsummary: Audit export tiers\ntype: finding\nupdated: 2026-11-20\n---\nBody\n",
        "owner.md": "---\ntags: [mine]\n---\nOwner note\n",
        "plain.md": "No frontmatter\n",
        "broken.md": "---\nsummary: [unclosed\n---\n",
        "numeric.md": "---\nsummary: 42\n---\n",
        "diagram.png": "binary",
        ".obsidian/workspace.md": "---\nsummary: hidden\n---\n",
    }
    for relative, text in files.items():
        (folder / relative).parent.mkdir(parents=True, exist_ok=True)
        (folder / relative).write_text(text)
    return folder


def test_notes_lists_every_visible_file_with_index_fields(invoke, indexed):
    notes = {entry["path"]: entry for entry in json.loads(invoke("obsidian", "notes", "atlas", "--json"))["notes"]}
    assert set(notes) == {"findings/export.md", "owner.md", "plain.md", "broken.md", "numeric.md", "diagram.png"}
    assert notes["findings/export.md"] == {"path": "findings/export.md", "type": "finding", "updated": "2026-11-20", "summary": "Audit export tiers"}
    assert all(notes[path]["summary"] is None for path in ("owner.md", "plain.md", "broken.md", "numeric.md", "diagram.png"))


def test_missing_lists_only_unsummarised_markdown(invoke, indexed):
    output = invoke("obsidian", "notes", "atlas", "--missing")
    paths = [line.split("\t")[0] for line in output.splitlines()]
    assert sorted(paths) == ["broken.md", "numeric.md", "owner.md", "plain.md"]


def test_notes_text_marks_attachments_and_unsummarised(invoke, indexed):
    lines = {line.split("\t")[0]: line.split("\t") for line in invoke("obsidian", "notes", "atlas").splitlines()}
    assert lines["diagram.png"][3] == "(attachment)"
    assert lines["plain.md"][3] == "(no summary)"
    assert lines["findings/export.md"][1:] == ["finding", "2026-11-20", "Audit export tiers"]
