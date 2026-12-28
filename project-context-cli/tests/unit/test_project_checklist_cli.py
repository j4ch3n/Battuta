"""The checklist command group: listed, parsed, and exempt from the LINEAR_API_TOKEN gate."""

import pytest

from battuta_project.cli import main

SUBCOMMANDS = ["show", "lock", "tick", "judge", "check", "reopen", "unlock"]
JSON_SUBCOMMANDS = ["show", "check"]
ARGS = ["--project", "atlas-api", "--spec", "staged-delivery"]


@pytest.fixture
def no_token(runner, monkeypatch):
    monkeypatch.delenv("LINEAR_API_TOKEN")
    return runner


def test_group_help_lists_the_seven_subcommands(no_token):
    result = no_token.invoke(main, ["checklist", "--help"])
    assert result.exit_code == 0, result.output
    listed = [line.split()[0] for line in result.output.split("Commands:")[1].splitlines() if line.strip()]
    assert listed == sorted(SUBCOMMANDS)


@pytest.mark.parametrize("name", SUBCOMMANDS)
def test_subcommand_help_runs_without_token(no_token, name):
    result = no_token.invoke(main, ["checklist", name, "--help"])
    assert result.exit_code == 0, result.output
    assert "--project" in result.output
    assert "--spec" in result.output
    assert ("--json" in result.output) == (name in JSON_SUBCOMMANDS)


@pytest.mark.parametrize("name", JSON_SUBCOMMANDS)
def test_json_flag_is_accepted(no_token, name):
    result = no_token.invoke(main, ["checklist", name, *ARGS, "--json"])
    assert "LINEAR_API_TOKEN" not in result.output
    assert "No such option" not in result.output


@pytest.mark.parametrize("name", SUBCOMMANDS)
@pytest.mark.parametrize("missing", ["--project", "--spec"])
def test_subcommand_requires_project_and_spec(no_token, name, missing):
    args = list(ARGS)
    index = args.index(missing)
    del args[index:index + 2]
    result = no_token.invoke(main, ["checklist", name, *args])
    assert result.exit_code == 2
    assert missing in result.output
    assert "LINEAR_API_TOKEN" not in result.output


@pytest.mark.parametrize("args", [(), ("--help",), ("list",), ("explain", "atlas-api"), ("worktree", "--help")],
                         ids=lambda args: " ".join(args) or "no-args")
def test_other_commands_still_require_token(no_token, args):
    result = no_token.invoke(main, args)
    assert result.exit_code == 1
    assert "LINEAR_API_TOKEN is required to use battuta-project" in result.output
