"""Release dependency installation applies the bot_setup defuddle pin."""

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import tarfile
from types import SimpleNamespace

import pytest

import bot_setup.install
from battuta_packaging import runtime

pytestmark = pytest.mark.integration


def test_install_runtime_pins_defuddle_for_web_access(tmp_path, monkeypatch):
    data = json.dumps({"name": "defuddle", "version": "0.19.13"}).encode()
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        member = tarfile.TarInfo("package/package.json")
        member.size = len(data)
        archive.addfile(member, io.BytesIO(data))
    tarball = buffer.getvalue()
    metadata = {"node": "24.21.0", "packageManager": "pnpm@10.20.0", "deployment": "main", "packages": {"cos-bot": ["npm:pi-web-access@0.49.0"]}}
    monkeypatch.setattr(runtime, "validate_bundle", lambda root: metadata)
    monkeypatch.setattr(runtime, "bot_profiles", lambda root: ["cos-bot"])
    bot = tmp_path / "bots/cos-bot"
    bot.mkdir(parents=True)
    target = bot / ".pi/npm/node_modules/defuddle"

    pack_envs = []

    # runtime and bot_setup share the subprocess module, so one fake serves both.
    def command(args, **kwargs):
        if args[-1] == "--version":
            return SimpleNamespace(stdout="v24.21.0\n" if str(args[0]).endswith("node") else "10.20.0\n")
        if "pi" in args:  # Pi package installs are checked for the pinned defuddle version.
            target.mkdir(parents=True)
            (target / "package.json").write_text(json.dumps({"name": "defuddle", "version": "0.19.3"}))
        if args[:3] == ("npm", "pack", "defuddle@0.19.13"):
            pack_envs.append(kwargs.get("env"))
            (Path(args[args.index("--pack-destination") + 1]) / "defuddle-0.19.13.tgz").write_bytes(tarball)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(runtime.subprocess, "run", command)
    monkeypatch.setattr(runtime.shutil, "which", lambda name, **kwargs: "/tools/" + name)
    integrity = "sha512-" + base64.b64encode(hashlib.sha512(tarball).digest()).decode()
    monkeypatch.setattr(bot_setup.install, "DEFUDDLE_INTEGRITY", integrity)
    runtime.install_runtime(tmp_path, node=Path("/tools/node"))
    assert json.loads((target / "package.json").read_text())["version"] == "0.19.13"
    # npm resolves from the selected Node, like pnpm and pi.
    [pack_env] = pack_envs
    assert pack_env["PATH"].startswith("/tools" + os.pathsep)


def test_release_install_shares_the_bot_setup_pin():
    # The version and integrity are bot_setup.install globals read by this one function.
    assert runtime.pin_defuddle is bot_setup.install.pin_defuddle
    assert bot_setup.install.DEFUDDLE_VERSION == "0.19.13"
