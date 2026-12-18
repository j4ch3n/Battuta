"""Run third-party tools for artifact steps, turning failures into ArtifactError."""

import subprocess
from pathlib import Path

from .registry import ArtifactError


def run(args: list[str], *, cwd: Path, env: dict[str, str] | None = None, step: str) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise ArtifactError(f"{step} failed: {exc}") from exc
    if result.returncode != 0:
        output = "\n".join((result.stderr or "").splitlines() + (result.stdout or "").splitlines())
        tail = "\n".join(output.splitlines()[-20:])
        raise ArtifactError(f"{step} failed: {tail}")
    return result
