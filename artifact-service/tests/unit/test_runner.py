import subprocess
from unittest.mock import patch

import pytest

from battuta_artifacts.registry import ArtifactError
from battuta_artifacts.runner import run


def completed(returncode, stdout="", stderr=""):
    return subprocess.CompletedProcess(args=["pnpm"], returncode=returncode, stdout=stdout, stderr=stderr)


def test_success_returns_the_completed_process(tmp_path):
    with patch("battuta_artifacts.runner.subprocess.run", return_value=completed(0, "ok")) as stub:
        result = run(["pnpm", "install"], cwd=tmp_path, step="pnpm install")

    assert result.stdout == "ok"
    stub.assert_called_once_with(["pnpm", "install"], cwd=tmp_path, env=None, capture_output=True, text=True,
                                 check=False)


def outcome_of(result):
    def fake_run(*_args, **_kwargs):
        if isinstance(result, Exception):
            raise result
        return result

    return fake_run


@pytest.mark.parametrize(
    "outcome",
    [completed(1, stderr="failed"), OSError("pnpm missing")],
    ids=["non-zero-exit", "os-error"],
)
def test_failures_raise_step_error(tmp_path, outcome):
    with patch("battuta_artifacts.runner.subprocess.run", side_effect=outcome_of(outcome)):
        with pytest.raises(ArtifactError, match=r"^pnpm install failed"):
            run(["pnpm", "install"], cwd=tmp_path, step="pnpm install")


def test_non_zero_exit_keeps_only_the_last_twenty_lines(tmp_path):
    stderr = "\n".join(f"line {n}" for n in range(30))
    with patch("battuta_artifacts.runner.subprocess.run", return_value=completed(1, stderr=stderr)):
        with pytest.raises(ArtifactError) as excinfo:
            run(["pnpm", "install"], cwd=tmp_path, step="pnpm install")

    assert "line 29" in str(excinfo.value)
    assert "line 9" not in str(excinfo.value)
