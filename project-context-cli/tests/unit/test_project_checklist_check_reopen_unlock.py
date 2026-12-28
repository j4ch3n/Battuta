"""`checklist check`, `reopen` and `unlock`: every failing reason, progress-only reopen, and the change route."""

from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
from subprocess import run as real_run

import pytest

from battuta_project.checklist_state import read_lock, read_progress, read_unlock, record_progress, write_lock
from battuta_project.cli import main
from battuta_project.git_repo import sanitized_git_env

MISSING_COMMIT = "d" * 40
SPEC = "# Spec v2\n\nBody.\n"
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


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


@pytest.fixture
def spec_dir(project):
    folder = project.root / "specs" / "demo"
    folder.mkdir(parents=True)
    (folder / "checklist.md").write_text(CHECKLIST, encoding="utf-8")
    (folder / "spec-v2.md").write_text(SPEC, encoding="utf-8")
    return folder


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


@pytest.fixture
def locked(spec_dir):
    write_lock(spec_dir, spec_version="v2", spec_sha256=sha(SPEC), checklist_sha256=sha(CHECKLIST), by="cos")
    return spec_dir


def judged(spec_dir, commit, *, criteria=("C1", "C2"), todos=("T1", "T2")):
    for criterion in criteria:
        record_progress(spec_dir, "criteria", criterion,
                        {"verdict": "pass", "evidence": f"ok {criterion}", "commit": commit}, by="reviewer")
    for todo in todos:
        record_progress(spec_dir, "todos", todo, {"done": True}, by="coder")


@pytest.fixture
def passing(locked, commit):
    judged(locked, commit)
    return locked


def run(runner, command, *args):
    return runner.invoke(main, ["checklist", command, "--project", "atlas-api", "--spec", "demo", *args])


def check(runner, *args):
    return run(runner, "check", *args)


def reopen(runner, *criteria, by="manager", extra=()):
    args = [arg for criterion in criteria for arg in ("--criterion", criterion)]
    return run(runner, "reopen", *args, "--by", by, *extra)


def unlock(runner, *, version="v3", by="cos"):
    return run(runner, "unlock", "--spec-version", version, "--by", by)


def relock(runner, folder, version="v3", *, by="cos"):
    """Lock again as the CLI caller does: the version's spec file and the checklist as they are on disk."""
    spec_file = folder / f"spec-{version}.md"
    if not spec_file.exists():
        spec_file.write_text(f"# Spec {version}\n", encoding="utf-8")
    return run(runner, "lock", "--spec-version", version, "--spec-sha256", sha(spec_file.read_text(encoding="utf-8")),
               "--checklist-sha256", sha((folder / "checklist.md").read_text(encoding="utf-8")), "--by", by)


def snapshot(folder: Path):
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def assert_who_and_when(by, at, expected):
    assert by == expected
    datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ")


def reasons_of(runner, *args):
    result = check(runner, "--json", *args)
    assert result.exit_code == 1, result.output
    return json.loads(result.output)["reasons"]


# --- check: success ---------------------------------------------------------------------------------------------

def test_check_passes_on_a_fully_passing_unchanged_locked_checklist(runner, passing):
    result = check(runner)
    assert result.exit_code == 0, result.output
    assert "v2" in result.output


def test_check_json_reports_ok_reasons_version_and_fingerprints(runner, passing):
    result = check(runner, "--json")
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {"ok": True, "reasons": [], "spec_version": "v2",
                                         "spec_sha256": sha(SPEC), "checklist_sha256": sha(CHECKLIST)}


def test_check_json_failure_lists_the_reasons_and_exits_1(runner, locked, commit):
    judged(locked, commit, criteria=("C1",), todos=("T1", "T2"))
    result = check(runner, "--json")
    assert result.exit_code == 1
    data = json.loads(result.output)
    assert data["ok"] is False and data["spec_version"] == "v2"
    assert len(data["reasons"]) == 1 and "C2" in data["reasons"][0]


def test_check_text_failure_lists_every_reason(runner, locked):
    result = check(runner)
    assert result.exit_code == 1
    for item in ("C1", "C2", "T1", "T2"):
        assert item in result.output


def test_a_later_spec_draft_does_not_fail_the_check(runner, passing):
    (passing / "spec-v3.md").write_text("# Spec v3 draft\n", encoding="utf-8")
    assert check(runner).exit_code == 0


# --- check: each failing reason ---------------------------------------------------------------------------------

