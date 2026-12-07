import tomllib

import pytest
from click.testing import CliRunner

from battuta_packaging.cli import main
from battuta_packaging.wheel_metadata import PROJECTS
from fixtures import ROOT


def test_verify_speech_reports_missing_assets(tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    result = CliRunner().invoke(main, ["verify-speech"])
    assert result.exit_code != 0
    assert "missing or invalid" in result.output


@pytest.mark.parametrize("wheel", ["battuta-doc", "battuta-studio"], ids=["doc", "studio"])
def test_release_wheel_is_registered(wheel):
    project = ROOT / PROJECTS[wheel]
    assert tomllib.loads((project / "pyproject.toml").read_text())["project"]["name"] == wheel


@pytest.mark.parametrize("component", ["studio", "speech"])
def test_studio_component_and_speech_alias_run_the_studio_command(tmp_path, monkeypatch, component):
    env_file = tmp_path / ".env.prod"
    env_file.write_text("")
    monkeypatch.setattr("battuta_packaging.cli.read_env", lambda path: {"COS_TELEGRAM_TOKEN": "private-sentinel", "GEMINI_API_KEY": "value"})
    launched = []
    monkeypatch.setattr("shutil.which", lambda name: f"/tools/{name}")
    monkeypatch.setattr("os.umask", lambda mask: 0)
    monkeypatch.setattr("os.execve", lambda path, args, env: launched.append((path, args, env)))
    result = CliRunner().invoke(main, ["run-component", "--component", component, "--env-file", str(env_file)])
    assert result.exit_code == 0, result.output
    (path, args, env), = launched
    assert (path, args) == ("/tools/battuta-studio", ["/tools/battuta-studio"])
    assert env["GEMINI_API_KEY"] == "value" and not any("TELEGRAM" in key for key in env)
