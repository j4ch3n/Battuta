"""`checklist tick` and `checklist judge`: refusals, progress-only writes, who and when, and the reviewed commit."""

from datetime import datetime
import json
from pathlib import Path
import re
import shutil
from subprocess import run as real_run

import pytest

from battuta_project.checklist_state import read_lock, read_progress, write_lock
from battuta_project.cli import main
from battuta_project.git_repo import sanitized_git_env

SHA = "c" * 64
MISSING_COMMIT = "d" * 40
CHECKLIST = """# Demo checklist

## Goal

One purpose.

## Acceptance criteria (pass/fail)

C1. First criterion.
C2. Second criterion.

## Ordered todos (stage 3, after lock)

T1. First todo.
T2. Second todo.
"""


@pytest.fixture
def spec_dir(project):
    folder = project.root / "specs" / "demo"
    folder.mkdir(parents=True)
    (folder / "checklist.md").write_text(CHECKLIST, encoding="utf-8")
    return folder


@pytest.fixture
def locked(spec_dir):
    write_lock(spec_dir, spec_version="v2", spec_sha256=SHA, checklist_sha256=SHA, by="cos")
    return spec_dir


@pytest.fixture
def commit(project, monkeypatch):
    """A real commit in a real temporary Git repository standing in for the project checkout."""
    monkeypatch.setattr("battuta_project.git_repo._run_subprocess", real_run)
    shutil.rmtree(project.code / ".git", ignore_errors=True)

    def git(*args):
        return real_run(["git", "-C", str(project.code), "-c", "user.name=t", "-c", "user.email=t@t.test", *args],
                        check=True, capture_output=True, text=True, env=sanitized_git_env()).stdout.strip()

    git("init", "-q")
    (project.code / "a.txt").write_text("a", encoding="utf-8")
    git("add", "a.txt")
    git("commit", "-q", "-m", "first")
    return git("rev-parse", "HEAD")


def run(runner, command, *args):
    return runner.invoke(main, ["checklist", command, "--project", "atlas-api", "--spec", "demo", *args])


def tick(runner, *args, todo="T1", by="coder"):
    return run(runner, "tick", "--todo", todo, "--by", by, *args)


def judge(runner, commit, *, criterion="C1", verdict="pass", evidence="tests green", by="reviewer"):
    args = ["--criterion", criterion, "--verdict", verdict, "--by", by]
    if evidence is not None:
        args += ["--evidence", evidence]
    if commit is not None:
        args += ["--commit", commit]
    return run(runner, "judge", *args)


def contents(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}


def assert_who_and_when(entry, by):
    assert entry["by"] == by
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", entry["at"])
    datetime.strptime(entry["at"], "%Y-%m-%dT%H:%M:%SZ")


# --- tick -------------------------------------------------------------------------------------------------------

def test_tick_before_lock_is_refused_and_writes_nothing(runner, spec_dir):
    result = tick(runner)
    assert result.exit_code == 1
    assert "not locked" in result.output
    assert not (spec_dir / "progress.json").exists()


@pytest.mark.parametrize("todo", ["T99", "C1", "t1", "T0"])
def test_tick_unknown_todo_is_refused(runner, locked, todo):
    result = tick(runner, todo=todo)
    assert result.exit_code == 1
    assert "unknown todo" in result.output
    assert not (locked / "progress.json").exists()


def test_tick_writes_only_progress_and_keeps_the_fingerprints(runner, locked):
    before = contents(locked)
    result = tick(runner)
    assert result.exit_code == 0, result.output
    after = contents(locked)
    assert set(after) - set(before) == {"progress.json"}
    assert after["lock.json"] == before["lock.json"]
    assert after["checklist.md"] == before["checklist.md"]
    assert read_lock(locked)["spec_sha256"] == SHA
    assert_who_and_when(read_progress(locked)["todos"]["T1"], "coder")


def test_ticks_accumulate_and_keep_earlier_entries(runner, locked):
    assert tick(runner, todo="T1", by="coder").exit_code == 0
    assert tick(runner, todo="T2", by="worker-2").exit_code == 0
    todos = read_progress(locked)["todos"]
    assert set(todos) == {"T1", "T2"}
    assert todos["T1"]["by"] == "coder" and todos["T2"]["by"] == "worker-2"


def test_tick_requires_a_role(runner, locked):
    assert run(runner, "tick", "--todo", "T1").exit_code == 2
    assert run(runner, "tick", "--todo", "T1", "--by", "  ").exit_code == 2
    assert not (locked / "progress.json").exists()


def test_tick_refuses_an_invalid_checklist(runner, locked):
    (locked / "checklist.md").write_text(CHECKLIST.replace("T2.", "T1."), encoding="utf-8")
    result = tick(runner)
    assert result.exit_code == 1
    assert "duplicate" in result.output
    assert not (locked / "progress.json").exists()


# --- judge ------------------------------------------------------------------------------------------------------

def test_judge_before_lock_is_refused(runner, spec_dir, commit):
    result = judge(runner, commit)
    assert result.exit_code == 1
    assert "not locked" in result.output
    assert not (spec_dir / "progress.json").exists()


@pytest.mark.parametrize("verdict", ["pass", "fail"])
@pytest.mark.parametrize("evidence", [None, "", "   "])
def test_judge_without_evidence_is_refused(runner, locked, commit, verdict, evidence):
    result = judge(runner, commit, verdict=verdict, evidence=evidence)
    assert result.exit_code != 0
    assert "evidence" in result.output
    assert not (locked / "progress.json").exists()