def test_check_without_a_lock_fails(runner, spec_dir):
    reasons = reasons_of(runner)
    assert any("not locked" in reason for reason in reasons)


def test_check_without_a_lock_reports_no_version_or_fingerprints(runner, spec_dir):
    data = json.loads(check(runner, "--json").output)
    assert data["spec_version"] is None and data["spec_sha256"] is None and data["checklist_sha256"] is None


def test_check_with_an_incomplete_lock_fails(runner, spec_dir):
    (spec_dir / "lock.json").write_text(json.dumps({"spec_version": "v2"}), encoding="utf-8")
    reasons = reasons_of(runner)
    assert any("spec_sha256" in reason for reason in reasons)
    assert any("checklist_sha256" in reason for reason in reasons)


def test_check_with_the_locked_spec_file_missing_fails(runner, passing):
    (passing / "spec-v2.md").unlink()
    assert any("spec-v2.md" in reason and "missing" in reason for reason in reasons_of(runner))


def test_check_with_the_spec_file_changed_fails(runner, passing):
    (passing / "spec-v2.md").write_text(SPEC + "edit\n", encoding="utf-8")
    assert any("spec-v2.md" in reason and "changed" in reason for reason in reasons_of(runner))


def test_check_with_the_checklist_edited_after_lock_fails(runner, passing):
    (passing / "checklist.md").write_text(CHECKLIST + "\nextra line\n", encoding="utf-8")
    assert any("checklist.md" in reason and "changed" in reason for reason in reasons_of(runner))


def test_check_with_a_missing_checklist_file_fails(runner, passing):
    (passing / "checklist.md").unlink()
    assert any("checklist.md" in reason for reason in reasons_of(runner))


def test_check_with_a_duplicate_id_surfaces_the_parser_error(runner, passing):
    (passing / "checklist.md").write_text(CHECKLIST.replace("T2.", "T1."), encoding="utf-8")
    assert any("duplicate id T1" in reason for reason in reasons_of(runner))


def test_check_with_a_criterion_not_judged_fails(runner, locked, commit):
    judged(locked, commit, criteria=("C1",))
    reasons = reasons_of(runner)
    assert len(reasons) == 1 and "C2" in reasons[0] and "no verdict" in reasons[0]


def test_check_with_a_failed_criterion_fails(runner, passing, commit):
    record_progress(passing, "criteria", "C2", {"verdict": "fail", "evidence": "broken", "commit": commit}, by="reviewer")
    reasons = reasons_of(runner)
    assert len(reasons) == 1 and "C2" in reasons[0] and "fail" in reasons[0]


@pytest.mark.parametrize("evidence", ["", "   ", None])
def test_check_with_a_pass_without_evidence_fails(runner, passing, commit, evidence):
    fields = {"verdict": "pass", "commit": commit}
    if evidence is not None:
        fields["evidence"] = evidence
    record_progress(passing, "criteria", "C1", fields, by="reviewer")
    reasons = reasons_of(runner)
    assert len(reasons) == 1 and "C1" in reasons[0] and "evidence" in reasons[0]


def test_check_with_a_pass_without_a_commit_fails(runner, passing):
    record_progress(passing, "criteria", "C1", {"verdict": "pass", "evidence": "ok"}, by="reviewer")
    reasons = reasons_of(runner)
    assert len(reasons) == 1 and "C1" in reasons[0] and "commit" in reasons[0]


def test_check_with_a_pass_for_a_commit_not_in_the_repository_fails(runner, passing):
    record_progress(passing, "criteria", "C1", {"verdict": "pass", "evidence": "ok", "commit": MISSING_COMMIT},
                    by="reviewer")
    reasons = reasons_of(runner)
    assert len(reasons) == 1 and "C1" in reasons[0] and MISSING_COMMIT in reasons[0]


def test_check_with_a_todo_not_done_fails(runner, locked, commit):
    judged(locked, commit, todos=("T1",))
    reasons = reasons_of(runner)
    assert len(reasons) == 1 and "T2" in reasons[0]


def test_check_with_a_todo_recorded_not_done_fails(runner, passing):
    record_progress(passing, "todos", "T1", {"done": False}, by="coder")
    reasons = reasons_of(runner)
    assert len(reasons) == 1 and "T1" in reasons[0]


def test_check_with_a_stale_progress_id_fails(runner, passing, commit):
    record_progress(passing, "criteria", "C9", {"verdict": "pass", "evidence": "ok", "commit": commit}, by="reviewer")
    record_progress(passing, "todos", "T7", {"done": True}, by="coder")
    reasons = reasons_of(runner)
    assert len(reasons) == 1 and "C9" in reasons[0] and "T7" in reasons[0]


