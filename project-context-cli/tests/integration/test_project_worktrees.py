"""Worktree commands against a real temporary git checkout."""

import json
import os
import shutil
import subprocess
from unittest.mock import patch

from click.testing import CliRunner
import pytest

from battuta_project.cli import main
from battuta_project.registry import ProjectRegistry

pytestmark = pytest.mark.integration


@pytest.fixture
def project(home, monkeypatch):
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    # Hermetic git: hooks export GIT_DIR/GIT_INDEX_FILE, and user/system config must not leak in.
    for key in [key for key in os.environ if key.startswith("GIT_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("LINEAR_API_TOKEN", "test-token")
    return ProjectRegistry().init("atlas-api")


@pytest.fixture
def run_cli(project):
    def run(*args, ok=True):
        result = CliRunner().invoke(main, ["worktree", *args])
        assert (result.exit_code == 0) == ok, result.output
        return result.output
    return run


def git_output(path, *args):
    return subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True).stdout


def test_create_places_worktree_under_project_on_agent_branch(project, run_cli):
    run_cli("create", "atlas-api", "fix-login")
    path = project.root / "worktrees" / "fix-login"
    assert (path / ".git").exists()
    assert git_output(path, "branch", "--show-current").strip() == "agent/fix-login"
    assert git_output(project.code, "status", "--porcelain") == ""


@pytest.mark.parametrize("name", ["../escape", "Upper", "a b", "-lead", "double--hyphen"],
                         ids=["traversal", "uppercase", "space", "leading-hyphen", "double-hyphen"])
def test_create_rejects_bad_names(run_cli, name):
    run_cli("create", "atlas-api", "--", name, ok=False)


def test_create_rejects_existing_worktree(run_cli):
    run_cli("create", "atlas-api", "one")
    run_cli("create", "atlas-api", "one", ok=False)


def test_list_reports_only_managed_worktrees_with_dirty_state(project, run_cli):
    run_cli("create", "atlas-api", "clean-one")
    run_cli("create", "atlas-api", "dirty-one", "--branch", "custom/dirty")
    (project.root / "worktrees" / "dirty-one" / "x.txt").write_text("x")
    listed = {w["name"]: w for w in json.loads(run_cli("list", "atlas-api", "--json"))["worktrees"]}
    assert set(listed) == {"clean-one", "dirty-one"}
    assert (listed["clean-one"]["dirty"], listed["dirty-one"]["dirty"]) == (False, True)
    assert listed["dirty-one"]["branch"] == "custom/dirty"


def test_delete_refuses_dirty_unless_forced_and_keeps_branch(project, run_cli):
    run_cli("create", "atlas-api", "wip")
    path = project.root / "worktrees" / "wip"
    (path / "x.txt").write_text("x")
    run_cli("delete", "atlas-api", "wip", ok=False)
    assert path.exists()
    run_cli("delete", "atlas-api", "wip", "--force")
    assert not path.exists()
    assert "agent/wip" in git_output(project.code, "branch", "--list", "agent/wip")
    assert json.loads(run_cli("list", "atlas-api", "--json")) == {"worktrees": []}


def test_unknown_project_and_missing_worktree_fail(run_cli):
    run_cli("create", "missing", "x", ok=False)
    run_cli("delete", "atlas-api", "nothing", ok=False)


def _commit_file(path, filename: str, content: str, message: str = "work") -> str:
    (path / filename).write_text(content, encoding="utf-8")
    git = ["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "add", filename], check=True)
    subprocess.run([*git, "commit", "-q", "-m", message], check=True)
    return git_output(path, "rev-parse", "HEAD").strip()


def test_untracked_existing_code_dir_auto_initializes_for_worktree_and_github_link(project, run_cli):
    shutil.rmtree(project.code / ".git")
    assert not (project.code / ".git").exists()
    run_cli("create", "atlas-api", "auto-init")
    assert (project.code / ".git").exists()
    assert (project.root / "worktrees" / "auto-init" / ".git").exists()

    result = CliRunner().invoke(main, ["github", "link", "atlas-api", "https://github.com/team/atlas-api"])
    assert result.exit_code == 0, result.output
    assert git_output(project.code, "remote", "get-url", "origin").strip() == "https://github.com/team/atlas-api"

    result = CliRunner().invoke(main, ["github", "link", "atlas-api", "git@github.com:team/atlas-api.git"])
    assert result.exit_code == 0, result.output
    assert git_output(project.code, "remote", "get-url", "origin").strip() == "git@github.com:team/atlas-api.git"


@pytest.mark.parametrize("method", ["squash", "merge", "rebase"])
def test_local_worktree_merge_integrates_into_code_and_deletes_worktree(project, run_cli, method):
    run_cli("create", "atlas-api", f"feat-{method}")
    wt = project.root / "worktrees" / f"feat-{method}"
    head = _commit_file(wt, f"{method}.txt", f"from {method}\n", f"add {method}")
    output = run_cli("merge", "atlas-api", f"feat-{method}", "--match-head-commit", head, "--method", method)
    assert "locally" in output
    assert not wt.exists()
    assert (project.code / f"{method}.txt").read_text(encoding="utf-8") == f"from {method}\n"
    assert git_output(project.code, "status", "--porcelain") == ""


def test_local_worktree_merge_refuses_mismatch_dirty_and_conflicts(project, run_cli):
    run_cli("create", "atlas-api", "fix-a")
    wt = project.root / "worktrees" / "fix-a"
    head = _commit_file(wt, "shared.txt", "from worktree\n")

    # Wrong commit SHA
    run_cli("merge", "atlas-api", "fix-a", "--match-head-commit", "0000000", ok=False)
    assert wt.exists()

    # Dirty worktree
    (wt / "untracked.txt").write_text("dirty")
    run_cli("merge", "atlas-api", "fix-a", "--match-head-commit", head, ok=False)
    (wt / "untracked.txt").unlink()

    # Dirty code/
    (project.code / "dirty.txt").write_text("dirty")
    run_cli("merge", "atlas-api", "fix-a", "--match-head-commit", head, ok=False)
    (project.code / "dirty.txt").unlink()

    # Merge conflict aborts cleanly without leaving conflict markers
    _commit_file(project.code, "shared.txt", "from main\n")
    run_cli("merge", "atlas-api", "fix-a", "--match-head-commit", head, "--method", "merge", ok=False)
    assert wt.exists()
    assert git_output(project.code, "status", "--porcelain") == ""


def test_remote_worktree_merge_uses_gh_pr_merge_when_checks_pass(project, run_cli):
    CliRunner().invoke(main, ["github", "link", "atlas-api", "https://github.com/team/atlas-api"])
    run_cli("create", "atlas-api", "fix-pr")
    wt = project.root / "worktrees" / "fix-pr"
    head = _commit_file(wt, "pr.txt", "hello\n")

    pr_payload = json.dumps({
        "number": 42,
        "url": "https://github.com/team/atlas-api/pull/42",
        "state": "OPEN",
        "headRefOid": head,
        "statusCheckRollup": [{"name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"}],
    })
    calls: list[list[str]] = []

    def fake_gh(args, **kwargs):
        calls.append(args)
        if args[:3] == ["gh", "pr", "view"]:
            return subprocess.CompletedProcess(args, 0, pr_payload, "")
        return subprocess.CompletedProcess(args, 0, "", "")

    with patch("battuta_project.worktrees._run_gh", side_effect=fake_gh), patch("battuta_project.worktrees._sync_checkout"):
        output = run_cli("merge", "atlas-api", "fix-pr", "--match-head-commit", head)
    assert "PR #42" in output
    assert not wt.exists()
    assert ["gh", "pr", "merge", "42", "--squash", "--match-head-commit", head] in calls


@pytest.mark.parametrize("rollup, state, head_override, expected", [
    ([], "OPEN", None, "no status checks"),
    ([{"name": "ci", "status": "IN_PROGRESS", "conclusion": ""}], "OPEN", None, "not green"),
    ([{"name": "ci", "status": "COMPLETED", "conclusion": "FAILURE"}], "OPEN", None, "not green"),
    ([{"name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"}], "MERGED", None, "not open"),
    ([{"name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"}], "OPEN", "deadbeef", "does not match"),
], ids=["no-checks", "pending-check", "failed-check", "closed-pr", "head-mismatch"])
def test_remote_worktree_merge_refuses_unready_pr(project, run_cli, rollup, state, head_override, expected):
    CliRunner().invoke(main, ["github", "link", "atlas-api", "https://github.com/team/atlas-api"])
    run_cli("create", "atlas-api", "bad-pr")
    wt = project.root / "worktrees" / "bad-pr"
    head = _commit_file(wt, "pr.txt", "hello\n")
    pr_payload = json.dumps({
        "number": 7,
        "url": "https://github.com/team/atlas-api/pull/7",
        "state": state,
        "headRefOid": head_override or head,
        "statusCheckRollup": rollup,
    })

    def fake_gh(args, **kwargs):
        return subprocess.CompletedProcess(args, 0, pr_payload, "")

    with patch("battuta_project.worktrees._run_gh", side_effect=fake_gh):
        output = run_cli("merge", "atlas-api", "bad-pr", "--match-head-commit", head, ok=False)
    assert expected in output
    assert wt.exists()