@pytest.mark.parametrize("verdict", ["pass", "fail"])
@pytest.mark.parametrize("missing", [None, "", "   "])
def test_judge_without_commit_is_refused(runner, locked, verdict, missing):
    result = judge(runner, missing, verdict=verdict)
    assert result.exit_code != 0
    assert "commit" in result.output
    assert not (locked / "progress.json").exists()


@pytest.mark.parametrize("bad", [MISSING_COMMIT, "abc1234", "z" * 40, "HEAD", "a" * 41])
def test_judge_with_a_commit_that_is_not_a_full_existing_commit_is_refused(runner, locked, commit, bad):
    result = judge(runner, bad)
    assert result.exit_code == 1
    assert "commit" in result.output
    assert not (locked / "progress.json").exists()


def test_judge_with_a_short_form_of_a_real_commit_is_refused(runner, locked, commit):
    assert judge(runner, commit[:12]).exit_code == 1
    assert not (locked / "progress.json").exists()


def test_judge_when_the_project_checkout_is_not_a_git_repository_is_refused(runner, locked, project, monkeypatch):
    monkeypatch.setattr("battuta_project.git_repo._run_subprocess", real_run)
    shutil.rmtree(project.code / ".git", ignore_errors=True)
    result = judge(runner, MISSING_COMMIT)
    assert result.exit_code == 1
    assert "not a Git repository" in result.output
    assert not (locked / "progress.json").exists()


def test_judge_checks_the_commit_in_the_registered_projects_repository(runner, locked, commit, project, monkeypatch):
    seen = []

    def spy(args, **kwargs):
        seen.append(args)
        return real_run(args, **kwargs)

    monkeypatch.setattr("battuta_project.git_repo._run_subprocess", spy)
    assert judge(runner, commit).exit_code == 0
    assert seen[0][:3] == ["git", "-C", str(project.code)]
    assert seen[0][3:5] == ["cat-file", "-e"] and seen[0][5] == f"{commit}^{{commit}}"


@pytest.mark.parametrize("verdict", ["pass", "fail"])
def test_judge_with_a_real_commit_records_the_verdict(runner, locked, commit, verdict):
    before = contents(locked)
    result = judge(runner, commit, verdict=verdict, evidence="  ran the suite  ")
    assert result.exit_code == 0, result.output
    entry = read_progress(locked)["criteria"]["C1"]
    assert entry["verdict"] == verdict
    assert entry["evidence"] == "ran the suite"
    assert entry["commit"] == commit
    assert_who_and_when(entry, "reviewer")
    after = contents(locked)
    assert after["lock.json"] == before["lock.json"] and after["checklist.md"] == before["checklist.md"]
    assert set(after) - set(before) == {"progress.json"}


def test_a_later_judgement_replaces_the_verdict_and_keeps_other_criteria(runner, locked, commit):
    assert judge(runner, commit, criterion="C1", verdict="fail", evidence="broken").exit_code == 0
    assert judge(runner, commit, criterion="C2", verdict="pass").exit_code == 0
    assert judge(runner, commit, criterion="C1", verdict="pass", evidence="fixed", by="reviewer-2").exit_code == 0
    criteria = read_progress(locked)["criteria"]
    assert criteria["C1"]["verdict"] == "pass" and criteria["C1"]["by"] == "reviewer-2"
    assert criteria["C2"]["verdict"] == "pass"


@pytest.mark.parametrize("criterion", ["C99", "T1", "c1", "C0"])
def test_judge_unknown_criterion_is_refused(runner, locked, commit, criterion):
    result = judge(runner, commit, criterion=criterion)
    assert result.exit_code == 1
    assert "unknown criterion" in result.output
    assert not (locked / "progress.json").exists()


@pytest.mark.parametrize("verdict", ["maybe", "PASS", "", "passed"])
def test_judge_refuses_a_verdict_that_is_not_pass_or_fail(runner, locked, commit, verdict):
    result = judge(runner, commit, verdict=verdict)
    assert result.exit_code == 2
    assert not (locked / "progress.json").exists()


def test_judge_requires_a_role(runner, locked, commit):
    result = run(runner, "judge", "--criterion", "C1", "--verdict", "pass", "--evidence", "ok", "--commit", commit)
    assert result.exit_code == 2
    assert not (locked / "progress.json").exists()


# --- common -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["tick", "judge"])
def test_by_is_described_as_self_declared(runner, name):
    output = run(runner, name, "--help").output
    assert "self-declared" in output


def test_show_tick_and_judge_run_without_the_token(runner, locked, commit, monkeypatch):
    monkeypatch.delenv("LINEAR_API_TOKEN")
    assert tick(runner).exit_code == 0
    assert judge(runner, commit).exit_code == 0
    result = run(runner, "show", "--json")
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["todos"][0]["state"] == "done" and data["criteria"][0]["state"] == "pass"
    assert "LINEAR_API_TOKEN" not in result.output


def test_other_commands_still_require_the_token(runner, monkeypatch):
    monkeypatch.delenv("LINEAR_API_TOKEN")
    result = runner.invoke(main, ["list"])
    assert result.exit_code == 1
    assert "LINEAR_API_TOKEN is required" in result.output
