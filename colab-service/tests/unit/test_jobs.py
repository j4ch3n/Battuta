from __future__ import annotations

import time
from pathlib import Path

import pytest

from battuta_colab import jobs
from battuta_colab.jobs import JobError, build_colab_argv


def wait_for_job(job_id: str, root: Path, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        status = jobs.job_status(job_id, root)
        if status["state"] != "running":
            return status
        if time.monotonic() > deadline:
            raise AssertionError(f"job {job_id} still running after {timeout}s")
        time.sleep(0.1)


def _script(tmp_path, name: str = "train.py") -> str:
    path = tmp_path / name
    path.write_text("print('hello')\n")
    return str(path)


def test_argv_is_a_list_and_keeps_arguments_intact(tmp_path) -> None:
    argv = build_colab_argv(
        "ml-a1", "/x/train.py", ["--lr", "0.1", "two words"], gpu="T4"
    )
    assert argv == [
        "colab",
        "run",
        "--timeout",
        "0",
        "-s",
        "ml-a1",
        "--gpu",
        "T4",
        "/x/train.py",
        "--lr",
        "0.1",
        "two words",
    ]


@pytest.mark.parametrize(
    ("session", "gpu", "tpu"),
    [
        ("bad name", None, None),
        ("ml; rm", None, None),
        ("ml-a1", "K80", None),
        ("ml-a1", None, "v9"),
        ("ml-a1", "T4", "v5e1"),
    ],
)
def test_invalid_session_or_accelerator_is_refused(session, gpu, tpu) -> None:
    with pytest.raises(JobError):
        build_colab_argv(session, "x.py", [], gpu=gpu, tpu=tpu)


def test_full_job_is_refused_without_a_passing_smoke_run(fake_colab, tmp_path) -> None:
    with pytest.raises(JobError, match="smoke"):
        jobs.start_job(_script(tmp_path), root=fake_colab.root)


def test_smoke_pass_unlocks_full_job(fake_colab, tmp_path, monkeypatch) -> None:
    script = _script(tmp_path)
    smoke = jobs.start_job(script, smoke=True, root=fake_colab.root)
    assert wait_for_job(smoke["job_id"], fake_colab.root)["state"] == "succeeded"

    full = jobs.start_job(script, root=fake_colab.root)
    status = wait_for_job(full["job_id"], fake_colab.root)
    assert status["state"] == "succeeded"
    assert status["exit_code"] == 0
    assert any("--smoke" in call for call in fake_colab.calls())


def test_failed_smoke_run_keeps_the_full_job_blocked(
    fake_colab, tmp_path, monkeypatch
) -> None:
    script = _script(tmp_path)
    monkeypatch.setenv("FAKE_RUN_EXIT", "1")
    smoke = jobs.start_job(script, smoke=True, root=fake_colab.root)
    status = wait_for_job(smoke["job_id"], fake_colab.root)
    assert status["state"] == "failed"
    assert status["exit_code"] == 1

    with pytest.raises(JobError, match="smoke"):
        jobs.start_job(script, root=fake_colab.root)


def test_deadline_stops_the_session_and_records_timeout(
    fake_colab, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(jobs, "SMOKE_SECONDS", 1)
    monkeypatch.setenv("FAKE_RUN_SLEEP", "30")
    job = jobs.start_job(
        _script(tmp_path), smoke=True, session="ml-slow", root=fake_colab.root
    )
    status = wait_for_job(job["job_id"], fake_colab.root)
    assert status["state"] == "failed"
    assert status["reason"] == "deadline"
    assert ["stop", "-s", "ml-slow"] in fake_colab.calls()


def test_status_of_unknown_job_is_refused(fake_colab) -> None:
    with pytest.raises(JobError, match="unknown job"):
        jobs.job_status("000000000000", fake_colab.root)


def _notebook(tmp_path) -> str:
    path = tmp_path / "check.ipynb"
    path.write_text('{"cells": [], "nbformat": 4, "nbformat_minor": 5}\n')
    return str(path)


def test_notebook_steps_allocate_run_then_release(fake_colab, tmp_path) -> None:
    steps = jobs.build_notebook_steps("nb-1", "/x/check.ipynb", gpu="T4")
    assert steps == [
        ["colab", "new", "-s", "nb-1", "--gpu", "T4"],
        ["colab", "exec", "-s", "nb-1", "-f", "/x/check.ipynb"],
        ["colab", "stop", "-s", "nb-1"],
    ]


def test_notebook_smoke_then_full_run_uses_new_exec_stop(fake_colab, tmp_path) -> None:
    notebook = _notebook(tmp_path)
    smoke = jobs.start_job(
        notebook, smoke=True, gpu="T4", session="nb-check", root=fake_colab.root
    )
    assert wait_for_job(smoke["job_id"], fake_colab.root)["state"] == "succeeded"

    full = jobs.start_job(notebook, gpu="T4", session="nb-check", root=fake_colab.root)
    status = wait_for_job(full["job_id"], fake_colab.root)
    assert status["state"] == "succeeded"
    assert "BATTUTA_SMOKE_PASS" in "\n".join(status["log_tail"])
    calls = fake_colab.calls()
    assert ["new", "-s", "nb-check", "--gpu", "T4"] in calls
    assert any(
        call[:4] == ["exec", "-s", "nb-check", "-f"] and call[-1].endswith(".ipynb")
        for call in calls
    )
    assert ["stop", "-s", "nb-check"] in calls


def test_notebook_refuses_arguments(fake_colab, tmp_path) -> None:
    with pytest.raises(JobError, match="no arguments"):
        jobs.start_job(
            _notebook(tmp_path), script_args=["--x"], smoke=True, root=fake_colab.root
        )