def test_check_with_a_reopened_criterion_fails(runner, passing):
    assert reopen(runner, "C1").exit_code == 0
    reasons = reasons_of(runner)
    assert len(reasons) == 1 and "C1" in reasons[0] and "reopened" in reasons[0]


def test_check_lists_every_reason_in_a_stable_order(runner, locked):
    (locked / "spec-v2.md").write_text("changed", encoding="utf-8")
    first = reasons_of(runner)
    assert reasons_of(runner) == first
    positions = [next(i for i, reason in enumerate(first) if marker in reason)
                 for marker in ("spec-v2.md", "C1", "C2", "T1", "T2")]
    assert positions == sorted(positions)


def test_check_writes_nothing(runner, passing):
    (passing / "spec-v3.md").write_text("draft", encoding="utf-8")
    before = snapshot(passing)
    before_siblings = sorted(p.name for p in passing.parent.iterdir())
    assert check(runner).exit_code == 0
    assert check(runner, "--json").exit_code == 0
    (passing / "spec-v2.md").write_text("changed", encoding="utf-8")
    before["spec-v2.md"] = b"changed"
    assert check(runner).exit_code == 1
    assert snapshot(passing) == before
    assert sorted(p.name for p in passing.parent.iterdir()) == before_siblings


# --- reopen -----------------------------------------------------------------------------------------------------

def test_reopen_before_lock_is_refused_and_writes_nothing(runner, spec_dir):
    result = reopen(runner, "C1")
    assert result.exit_code == 1
    assert "not locked" in result.output
    assert not (spec_dir / "progress.json").exists()


def test_reopen_of_an_unknown_criterion_is_refused_and_writes_nothing(runner, passing):
    before = snapshot(passing)
    result = reopen(runner, "C1", "C99")
    assert result.exit_code == 1
    assert "unknown criterion" in result.output and "C99" in result.output
    assert snapshot(passing) == before


@pytest.mark.parametrize("criterion", ["T1", "c1", "C0"])
def test_reopen_refuses_ids_that_are_not_criteria(runner, passing, criterion):
    before = snapshot(passing)
    assert reopen(runner, criterion).exit_code == 1
    assert snapshot(passing) == before


def test_reopen_of_a_criterion_never_judged_is_refused(runner, locked):
    result = reopen(runner, "C1")
    assert result.exit_code == 1
    assert "no verdict" in result.output
    assert not (locked / "progress.json").exists()


def test_reopen_of_an_already_reopened_criterion_is_refused(runner, passing):
    assert reopen(runner, "C1").exit_code == 0
    before = snapshot(passing)
    assert reopen(runner, "C1").exit_code == 1
    assert snapshot(passing) == before


def test_reopen_requires_a_criterion_and_a_role(runner, passing):
    assert run(runner, "reopen", "--by", "manager").exit_code == 2
    assert run(runner, "reopen", "--criterion", "C1").exit_code == 2
    assert run(runner, "reopen", "--criterion", "C1", "--by", " ").exit_code == 2


def test_reopen_keeps_the_prior_verdict_in_history_and_changes_only_the_named_criteria(runner, passing):
    before = read_progress(passing)
    result = reopen(runner, "C1", extra=("--reason", "commit abc changed the parser"))
    assert result.exit_code == 0, result.output
    after = read_progress(passing)
    assert after["todos"] == before["todos"]
    assert after["criteria"]["C2"] == before["criteria"]["C2"]
    entry = after["criteria"]["C1"]
    assert entry["verdict"] == "reopened"
    assert entry["reason"] == "commit abc changed the parser"
    assert_who_and_when(entry["by"], entry["at"], "manager")
    prior = before["criteria"]["C1"]
    assert entry["history"] == [{**prior, "reopened_by": "manager", "reopened_at": entry["at"]}]
    assert "evidence" not in entry and "commit" not in entry


def test_reopen_of_several_criteria_changes_each_and_names_them(runner, passing):
    result = reopen(runner, "C1", "C2", "C1")
    assert result.exit_code == 0, result.output
    criteria = read_progress(passing)["criteria"]
    assert criteria["C1"]["verdict"] == criteria["C2"]["verdict"] == "reopened"
    assert len(criteria["C1"]["history"]) == 1
    assert "C1" in result.output and "C2" in result.output


