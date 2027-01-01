"""The private settings file, ~/.battuta/.env.marketer: the settings it gives the service (the credentials path, and the
Cloudflare account ID and read-only token), the process environment that wins over it, a missing file, a file readable by
its group or others (refused, naming the path and never a value), and its use by a tool call. The home folder is temporary
(conftest), so the real file is never read and no key file is opened.
"""

import io
import json
import os
import sys
from pathlib import Path

import pytest

from battuta_marketing import cli, env_file, settings, startup

KEY_PATH = "/keys/marketing-service-account.json"
ACCOUNT_ID = "acct-test-0001"
READ_TOKEN = "read-only-token-test"


def write_settings(lines: list[str], mode: int = 0o600) -> Path:
    path = env_file.settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(mode)
    return path


@pytest.mark.parametrize(
    "name, value",
    [
        pytest.param("GOOGLE_APPLICATION_CREDENTIALS", KEY_PATH, id="credentials-path"),
        pytest.param("BATTUTA_CLOUDFLARE_ACCOUNT_ID", ACCOUNT_ID, id="cloudflare-account-id"),
        pytest.param("BATTUTA_CLOUDFLARE_D1_READ_TOKEN", READ_TOKEN, id="cloudflare-read-token"),
    ],
)
def test_a_settings_variable_is_set_from_the_file_when_the_environment_lacks_it(name, value):
    write_settings([f"{name}={value}"])

    env_file.load()

    assert os.environ[name] == value


def test_a_variable_already_in_the_process_environment_wins(monkeypatch):
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/from/the/environment.json")
    write_settings([f"GOOGLE_APPLICATION_CREDENTIALS={KEY_PATH}"])

    env_file.load()

    assert os.environ["GOOGLE_APPLICATION_CREDENTIALS"] == "/from/the/environment.json"


def test_names_other_than_the_settings_variables_are_not_set_and_empty_values_are_not_set():
    write_settings(["SOME_OTHER_SETTING=value", "GOOGLE_APPLICATION_CREDENTIALS="])

    env_file.load()

    assert "SOME_OTHER_SETTING" not in os.environ
    assert "GOOGLE_APPLICATION_CREDENTIALS" not in os.environ


def test_a_missing_file_is_not_an_error():
    assert not env_file.settings_file().exists()

    env_file.load()

    assert "GOOGLE_APPLICATION_CREDENTIALS" not in os.environ
    assert "BATTUTA_CLOUDFLARE_D1_READ_TOKEN" not in os.environ


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o644], ids=["group-readable", "other-readable", "both-readable"])
def test_a_file_readable_by_its_group_or_others_is_refused_and_its_values_are_not_shown(mode):
    path = write_settings([f"GOOGLE_APPLICATION_CREDENTIALS={KEY_PATH}"], mode)

    with pytest.raises(env_file.SettingsFileError) as refusal:
        env_file.load()

    assert str(path) in str(refusal.value)
    assert KEY_PATH not in str(refusal.value)
    assert "GOOGLE_APPLICATION_CREDENTIALS" not in os.environ


def test_the_startup_of_a_tool_call_reads_the_file(monkeypatch):
    write_settings([f"BATTUTA_CLOUDFLARE_ACCOUNT_ID={ACCOUNT_ID}", f"BATTUTA_CLOUDFLARE_D1_READ_TOKEN={READ_TOKEN}"])

    startup.start()

    assert settings.load().cloudflare_account_id == ACCOUNT_ID
    assert settings.load().cloudflare_read_token == READ_TOKEN


def test_the_cli_refuses_an_unsafe_file_and_names_only_its_path(monkeypatch, capsys):
    path = write_settings([f"GOOGLE_APPLICATION_CREDENTIALS={KEY_PATH}"], 0o644)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"customer_id": "123-456-7890"})))

    code = cli.main(["call", "ads_campaign_status"])

    shown = capsys.readouterr().out
    assert code == 1
    assert json.loads(shown)["error"]["type"] == "SettingsFileError"
    assert str(path) in shown
    assert KEY_PATH not in shown
