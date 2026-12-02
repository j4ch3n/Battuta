"""Local git repository helpers for project checkouts."""

import os
from pathlib import Path
from subprocess import CompletedProcess, run as _run_subprocess

import click

# Repo-redirecting git variables that hooks or callers may export; keep GIT_CONFIG_* intact.
_STRIPPED_GIT_VARS = frozenset({
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
})


def sanitized_git_env() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key not in _STRIPPED_GIT_VARS}
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def run_git(directory: Path, *args: str, check: bool = True) -> CompletedProcess[str]:
    try:
        result = _run_subprocess(
            ["git", "-C", str(directory), *args],
            capture_output=True,
            text=True,
            env=sanitized_git_env(),
        )
    except OSError as error:
        raise click.ClickException(f"git could not run: {error}") from error
    if check and result.returncode:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit {result.returncode}"
        raise click.ClickException(f"git {' '.join(args[:2])} failed: {detail}")
    return result


def git_identity_args(directory: Path, *, force_name: str | None = None) -> list[str]:
    """Return author ``-c`` flags, optionally forcing user.name and falling back on unset email."""
    args: list[str] = []
    if force_name is not None:
        args.extend(["-c", f"user.name={force_name}"])
    elif run_git(directory, "config", "user.name", check=False).returncode != 0:
        args.extend(["-c", "user.name=Battuta"])
    if run_git(directory, "config", "user.email", check=False).returncode != 0:
        args.extend(["-c", "user.email=battuta@local"])
    return args


def ensure_git_repo(code: Path) -> bool:
    """Ensure ``code`` is itself a git repository root with an initial commit.

    Returns True when a new repository was initialized, False when ``.git`` already existed.
    """
    if (code / ".git").exists():
        return False
    run_git(code, "init", "-b", "main")
    run_git(
        code,
        *git_identity_args(code, force_name="Battuta"),
        "commit", "--allow-empty", "-m", "Initial commit",
    )
    return True


def origin_remote(code: Path) -> str | None:
    """Return the checkout's ``origin`` URL, or None when absent or not a git checkout."""
    if not (code / ".git").exists():
        return None
    result = run_git(code, "remote", "get-url", "origin", check=False)
    return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else None


def set_origin_remote(code: Path, url: str) -> str:
    """Ensure ``code`` is a git repository and set its ``origin`` remote to ``url``."""
    ensure_git_repo(code)
    existing = run_git(code, "remote", "get-url", "origin", check=False)
    if existing.returncode == 0:
        run_git(code, "remote", "set-url", "origin", url)
        return "updated"
    run_git(code, "remote", "add", "origin", url)
    return "added"