def test_a_fail_can_be_reopened_and_history_accumulates_across_rounds(runner, passing, commit):
    assert reopen(runner, "C1").exit_code == 0
    record_progress(passing, "criteria", "C1", {"verdict": "fail", "evidence": "broken", "commit": commit}, by="reviewer")
    assert reopen(runner, "C1", by="manager-2").exit_code == 0
    entry = read_progress(passing)["criteria"]["C1"]
    assert [h["verdict"] for h in entry["history"]] == ["pass", "fail"]
    assert entry["by"] == "manager-2"


def test_a_judgement_after_reopen_keeps_the_history(runner, passing, commit):
    assert reopen(runner, "C1").exit_code == 0
    record_progress(passing, "criteria", "C1", {"verdict": "pass", "evidence": "again", "commit": commit}, by="reviewer")
    entry = read_progress(passing)["criteria"]["C1"]
    assert entry["verdict"] == "pass" and entry["evidence"] == "again"
    assert [h["verdict"] for h in entry["history"]] == ["pass"]


def test_reopen_writes_only_progress_json(runner, passing):
    before = snapshot(passing)
    assert reopen(runner, "C2").exit_code == 0
    after = snapshot(passing)
    assert {name for name in after if after[name] != before.get(name)} == {"progress.json"}
    assert set(after) == set(before)
    assert after["lock.json"] == before["lock.json"] and after["checklist.md"] == before["checklist.md"]


def test_reopen_makes_the_open_criterion_show_as_left(runner, passing):
    assert reopen(runner, "C1").exit_code == 0
    data = json.loads(run(runner, "show", "--json").output)
    assert data["left"]["criteria"] == ["C1"]


# --- unlock -----------------------------------------------------------------------------------------------------

def test_unlock_without_a_lock_is_refused_and_writes_nothing(runner, spec_dir):
    result = unlock(runner)
    assert result.exit_code == 1
    assert "not locked" in result.output
    assert not (spec_dir / "lock.json").exists() and not (spec_dir / "history").exists()
    assert not (spec_dir / "unlock.json").exists()


def test_unlock_to_the_same_version_is_refused_and_writes_nothing(runner, passing):
    before = snapshot(passing)
    result = unlock(runner, version="v2")
    assert result.exit_code == 1
    assert "v2" in result.output
    assert snapshot(passing) == before
    assert not (passing / "history").exists()


@pytest.mark.parametrize("bad", ["3", "version3", "v0", "v03", "v3.1", "v-3", "../v3", "v3/x"])
def test_unlock_to_an_invalid_version_token_is_refused_and_writes_nothing(runner, passing, bad):
    before = snapshot(passing)
    result = unlock(runner, version=bad)
    assert result.exit_code == 1, result.output
    assert snapshot(passing) == before
    assert not (passing / "history").exists()


def test_unlock_requires_a_version_and_a_role_and_takes_no_fingerprints(runner, passing):
    full = ["--spec-version", "v3", "--by", "cos"]
    for index in range(0, len(full), 2):
        assert run(runner, "unlock", *full[:index], *full[index + 2:]).exit_code == 2
    for option in ("--spec-sha256", "--checklist-sha256"):
        result = run(runner, "unlock", *full, option, "a" * 64)
        assert result.exit_code == 2 and "No such option" in result.output
    help_text = run(runner, "unlock", "--help").output
    assert "--spec-sha256" not in help_text and "--checklist-sha256" not in help_text
    assert (passing / "lock.json").exists()


def test_unlock_records_the_target_who_and_when_and_removes_the_lock(runner, passing):
    result = unlock(runner, by="cos-2")
    assert result.exit_code == 0, result.output
    assert "v3" in result.output and "cos-2" in result.output
    assert not (passing / "lock.json").exists()
    record = read_unlock(passing)
    assert set(record) == {"target_version", "archived_to", "unlocked_by", "unlocked_at"}
    assert record["target_version"] == "v3"
    assert_who_and_when(record["unlocked_by"], record["unlocked_at"], "cos-2")
    assert re.fullmatch(r"history/\d{8}T\d{6}Z-v2", record["archived_to"])


def test_unlock_archives_the_lock_progress_and_checklist_under_history(runner, passing):
    old = {name: (passing / name).read_bytes() for name in ("lock.json", "progress.json", "checklist.md")}
    assert unlock(runner).exit_code == 0
    archives = list((passing / "history").iterdir())
    assert len(archives) == 1
    assert re.fullmatch(r"\d{8}T\d{6}Z-v2", archives[0].name)
    assert {p.name: p.read_bytes() for p in archives[0].iterdir()} == old
    assert read_unlock(passing)["archived_to"] == f"history/{archives[0].name}"


