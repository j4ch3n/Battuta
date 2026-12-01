"""Bot setup installs Telegram without reintroducing an MCP replacement."""

import os
from unittest.mock import patch

import click
import pytest

from bot_setup.install import install_packages


def pi_install(source):
    return ("pnpm", "exec", "pi", "install", "-l", "--approve", source)


@pytest.mark.parametrize("packages", [
    ["npm:telegram"],
    ["npm:telegram", "npm:@jl1990/pi-scheduler@0.5.1"],
    ["npm:telegram", "npm:pi-agy-acp@0.2.4"],
], ids=["telegram-only", "additional-packages", "antigravity"])
def test_installs_each_package_with_bot_local_state_before_listing(tmp_path, packages):
    bot = tmp_path / "bots/cos-bot"
    with patch("bot_setup.install.shutil.which", return_value="pnpm"), patch("bot_setup.install.subprocess.run") as run:
        install_packages(bot, packages)
    assert [call.args[0] for call in run.call_args_list] == [
        ("pnpm", "install", "--frozen-lockfile"),
        *map(pi_install, packages),
        ("pnpm", "exec", "pi", "list"),
    ]
    for call in run.call_args_list:
        assert call.kwargs["cwd"] == bot
        assert call.kwargs["check"]
    for call in run.call_args_list[1:]:
        expected = {**os.environ, "PI_CODING_AGENT_DIR": str(bot / ".pi")}
        if "npm:pi-agy-acp@0.2.4" in packages:
            expected["PI_AGY_HOME"] = str(bot / ".pi/antigravity-acp")
        assert call.kwargs["env"] == expected


def test_missing_pnpm_reports_prerequisite(tmp_path):
    with patch("bot_setup.install.shutil.which", return_value=None):
        with pytest.raises(click.ClickException, match="pnpm is required"):
            install_packages(tmp_path / "bots/cos-bot", ["npm:telegram"])


@pytest.mark.parametrize("packages,expected", [
    (["npm:pi-agy-acp@0.2.4", "npm:telegram"], {"PI_AGY_HOME": "antigravity-acp"}),
    (["npm:pi-agy-acp"], {"PI_AGY_HOME": "antigravity-acp"}),
    (["npm:pi-agy-acp-fork@1.0.0", "npm:telegram"], {}),
    (["npm:pi-agy-acp-extra"], {}),
    (["npm:@scope/pi-agy-acp@1.0.0"], {}),
    (["npm:@scope/pi-agy-acp"], {}),
    (["git:github.com/example/pi-agy-acp@v1", "https://example.com/pi-agy-acp@0.2.4"], {}),
    ([], {}),
], ids=["uses-antigravity", "unpinned", "similar-name", "similar-name-unpinned", "scoped-pinned", "scoped-unpinned",
        "non-npm", "no-packages"])
def test_antigravity_home_is_manifest_gated(tmp_path, packages, expected):
    from bot_setup.instances import agy_home_environment
    assert agy_home_environment(packages, tmp_path / ".pi") == {key: str(tmp_path / ".pi" / value) for key, value in expected.items()}
