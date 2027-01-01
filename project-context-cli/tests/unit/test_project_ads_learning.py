"""Ads learning files in the project's Obsidian folder: created from the packaged template, listed newest first, never overwritten."""

import json

import pytest
import yaml

from battuta_project.cli import main

HEADINGS = ["## Test", "## Results", "## What we learned", "## Market changes", "## Suggestions", "## Owner's decision"]


@pytest.fixture
def vault(home, monkeypatch):
    path = home / "Vault"
    path.mkdir()
    monkeypatch.setenv("OBSIDIAN_FOLDER", str(path))
    return path


@pytest.fixture
def bound(invoke, vault):
    invoke("init", "atlas", "--obsidian", "Projects/Atlas")
    return vault / "Projects/Atlas"


def learnings_folder(bound):
    return bound / "Ads learnings"


def new(invoke, start="2026-12-01", end="2026-12-14"):
    return invoke("ads", "learning", "new", "atlas", "--start", start, "--end", end)


@pytest.mark.parametrize("args", [
    ["ads", "learning", "new", "atlas", "--start", "2026-12-01", "--end", "2026-12-14"],
    ["ads", "learning", "list", "atlas"],
], ids=["new", "list"])
def test_unlinked_project_is_refused_with_bind_command(runner, invoke, vault, args):
    invoke("init", "atlas")
    result = runner.invoke(main, args)
    assert result.exit_code != 0
    assert "battuta-project obsidian bind -- atlas" in result.output
    assert "Traceback" not in result.output
    assert list(vault.iterdir()) == []


def test_new_creates_learning_at_exact_path_from_template(invoke, bound):
    output = new(invoke)
    path = learnings_folder(bound) / "2026-12-01_to_2026-12-14.md"
    assert path.is_file()
    assert str(path) in output
    text = path.read_text(encoding="utf-8")
    assert [line for line in text.splitlines() if line.startswith("## ")] == HEADINGS
    assert "atlas" in text and "2026-12-01" in text and "2026-12-14" in text


def test_second_new_returns_path_and_does_not_overwrite_filled_in_learning(invoke, bound):
    new(invoke)
    path = learnings_folder(bound) / "2026-12-01_to_2026-12-14.md"
    path.write_text("Filled in: spend 12.40, clicks 31\n", encoding="utf-8")
    before = path.read_bytes()
    assert str(path) in new(invoke)
    assert path.read_bytes() == before


@pytest.mark.parametrize("start, end", [
    ("2026-1-1", "2026-12-14"),
    ("2026/12/01", "2026-12-14"),
    ("20261201", "2026-12-14"),
    ("2026-02-30", "2026-03-01"),
    ("2026-12-01", "../escape"),
], ids=["unpadded", "slashes", "basic-format", "not-a-day", "path-in-end"])
def test_new_refuses_dates_that_are_not_calendar_dates(runner, invoke, bound, start, end):
    result = runner.invoke(main, ["ads", "learning", "new", "atlas", "--start", start, "--end", end])
    assert result.exit_code != 0
    assert "--start" in result.output or "--end" in result.output
    assert "Traceback" not in result.output
    assert not learnings_folder(bound).exists()


def test_new_refuses_reversed_window_and_writes_no_file(runner, invoke, bound):
    result = runner.invoke(main, ["ads", "learning", "new", "atlas", "--start", "2026-12-14", "--end", "2026-12-01"])
    assert result.exit_code != 0
    assert "must not be after" in result.output
    assert "Traceback" not in result.output
    assert not learnings_folder(bound).exists()


def test_list_text_with_no_learnings_prints_no_paths(invoke, bound):
    output = invoke("ads", "learning", "list", "atlas")
    assert not any(line.endswith(".md") for line in output.splitlines())


def test_list_json_with_no_learnings_is_empty_list(invoke, bound):
    assert json.loads(invoke("ads", "learning", "list", "atlas", "--json")) == {"learnings": []}


def test_list_returns_learnings_newest_first_in_text_and_json(invoke, bound):
    for start, end in [("2026-01-05", "2026-01-18"), ("2026-03-02", "2026-03-15"), ("2026-02-02", "2026-02-15")]:
        new(invoke, start, end)
    folder = learnings_folder(bound)
    expected = [str(folder / name) for name in [
        "2026-03-02_to_2026-03-15.md", "2026-02-02_to_2026-02-15.md", "2026-01-05_to_2026-01-18.md",
    ]]
    assert invoke("ads", "learning", "list", "atlas").splitlines() == expected
    assert json.loads(invoke("ads", "learning", "list", "atlas", "--json")) == {"learnings": expected}


def test_list_ignores_files_in_the_folder_that_are_not_learnings(invoke, bound):
    new(invoke)
    folder = learnings_folder(bound)
    (folder / "notes.md").write_text("# Notes\n", encoding="utf-8")
    (folder / "2026-12-01_to_2026-12-14.txt").write_text("not a learning\n", encoding="utf-8")
    assert json.loads(invoke("ads", "learning", "list", "atlas", "--json")) == {
        "learnings": [str(folder / "2026-12-01_to_2026-12-14.md")],
    }


@pytest.mark.parametrize("linked", [False, True], ids=["no-ads-section", "ads-linked"])
def test_learning_commands_leave_project_file_unchanged(invoke, bound, root, linked):
    if linked:
        invoke("ads", "link", "atlas", "1234567890")
    before = (root / "atlas" / "project.yaml").read_bytes()
    new(invoke)
    invoke("ads", "learning", "list", "atlas")
    assert (root / "atlas" / "project.yaml").read_bytes() == before
    assert ("ads" in yaml.safe_load(before)) is linked
