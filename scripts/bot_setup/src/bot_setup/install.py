"""Install pinned Pi packages and report live sessions."""

import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

import click

from .instances import agy_home_environment

# A pi-web-access release may pin defuddle 0.19.3, which logs "Unknown pseudo-class :1" on X pages.
# Drop this pin once pi-web-access depends on a fixed version.
DEFUDDLE_VERSION = "0.19.13"
DEFUDDLE_INTEGRITY = "sha512-BMrCxWUmHge6o8ZBKRDTFxXNSfGDiWiV2rzJLh9vVMJnDExzCvLzaSrSH1mwa/sZZtCBa3Z+jccCXNblj3qnCg=="


def run(*args: str, **kwargs: object):
    try:
        return subprocess.run(args, check=True, **kwargs)
    except subprocess.CalledProcessError as error:
        raise click.ClickException(f"{args[0]} failed (exit {error.returncode})") from error


def install_packages(bot_dir: Path, packages: list[str]) -> None:
    if shutil.which("pnpm") is None:
        raise click.ClickException("pnpm is required")
    run("pnpm", "install", "--frozen-lockfile", cwd=bot_dir)
    agent_env = {**os.environ, "PI_CODING_AGENT_DIR": str(bot_dir / ".pi"), **agy_home_environment(packages, bot_dir / ".pi")}
    for package in packages:
        run("pnpm", "exec", "pi", "install", "-l", "--approve", package, cwd=bot_dir, env=agent_env)
    pin_defuddle(bot_dir)  # Once, after all installs and before pi list.
    run("pnpm", "exec", "pi", "list", cwd=bot_dir, env=agent_env)


def pin_defuddle(bot_dir: Path, *, env: dict[str, str] | None = None) -> None:
    """Overwrite installed defuddle copies with the pinned tarball, leaving npm manifests and lockfiles alone."""
    modules = bot_dir / ".pi/npm/node_modules"
    for target in (modules / "defuddle", modules / "pi-web-access/node_modules/defuddle"):
        manifest = target / "package.json"
        if not target.is_dir() or (manifest.is_file() and json.loads(manifest.read_text())["version"] == DEFUDDLE_VERSION):
            continue
        with tempfile.TemporaryDirectory() as temporary:
            run("npm", "pack", f"defuddle@{DEFUDDLE_VERSION}", "--pack-destination", temporary, "--loglevel=warn", cwd=temporary, env=env)
            tarball = Path(temporary) / f"defuddle-{DEFUDDLE_VERSION}.tgz"
            integrity = "sha512-" + base64.b64encode(hashlib.sha512(tarball.read_bytes()).digest()).decode()
            if integrity != DEFUDDLE_INTEGRITY:
                raise click.ClickException(f"defuddle@{DEFUDDLE_VERSION} failed its integrity check")
            with tarfile.open(tarball) as archive:
                archive.extractall(temporary, filter="data")
            # Nested node_modules holds dependencies npm could not hoist; both versions use the same ranges.
            for entry in target.iterdir():
                if entry.name != "node_modules":
                    shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
            # package.json moves last, so an interrupted swap is repeated on the next run.
            for entry in sorted((Path(temporary) / "package").iterdir(), key=lambda path: path.name == "package.json"):
                shutil.move(entry, target / entry.name)


def warn_running_session(bot_dir: Path) -> None:
    if shutil.which("tmux"):
        for session in ("battuta-dev", "battuta-prod"):
            if subprocess.run(["tmux", "has-session", "-t", f"={session}"], capture_output=True).returncode == 0:
                click.echo(f"The existing {session} session is still running; restart it separately to load updated configuration.")