def test_unlock_keeps_progress_and_the_spec_files_as_they_were(runner, passing):
    before = snapshot(passing)
    assert unlock(runner).exit_code == 0
    after = snapshot(passing)
    for name in ("progress.json", "checklist.md", "spec-v2.md"):
        assert after[name] == before[name]
    assert "lock.json" not in after and "unlock.json" in after


def test_unlock_without_progress_archives_the_lock_and_checklist_only(runner, locked):
    assert unlock(runner).exit_code == 0
    archive = next((locked / "history").iterdir())
    assert sorted(p.name for p in archive.iterdir()) == ["checklist.md", "lock.json"]
    assert not (locked / "progress.json").exists()


def test_each_unlock_keeps_every_earlier_archive(runner, passing):
    assert unlock(runner, version="v3").exit_code == 0
    assert relock(runner, passing, "v3").exit_code == 0
    assert unlock(runner, version="v4").exit_code == 0
    archives = sorted(p.name for p in (passing / "history").iterdir())
    assert [name.split("-", 1)[1] for name in archives] == ["v2", "v3"]


def test_unlock_in_the_same_second_does_not_overwrite_an_archive(runner, passing, monkeypatch):
    monkeypatch.setattr("battuta_project.checklist_unlock.utc_now", lambda: "2026-12-28T10:00:00Z")
    taken = passing / "history" / "20261228T100000Z-v2"
    taken.mkdir(parents=True)
    (taken / "marker").write_text("earlier", encoding="utf-8")
    assert unlock(runner).exit_code == 0
    assert (taken / "marker").read_text(encoding="utf-8") == "earlier"
    assert read_unlock(passing)["archived_to"] == "history/20261228T100000Z-v2-2"
    assert (passing / "history" / "20261228T100000Z-v2-2" / "lock.json").is_file()


def test_a_second_pending_unlock_to_another_version_is_refused(runner, passing):
    (passing / "unlock.json").write_text(json.dumps(
        {"target_version": "v9", "archived_to": "history/x", "unlocked_by": "cos", "unlocked_at": "2026-12-28T10:00:00Z"}),
        encoding="utf-8")
    before = snapshot(passing)
    result = unlock(runner, version="v3")
    assert result.exit_code == 1 and "v9" in result.output
    assert snapshot(passing) == before and not (passing / "history").exists()


def fail_writes_named(monkeypatch, name):
    """Make every atomic write whose target file is ``name`` fail, in both modules that write files."""
    import battuta_project.checklist_state as state
    import battuta_project.checklist_unlock as relock_module
    real = state.atomic_write

    def maybe(path, text):
        if Path(path).name == name:
            raise OSError("disk full")
        return real(path, text)

    monkeypatch.setattr(state, "atomic_write", maybe)
    monkeypatch.setattr(relock_module, "atomic_write", maybe)


def fail_lock_removal(monkeypatch, name):
    import battuta_project.checklist_unlock as relock_module

    def broken(path):
        raise OSError("read-only file system")

    monkeypatch.setattr(relock_module, "_remove", broken)


@pytest.mark.parametrize("step, fail", [
    ("archive of lock.json", lambda m: fail_writes_named(m, "lock.json")),
    ("archive of progress.json", lambda m: fail_writes_named(m, "progress.json")),
    ("archive of checklist.md", lambda m: fail_writes_named(m, "checklist.md")),
    ("write of unlock.json", lambda m: fail_writes_named(m, "unlock.json")),
    ("removal of lock.json", lambda m: fail_lock_removal(m, "lock.json")),
])
def test_a_failure_at_any_step_leaves_the_spec_locked_and_no_partial_archive(runner, passing, step, fail):
    before = snapshot(passing)
    with pytest.MonkeyPatch.context() as patch:
        fail(patch)
        result = unlock(runner)
    assert result.exit_code == 1, step
    assert "still locked" in result.output
    assert snapshot(passing) == before, step
    assert not (passing / "history").exists(), step
    assert check(runner).exit_code == 0


