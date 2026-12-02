"""Git worktrees of a project's checkout, kept under the project's managed folder."""

import json
from pathlib import Path
import re
from subprocess import run as _run_gh

import click

from .git_repo import ensure_git_repo, git_identity_args, origin_remote, run_git
from .models import ProjectContext

NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
MERGE_METHODS = ("squash", "merge", "rebase")
_PASSING_CONCLUSIONS = frozenset({"SUCCESS", "NEUTRAL", "SKIPPED"})


def _git(directory: Path, *args: str) -> str:
    return run_git(directory, *args).stdout


def _gh(directory: Path, *args: str) -> str:
    try:
        result = _run_gh(["gh", *args], cwd=directory, capture_output=True, text=True)
    except FileNotFoundError as error:
        raise click.ClickException("GitHub CLI 'gh' was not found; install it and run gh auth login.") from error
    except OSError as error:
        raise click.ClickException(f"gh could not run: {error}") from error
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit {result.returncode}"
        raise click.ClickException(f"gh {' '.join(args[:2])} failed: {detail}")
    return result.stdout


def worktrees_root(project: ProjectContext) -> Path:
    return project.root / "worktrees"


def _path(project: ProjectContext, name: str) -> Path:
    if not NAME.fullmatch(name):
        raise click.ClickException("Worktree name must be lowercase kebab-case (letters, numbers, single hyphens)")
    return worktrees_root(project) / name


def create(project: ProjectContext, name: str, *, branch: str | None = None, base: str | None = None) -> tuple[Path, str]:
    path = _path(project, name)
    if path.exists():
        raise click.ClickException(f"Worktree already exists: {path}")
    ensure_git_repo(project.code)
    branch = branch or f"agent/{name}"
    worktrees_root(project).mkdir(exist_ok=True)
    _git(project.code, "worktree", "add", "-b", branch, str(path), *([base] if base else []))
    return path, branch


def delete(project: ProjectContext, name: str, *, force: bool = False) -> Path:
    path = _path(project, name)
    if not path.is_dir():
        raise click.ClickException(f"No such worktree: {path}")
    if not force and _git(path, "status", "--porcelain").strip():
        raise click.ClickException(f"Worktree has uncommitted changes: {path}; commit them or pass --force to discard.")
    _git(project.code, "worktree", "remove", "--force", str(path))
    _git(project.code, "worktree", "prune")
    return path


def listing(project: ProjectContext) -> list[dict]:
    """Worktrees under the project's worktrees folder, as `{name, path, branch, dirty}`."""
    ensure_git_repo(project.code)
    found = []
    root = worktrees_root(project).resolve()
    for block in _git(project.code, "worktree", "list", "--porcelain").split("\n\n"):
        fields = dict(line.split(" ", 1) for line in block.splitlines() if " " in line)
        path = Path(fields.get("worktree", "")).resolve()
        if path.parent != root:
            continue
        found.append({
            "name": path.name,
            "path": str(path),
            "branch": fields.get("branch", "(detached)").removeprefix("refs/heads/"),
            "dirty": bool(path.is_dir() and _git(path, "status", "--porcelain").strip()),
        })
    return found


def _verify_pr_checks(checks: list[dict]) -> None:
    if not checks:
        raise click.ClickException("PR has no status checks; merge conditions are not met.")
    problems: list[str] = []
    for check in checks:
        label = check.get("name") or check.get("context") or "check"
        if "conclusion" in check or "status" in check:
            status = (check.get("status") or "").upper()
            conclusion = (check.get("conclusion") or "").upper()
            if status != "COMPLETED":
                problems.append(f"{label} ({status or 'PENDING'})")
            elif conclusion not in _PASSING_CONCLUSIONS:
                problems.append(f"{label} ({conclusion or 'UNKNOWN'})")
        else:
            state = (check.get("state") or "").upper()
            if state != "SUCCESS":
                problems.append(f"{label} ({state or 'PENDING'})")
    if problems:
        raise click.ClickException(f"PR checks are not green: {', '.join(problems)}")


def _sync_checkout(code: Path) -> None:
    if not _git(code, "status", "--porcelain").strip():
        run_git(code, "pull", "--ff-only", check=False)


