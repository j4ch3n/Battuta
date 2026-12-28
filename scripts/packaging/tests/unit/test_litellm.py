"""The LiteLLM component runs the pinned proxy on loopback with the packaged config and no admin UI."""

from pathlib import Path

from click.testing import CliRunner

from battuta_packaging.cli import main


def test_litellm_component_runs_the_proxy_on_loopback(tmp_path, monkeypatch):
    env_file = tmp_path / ".env.prod"
    env_file.write_text("")
    monkeypatch.setattr("battuta_packaging.cli.read_env", lambda path: {"COS_TELEGRAM_TOKEN": "private-sentinel", "LITELLM_MASTER_KEY": "value"})
    launched = []
    monkeypatch.setattr("shutil.which", lambda name: f"/tools/{name}")
    monkeypatch.setattr("os.umask", lambda mask: 0)
    monkeypatch.setattr("os.execve", lambda path, args, env: launched.append((path, args, env)))
    result = CliRunner().invoke(main, ["run-component", "--component", "litellm", "--env-file", str(env_file)])
    assert result.exit_code == 0, result.output
    (path, args, env), = launched
    assert path == "/tools/litellm" and args[args.index("--host") + 1] == "127.0.0.1" and args[args.index("--port") + 1] == "8908"
    assert Path(args[args.index("--config") + 1]).is_file()
    assert env["DISABLE_ADMIN_UI"] == "True" and env["LITELLM_MASTER_KEY"] == "value"
    assert not any("TELEGRAM" in key for key in env)


def test_missing_litellm_tool_names_the_pin(tmp_path, monkeypatch):
    env_file = tmp_path / ".env.prod"
    env_file.write_text("")
    monkeypatch.setattr("shutil.which", lambda name: None)
    result = CliRunner().invoke(main, ["run-component", "--component", "litellm", "--env-file", str(env_file)])
    assert result.exit_code != 0 and "litellm[proxy]" in result.output