def test_a_failed_unlock_restores_an_earlier_pending_record(runner, passing):
    assert unlock(runner).exit_code == 0
    assert relock(runner, passing, "v3").exit_code == 0
    pending = {"target_version": "v4", "archived_to": "history/none", "unlocked_by": "cos",
               "unlocked_at": "2026-12-28T10:00:00Z"}
    (passing / "unlock.json").write_text(json.dumps(pending), encoding="utf-8")
    before = snapshot(passing)
    with pytest.MonkeyPatch.context() as patch:
        fail_lock_removal(patch, "lock.json")
        assert unlock(runner, version="v4").exit_code == 1
    assert snapshot(passing) == before


def test_a_failure_to_create_the_archive_leaves_history_alone(runner, passing):
    (passing / "history").write_text("not a directory", encoding="utf-8")
    before = snapshot(passing)
    result = unlock(runner)
    assert result.exit_code == 1 and "still locked" in result.output
    assert snapshot(passing) == before


def test_after_unlock_check_fails_with_the_unlocked_reason_and_every_item_open(runner, passing):
    assert unlock(runner).exit_code == 0
    reasons = reasons_of(runner)
    assert reasons[0] == "unlocked: lock to the new version to continue"
    assert not any("not locked" in reason for reason in reasons)
    for item in ("C1", "C2", "T1", "T2"):
        assert any(item in reason for reason in reasons[1:])
    data = json.loads(check(runner, "--json").output)
    assert data["spec_version"] is None


def test_after_unlock_check_lists_its_other_reasons_too(runner, passing):
    assert unlock(runner).exit_code == 0
    (passing / "checklist.md").unlink()
    reasons = reasons_of(runner)
    assert reasons[0].startswith("unlocked:") and any("checklist.md" in reason for reason in reasons[1:])


def test_after_unlock_tick_judge_and_reopen_are_refused_and_write_nothing(runner, passing, commit):
    assert unlock(runner).exit_code == 0
    before = snapshot(passing)
    tick = run(runner, "tick", "--todo", "T1", "--by", "coder")
    judge = run(runner, "judge", "--criterion", "C1", "--verdict", "pass", "--evidence", "ok", "--commit", commit,
                "--by", "reviewer")
    for result in (tick, judge, reopen(runner, "C1")):
        assert result.exit_code == 1 and "not locked" in result.output
    assert snapshot(passing) == before


def test_after_unlock_show_says_unlocked_and_marks_every_item_open(runner, passing):
    assert unlock(runner, by="cos-2").exit_code == 0
    data = json.loads(run(runner, "show", "--json").output)
    assert data["locked"] is False and data["lock"] is None and data["unlock"]["target_version"] == "v3"
    assert [v["state"] for v in data["todos"] + data["criteria"]] == ["open"] * 4
    assert all(set(v) == {"id", "text", "state"} for v in data["todos"] + data["criteria"])
    assert data["left"] == {"todos": ["T1", "T2"], "criteria": ["C1", "C2"]}
    text = run(runner, "show").output
    assert "unlocked since v3" in text and "cos-2" in text
    assert "[pass]" not in text and "[done]" not in text


def test_unlock_does_not_decide_the_owner_confirmed_it(runner, passing):
    """The command takes no confirmation flag: owner confirmation is carried by the instructions, not the code."""
    assert "confirm" not in run(runner, "unlock", "--help").output.lower().split("options:")[1]


# --- who and when, token ----------------------------------------------------------------------------------------

def test_reopen_and_unlock_describe_by_as_self_declared(runner):
    for name in ("reopen", "unlock"):
        assert "self-declared" in run(runner, name, "--help").output


def test_check_reopen_and_unlock_run_without_the_token(runner, passing, monkeypatch):
    monkeypatch.delenv("LINEAR_API_TOKEN")
    assert check(runner).exit_code == 0
    assert reopen(runner, "C1").exit_code == 0
    assert check(runner).exit_code == 1
    result = unlock(runner)
    assert result.exit_code == 0, result.output
    assert "LINEAR_API_TOKEN" not in result.output


def test_other_commands_still_require_the_token(runner, monkeypatch):
    monkeypatch.delenv("LINEAR_API_TOKEN")
    result = runner.invoke(main, ["list"])
    assert result.exit_code == 1
    assert "LINEAR_API_TOKEN is required" in result.output


# --- lock after unlock: version order and carried progress ---------------------------------------------------------

def edited(folder, old, new):
    path = folder / "checklist.md"
    path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


@pytest.fixture
def unlocked(passing, runner):
    assert unlock(runner).exit_code == 0
    return passing


