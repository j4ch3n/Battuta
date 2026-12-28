"""Checklist parsing and `checklist show`: strict id rules, state display, open-only and JSON output."""

import json

import click
import pytest

from battuta_project.checklist_items import parse_checklist
from battuta_project.checklist_state import record_progress, write_lock
from battuta_project.cli import main

SHA = "a" * 64
COMMIT = "b" * 40

CHECKLIST = """# Demo checklist

Status: draft.

## Goal

Everyone builds against one purpose.
Review ends when all criteria pass.

## Settled design points

- Ids: criteria C1..C3 and todos T1..T4, unique, validated by check.

## Acceptance criteria (pass/fail)

C1. First criterion. Source: spec.
C2. Second criterion.
C3. Third criterion.

## Carry-over from v1 review

- C1 and T9 are mentioned here but are not list items.

## Ordered todos (stage 3, after lock)

T1. First todo.
T2. Second todo.
T3. Third todo.
T4. Fourth todo.

Working note, not an item.
"""


def test_parse_reads_goal_todos_and_criteria_from_the_text():
    parsed = parse_checklist(CHECKLIST)
    assert parsed.goal == "Everyone builds against one purpose. Review ends when all criteria pass."
    assert [t.id for t in parsed.todos] == ["T1", "T2", "T3", "T4"]
    assert [c.id for c in parsed.criteria] == ["C1", "C2", "C3"]
    assert parsed.criteria[0].text == "First criterion. Source: spec."
    assert parsed.todos[3].text == "Fourth todo."


def test_parse_takes_ids_from_the_text_not_a_fixed_range():
    text = CHECKLIST.replace("T4. Fourth todo.", "T4. Fourth todo.\nT5. Fifth todo.").replace("T1..T4", "T1..T5")
    assert [t.id for t in parse_checklist(text).todos][-1] == "T5"


@pytest.mark.parametrize("old, new, reason", [
    ("C2. Second criterion.", "C1. Second criterion.", "duplicate"),
    ("T3. Third todo.", "T1. Third todo.", "duplicate"),
    ("C3. Third criterion.", "T9. Third criterion.", "not a criterion id"),
    ("T2. Second todo.", "C7. Second todo.", "not a todo id"),
    ("T2. Second todo.", "T02. Second todo.", "malformed"),
    ("C2. Second criterion.", "C0. Second criterion.", "malformed"),
    ("T4. Fourth todo.", "T4 Fourth todo.", "malformed"),
    ("T4. Fourth todo.", "T5. Fourth todo.", "declared"),
    ("C3. Third criterion.\n", "", "declared"),
    ("## Goal", "## Aim", "Goal"),
    ("## Acceptance criteria (pass/fail)", "## Criteria", "Acceptance criteria"),
    ("## Ordered todos (stage 3, after lock)", "## Ordered todos\n\n## Ordered todos again", "Ordered todos"),
])
def test_parse_refuses_a_checklist_that_breaks_the_list_format(old, new, reason):
    assert old in CHECKLIST
    with pytest.raises(click.ClickException) as error:
        parse_checklist(CHECKLIST.replace(old, new))
    assert reason in error.value.message


@pytest.fixture
def spec_dir(project):
    folder = project.root / "specs" / "demo"
    folder.mkdir(parents=True)
    (folder / "checklist.md").write_text(CHECKLIST, encoding="utf-8")
    return folder


def show(runner, *extra):
    return runner.invoke(main, ["checklist", "show", "--project", "atlas-api", "--spec", "demo", *extra])


def snapshot(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}


def test_show_before_lock_reports_not_locked_and_everything_open(runner, spec_dir):
    result = show(runner)
    assert result.exit_code == 0, result.output
    assert "not locked" in result.output
    assert "Everyone builds against one purpose." in result.output
    for item in ["T1", "T4", "C1", "C3", "First todo.", "Second criterion."]:
        assert item in result.output
    assert "[done]" not in result.output and "[pass]" not in result.output
    assert "[open]" in result.output