def _merge_via_pr(project: ProjectContext, name: str, branch: str, head: str, method: str) -> dict[str, str]:
    raw = _gh(project.code, "pr", "view", branch, "--json", "number,url,state,headRefOid,statusCheckRollup")
    try:
        pr = json.loads(raw)
    except ValueError as error:
        raise click.ClickException(f"Could not parse gh pr view output: {error}") from error
    if (pr.get("state") or "").upper() != "OPEN":
        raise click.ClickException(f"PR #{pr.get('number')} for branch {branch} is not open (state: {pr.get('state')}).")
    pr_head = pr.get("headRefOid") or ""
    if pr_head != head:
        raise click.ClickException(
            f"PR #{pr.get('number')} head ({pr_head}) does not match worktree HEAD ({head}); push or re-verify before merging."
        )
    _verify_pr_checks(pr.get("statusCheckRollup") or [])
    number = str(pr["number"])
    _gh(project.code, "pr", "merge", number, f"--{method}", "--match-head-commit", head)
    path = delete(project, name)
    _sync_checkout(project.code)
    return {
        "mode": "pr",
        "branch": branch,
        "head": head,
        "method": method,
        "pr": number,
        "url": str(pr.get("url") or ""),
        "worktree": str(path),
    }


def _merge_locally(project: ProjectContext, name: str, path: Path, branch: str, head: str, method: str) -> dict[str, str]:
    if _git(project.code, "status", "--porcelain").strip():
        raise click.ClickException(f"Project checkout has uncommitted changes: {project.code}")
    target = _git(project.code, "branch", "--show-current").strip()
    if not target:
        raise click.ClickException(f"Project checkout is in detached HEAD state: {project.code}")
    if target == branch:
        raise click.ClickException(f"Worktree branch {branch} is already checked out in {project.code}")
    identity = git_identity_args(project.code)
    if method == "merge":
        result = run_git(
            project.code, *identity, "merge", "--no-ff", head,
            "-m", f"Merge branch '{branch}' into {target}", check=False,
        )
        if result.returncode:
            run_git(project.code, "merge", "--abort", check=False)
            detail = result.stderr.strip() or result.stdout.strip()
            raise click.ClickException(f"Local merge failed: {detail}")
    elif method == "squash":
        result = run_git(project.code, "merge", "--squash", head, check=False)
        if result.returncode:
            run_git(project.code, "reset", "--merge", check=False)
            detail = result.stderr.strip() or result.stdout.strip()
            raise click.ClickException(f"Local squash merge failed: {detail}")
        if _git(project.code, "status", "--porcelain").strip():
            run_git(
                project.code, *identity, "commit",
                "-m", f"Merge branch '{branch}' into {target} (squash)",
            )
    else:
        ff = run_git(project.code, "merge", "--ff-only", head, check=False)
        if ff.returncode:
            rebased = run_git(path, *identity, "rebase", target, check=False)
            if rebased.returncode:
                run_git(path, "rebase", "--abort", check=False)
                detail = rebased.stderr.strip() or rebased.stdout.strip()
                raise click.ClickException(f"Local rebase failed: {detail}")
            new_head = _git(path, "rev-parse", "HEAD").strip()
            run_git(project.code, "merge", "--ff-only", new_head)
    deleted = delete(project, name)
    return {
        "mode": "local",
        "branch": branch,
        "target": target,
        "head": head,
        "method": method,
        "worktree": str(deleted),
    }


def merge(
    project: ProjectContext,
    name: str,
    *,
    match_head_commit: str,
    method: str = "squash",
) -> dict[str, str]:
    """Merge a clean, verified worktree into the project (via GitHub PR when a remote exists, or locally)."""
    if method not in MERGE_METHODS:
        raise click.ClickException(f"Merge method must be one of: {', '.join(MERGE_METHODS)}")
    path = _path(project, name)
    if not path.is_dir():
        raise click.ClickException(f"No such worktree: {path}")
    ensure_git_repo(project.code)
    if _git(path, "status", "--porcelain").strip():
        raise click.ClickException(f"Worktree has uncommitted changes: {path}; commit them before merging.")
    branch = _git(path, "branch", "--show-current").strip()
    if not branch:
        raise click.ClickException(f"Worktree is in detached HEAD state: {path}")
    head = _git(path, "rev-parse", "HEAD").strip()
    expected = match_head_commit.strip()
    if not expected or not (head == expected or (len(expected) >= 7 and head.startswith(expected))):
        raise click.ClickException(
            f"Worktree HEAD ({head}) does not match --match-head-commit ({expected})."
        )
    remote = origin_remote(project.code)
    if remote is not None:
        return _merge_via_pr(project, name, branch, head, method)
    if project.config.github.repository is not None:
        raise click.ClickException(
            f"Project {project.name} has GitHub repository {project.config.github.repository} in project.yaml "
            "but no 'origin' remote in code/; run `battuta-project github link` first."
        )
    return _merge_locally(project, name, path, branch, head, method)