def test_lock_after_unlock_refuses_an_older_version_and_writes_nothing(runner, passing):
    assert unlock(runner, version="v4").exit_code == 0
    before = snapshot(passing)
    result = relock(runner, passing, "v3")
    assert result.exit_code == 1 and "v4" in result.output and "v3" in result.output
    assert {k: v for k, v in snapshot(passing).items() if k != "spec-v3.md"} == before
    assert not (passing / "lock.json").exists()


@pytest.mark.parametrize("version", ["v4", "v5", "v10"])
def test_lock_after_unlock_accepts_the_target_or_a_newer_version(runner, passing, version):
    assert unlock(runner, version="v4").exit_code == 0
    result = relock(runner, passing, version)
    assert result.exit_code == 0, result.output
    assert read_lock(passing)["spec_version"] == version
    assert not (passing / "unlock.json").exists()


def test_versions_are_compared_by_number_not_by_text(runner, passing):
    assert unlock(runner, version="v9").exit_code == 0
    assert relock(runner, passing, "v10").exit_code == 0


@pytest.mark.parametrize("bad", ["latest", "3", "v0", "v3.1", "V4"])
def test_lock_after_unlock_refuses_a_version_that_is_not_a_valid_token(runner, unlocked, bad):
    result = run(runner, "lock", "--spec-version", bad, "--spec-sha256", "a" * 64, "--checklist-sha256", "b" * 64,
                 "--by", "cos")
    assert result.exit_code == 1 and "v<number>" in result.output
    assert not (unlocked / "lock.json").exists() and (unlocked / "unlock.json").exists()


def test_a_first_lock_accepts_any_token_and_a_locked_spec_refuses_another_lock(runner, locked):
    assert relock(runner, locked, "v7").exit_code == 1  # lock.json exists
    (locked / "lock.json").unlink()
    assert relock(runner, locked, "v1").exit_code == 0  # no unlock.json: a first lock, unchanged


def test_lock_removes_unlock_json_as_its_last_step(runner, unlocked, monkeypatch):
    import battuta_project.checklist_unlock as relock_module
    seen = {}
    real = relock_module._remove

    def spy(path):
        seen["lock_present"] = (path.parent / "lock.json").exists()
        seen["progress_present"] = (path.parent / "progress.json").exists()
        real(path)

    monkeypatch.setattr(relock_module, "_remove", spy)
    assert relock(runner, unlocked).exit_code == 0
    assert seen == {"lock_present": True, "progress_present": True}
    assert not (unlocked / "unlock.json").exists()


def test_a_failed_unlock_json_removal_is_reported_and_the_spec_is_locked(runner, unlocked):
    with pytest.MonkeyPatch.context() as patch:
        fail_lock_removal(patch, "unlock.json")
        result = relock(runner, unlocked)
    assert result.exit_code == 1 and "unlock.json could not be removed" in result.output
    assert read_lock(unlocked)["spec_version"] == "v3"


def test_a_failed_lock_write_restores_progress_and_keeps_the_pending_unlock(runner, unlocked):
    edited(unlocked, "Second criterion.", "Second criterion, reworded.")
    before = snapshot(unlocked)
    (unlocked / "spec-v3.md").write_text("# Spec v3\n", encoding="utf-8")
    before["spec-v3.md"] = b"# Spec v3\n"
    with pytest.MonkeyPatch.context() as patch:
        fail_writes_named(patch, "lock.json")
        result = relock(runner, unlocked)
    assert result.exit_code == 1
    assert snapshot(unlocked) == before


def test_carry_over_keeps_unchanged_passes_and_drops_changed_and_new_items(runner, passing):
    archived_progress = read_progress(passing)
    assert unlock(runner).exit_code == 0
    edited(passing, "Second criterion.", "Second criterion, reworded.")
    edited(passing, "Second todo.", "Second todo, reworded.")
    result = relock(runner, passing)
    assert result.exit_code == 0, result.output
    archive = read_unlock_archive(passing, archived_progress)
    progress = read_progress(passing)
    assert set(progress["criteria"]) == {"C1"} and set(progress["todos"]) == {"T1"}
    assert progress["criteria"]["C1"] == {**archived_progress["criteria"]["C1"], "carried_from": archive}
    assert progress["todos"]["T1"] == {**archived_progress["todos"]["T1"], "carried_from": archive}
    reasons = reasons_of(runner)
    assert len(reasons) == 2 and any("C2" in r for r in reasons) and any("T2" in r for r in reasons)


def read_unlock_archive(folder, archived_progress):
    """The archive directory the carry-over names, checked to hold the progress that was carried from."""
    (archive,) = (folder / "history").iterdir()
    assert json.loads((archive / "progress.json").read_text(encoding="utf-8")) == archived_progress
    return f"history/{archive.name}"


