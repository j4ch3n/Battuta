"""NotebookLM pre-start checks report without logging in, and never echo the login state."""

import json
import socket

import click
import pytest

from battuta_packaging import notebooklm


def stub_auth(tmp_path, stdout: str, code: int = 0):
    """A stand-in for the upstream `notebooklm` executable that prints a fixed auth-check result."""
    stub = tmp_path / "notebooklm"
    stub.write_text(f"#!/bin/sh\ncat <<'JSON'\n{stdout}\nJSON\nexit {code}\n")
    stub.chmod(0o700)
    return str(stub)


def test_free_port_passes():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    notebooklm.check_port_free(port)


def test_port_in_use_is_reported_by_number():
    with socket.socket() as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        port = holder.getsockname()[1]
        with pytest.raises(click.ClickException, match=f"Port {port} .* in use"):
            notebooklm.check_port_free(port)


def test_successful_login_check_passes(tmp_path, capsys):
    notebooklm.check_login(stub_auth(tmp_path, json.dumps({"status": "ok", "account": {"email": "owner@example.test"}})))
    assert "passed" in capsys.readouterr().out


@pytest.mark.parametrize(
    "stdout,code,expected",
    [
        (json.dumps({"status": "error", "checks": {"token_fetch": False, "storage_exists": True}, "account": {"email": "owner@example.test"}}), 1, "token_fetch"),
        (json.dumps({"status": "error", "account": {"email": "owner@example.test"}}), 1, "error"),
    ],
    ids=["failed-check", "error-status"],
)
def test_failed_login_check_names_the_failure_without_secrets(tmp_path, stdout, code, expected):
    with pytest.raises(click.ClickException, match=expected) as raised:
        notebooklm.check_login(stub_auth(tmp_path, stdout, code))
    assert "owner@example.test" not in str(raised.value)


def test_non_json_output_is_a_setup_failure(tmp_path):
    with pytest.raises(click.ClickException, match="no JSON"):
        notebooklm.check_login(stub_auth(tmp_path, "not json"))


def test_missing_upstream_executable_names_the_pinned_install(monkeypatch):
    monkeypatch.setattr(notebooklm.shutil, "which", lambda name: None)
    with pytest.raises(click.ClickException, match="notebooklm-py"):
        notebooklm.find_executable()
