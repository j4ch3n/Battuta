"""Bot setup installs Telegram without reintroducing an MCP replacement."""

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import tarfile
from unittest.mock import patch

import click
import pytest

from bot_setup.install import install_packages, pin_defuddle


def pi_install(source):
    return ("pnpm", "exec", "pi", "install", "-l", "--approve", source)


@pytest.mark.parametrize("packages", [
    ["npm:telegram"],
    ["npm:telegram", "npm:pi-web-access@0.49.0"],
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


def packed_defuddle():
    data = json.dumps({"name": "defuddle", "version": "0.19.13"}).encode()
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        member = tarfile.TarInfo("package/package.json")
        member.size = len(data)
        archive.addfile(member, io.BytesIO(data))
    return buffer.getvalue()


def fake_web_access_install(bot, tarball):
    """Fake pi leaving the old defuddle behind, and npm pack producing a local tarball."""
    target = bot / ".pi/npm/node_modules/defuddle"

    def fake_run(args, **kwargs):
        # A web-access install that depends on defuddle 0.19.3 exactly; any later pi install may restore it.
        if args[-4:-1] == ("install", "-l", "--approve"):
            (target / "node_modules/linkedom").mkdir(parents=True, exist_ok=True)
            (target / "dist").mkdir(exist_ok=True)
            (target / "package.json").write_text(json.dumps({"name": "defuddle", "version": "0.19.3"}))
        if args[:3] == ("npm", "pack", "defuddle@0.19.13"):
            (Path(args[args.index("--pack-destination") + 1]) / "defuddle-0.19.13.tgz").write_bytes(tarball)

    return target, fake_run


@pytest.mark.parametrize("name", ["cos-bot", "manager-bot"])
def test_web_access_install_pins_defuddle(tmp_path, name):
    bot = tmp_path / "bots" / name
    tarball = packed_defuddle()
    target, fake_run = fake_web_access_install(bot, tarball)
    integrity = "sha512-" + base64.b64encode(hashlib.sha512(tarball).digest()).decode()

    with patch("bot_setup.install.shutil.which", return_value="pnpm"), \
            patch("bot_setup.install.DEFUDDLE_INTEGRITY", integrity), \
            patch("bot_setup.install.subprocess.run", side_effect=fake_run):
        install_packages(bot, ["npm:pi-web-access@0.49.0"])
    assert json.loads((target / "package.json").read_text())["version"] == "0.19.13"
    assert not (target / "dist").exists()
    assert (target / "node_modules/linkedom").is_dir()


def test_defuddle_integrity_mismatch_keeps_installed_copy(tmp_path):
    bot = tmp_path / "bots/cos-bot"
    target, fake_run = fake_web_access_install(bot, packed_defuddle())
    with patch("bot_setup.install.shutil.which", return_value="pnpm"), \
            patch("bot_setup.install.subprocess.run", side_effect=fake_run):
        with pytest.raises(click.ClickException, match="integrity"):
            install_packages(bot, ["npm:pi-web-access@0.49.0"])
    assert json.loads((target / "package.json").read_text())["version"] == "0.19.3"
    assert (target / "dist").is_dir()


@pytest.mark.parametrize("env", [None, {"PATH": "/tools"}])
def test_pin_defuddle_passes_env_to_npm_pack(tmp_path, env):
    tarball = packed_defuddle()
    target, fake_run = fake_web_access_install(tmp_path, tarball)
    fake_run(("pi", "install", "-l", "--approve", "npm:pi-web-access@0.49.0"))
    integrity = "sha512-" + base64.b64encode(hashlib.sha512(tarball).digest()).decode()
    with patch("bot_setup.install.DEFUDDLE_INTEGRITY", integrity), \
            patch("bot_setup.install.subprocess.run", side_effect=fake_run) as run:
        pin_defuddle(tmp_path, env=env)
    assert run.call_args.args[0][:2] == ("npm", "pack")
    assert run.call_args.kwargs["env"] == env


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