def test_a_new_and_a_removed_item_never_keep_a_pass(runner, passing):
    assert unlock(runner).exit_code == 0
    path = passing / "checklist.md"
    path.write_text(path.read_text(encoding="utf-8")
                    .replace("C2. Second criterion.\n", "C3. Third criterion.\n")
                    .replace("T2. Second todo.\n", "T2. Second todo.\nT3. Third todo.\n"), encoding="utf-8")
    assert relock(runner, passing).exit_code == 0
    progress = read_progress(passing)
    assert set(progress["criteria"]) == {"C1"} and set(progress["todos"]) == {"T1", "T2"}
    assert [v["state"] for v in json.loads(run(runner, "show", "--json").output)["criteria"]] == ["pass", "open"]


def test_a_reopened_criterion_stays_reopened_through_the_relock(runner, passing):
    assert reopen(runner, "C1").exit_code == 0
    assert unlock(runner).exit_code == 0
    assert relock(runner, passing).exit_code == 0
    entry = read_progress(passing)["criteria"]["C1"]
    assert entry["verdict"] == "reopened" and len(entry["history"]) == 1 and entry["carried_from"].startswith("history/")
    reasons = reasons_of(runner)
    assert len(reasons) == 1 and "C1" in reasons[0] and "reopened" in reasons[0]


def test_an_unchanged_checklist_carries_everything_so_the_check_passes_again(runner, passing):
    assert unlock(runner).exit_code == 0
    assert relock(runner, passing).exit_code == 0
    assert check(runner).exit_code == 0


def test_carried_entries_can_be_judged_again_and_reopened(runner, passing, commit):
    assert unlock(runner).exit_code == 0
    assert relock(runner, passing).exit_code == 0
    assert reopen(runner, "C2").exit_code == 0
    record_progress(passing, "criteria", "C2", {"verdict": "pass", "evidence": "again", "commit": commit}, by="reviewer")
    assert "carried_from" not in read_progress(passing)["criteria"]["C2"]
    assert check(runner).exit_code == 0


def test_lock_with_a_missing_archive_is_refused_and_writes_nothing(runner, unlocked):
    shutil.rmtree(unlocked / "history")
    before = snapshot(unlocked)
    result = relock(runner, unlocked)
    assert result.exit_code == 1 and "archive" in result.output
    after = snapshot(unlocked)
    assert not (unlocked / "lock.json").exists()
    assert {k: v for k, v in after.items() if k != "spec-v3.md"} == before


@pytest.mark.parametrize("damage", ["checklist.md", "progress.json"])
def test_lock_with_an_unreadable_archive_is_refused_and_writes_nothing(runner, unlocked, damage):
    (archive,) = (unlocked / "history").iterdir()
    if damage == "checklist.md":
        (archive / damage).unlink()
    else:
        (archive / damage).write_text("{not json", encoding="utf-8")
    before = snapshot(unlocked)
    result = relock(runner, unlocked)
    assert result.exit_code == 1 and "cannot carry progress over" in result.output
    after = snapshot(unlocked)
    assert not (unlocked / "lock.json").exists() and (unlocked / "unlock.json").exists()
    assert after["progress.json"] == before["progress.json"]


@pytest.mark.parametrize("archived_to", ["../escape", "history/../x", "history/a/b", "/etc", "history"])
def test_an_unlock_record_naming_an_archive_outside_history_is_refused(runner, unlocked, archived_to):
    record = read_unlock(unlocked)
    (unlocked / "unlock.json").write_text(json.dumps({**record, "archived_to": archived_to}), encoding="utf-8")
    result = relock(runner, unlocked)
    assert result.exit_code == 1 and "history/" in result.output
    assert not (unlocked / "lock.json").exists()


def test_a_malformed_unlock_record_is_refused_by_lock_and_check_reports_it(runner, unlocked):
    (unlocked / "unlock.json").write_text("{not json", encoding="utf-8")
    assert relock(runner, unlocked).exit_code == 1
    assert not (unlocked / "lock.json").exists()
    assert any("unlock.json" in reason for reason in reasons_of(runner))


def test_who_and_when_of_the_new_lock_are_recorded(runner, unlocked):
    result = relock(runner, unlocked, by="cos-3")
    assert result.exit_code == 0, result.output
    lock = read_lock(unlocked)
    assert_who_and_when(lock["locked_by"], lock["locked_at"], "cos-3")