def test_show_full_prints_state_commit_evidence_and_what_is_left(runner, spec_dir):
    write_lock(spec_dir, spec_version="v2", spec_sha256=SHA, checklist_sha256=SHA, by="cos")
    record_progress(spec_dir, "todos", "T1", {"done": True}, by="coder")
    record_progress(spec_dir, "criteria", "C1", {"verdict": "pass", "evidence": "tests green", "commit": COMMIT},
                    by="reviewer")
    record_progress(spec_dir, "criteria", "C2", {"verdict": "fail", "evidence": "missing guard", "commit": COMMIT},
                    by="reviewer")
    result = show(runner)
    assert result.exit_code == 0, result.output
    out = result.output
    assert "locked" in out and "not locked" not in out
    assert "v2" in out and "cos" in out
    assert "T1 [done]" in out and "T2 [open]" in out
    assert "C1 [pass]" in out and "C2 [fail]" in out and "C3 [open]" in out
    assert COMMIT in out and "tests green" in out and "missing guard" in out
    assert "coder" in out and "reviewer" in out
    left = out.split("Left:")[1]
    assert "T2" in left and "T1" not in left
    assert "C3" in left and "C2" in left and "C1" not in left


def test_show_open_returns_only_open_items(runner, spec_dir):
    write_lock(spec_dir, spec_version="v2", spec_sha256=SHA, checklist_sha256=SHA, by="cos")
    record_progress(spec_dir, "todos", "T1", {"done": True}, by="coder")
    record_progress(spec_dir, "criteria", "C1", {"verdict": "pass", "evidence": "ok", "commit": COMMIT}, by="rev")
    out = show(runner, "--open").output
    body = out.split("Left:")[0]
    assert "T1 " not in body and "C1 " not in body
    assert "T2 [open]" in body and "C3 [open]" in body
    assert "Everyone builds against one purpose." in out


def test_show_json_has_goal_lock_and_item_states(runner, spec_dir):
    write_lock(spec_dir, spec_version="v2", spec_sha256=SHA, checklist_sha256=SHA, by="cos")
    record_progress(spec_dir, "todos", "T1", {"done": True}, by="coder")
    record_progress(spec_dir, "criteria", "C1", {"verdict": "fail", "evidence": "broken", "commit": COMMIT}, by="rev")
    data = json.loads(show(runner, "--json").output)
    assert data["goal"].startswith("Everyone builds")
    assert data["locked"] is True and data["lock"]["spec_version"] == "v2"
    todos = {t["id"]: t for t in data["todos"]}
    assert todos["T1"]["state"] == "done" and todos["T1"]["by"] == "coder" and todos["T1"]["at"]
    assert todos["T2"]["state"] == "open"
    criteria = {c["id"]: c for c in data["criteria"]}
    assert criteria["C1"]["state"] == "fail"
    assert criteria["C1"]["evidence"] == "broken" and criteria["C1"]["commit"] == COMMIT
    assert criteria["C2"]["state"] == "open"
    assert data["left"] == {"todos": ["T2", "T3", "T4"], "criteria": ["C1", "C2", "C3"]}


def test_show_json_open_lists_only_open_items(runner, spec_dir):
    record_progress(spec_dir, "todos", "T1", {"done": True}, by="coder")
    data = json.loads(show(runner, "--json", "--open").output)
    assert data["locked"] is False and data["lock"] is None
    assert [t["id"] for t in data["todos"]] == ["T2", "T3", "T4"]


def test_show_never_writes(runner, spec_dir):
    write_lock(spec_dir, spec_version="v2", spec_sha256=SHA, checklist_sha256=SHA, by="cos")
    before = snapshot(spec_dir)
    for extra in [(), ("--open",), ("--json",)]:
        assert show(runner, *extra).exit_code == 0
    assert snapshot(spec_dir) == before


def test_show_refuses_a_duplicate_id_in_the_checklist(runner, spec_dir):
    (spec_dir / "checklist.md").write_text(CHECKLIST.replace("C2. Second", "C1. Second"), encoding="utf-8")
    result = show(runner)
    assert result.exit_code == 1
    assert "duplicate" in result.output and "C1" in result.output


def test_show_without_a_checklist_file_is_refused(runner, spec_dir):
    (spec_dir / "checklist.md").unlink()
    result = show(runner)
    assert result.exit_code == 1
    assert "checklist.md" in result.output
