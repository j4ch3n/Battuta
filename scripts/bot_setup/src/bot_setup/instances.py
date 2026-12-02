"""Worker selection and the boundary between installed code and private state."""

from pathlib import Path
import fcntl
import os
import re
import json
import shutil
import subprocess

import click
from .manifest import load_manifest
from .runtime import resolve_agent_dir


def worker_names(values: dict[str, str], env_file: Path) -> list[str]:
    numbers = []
    for key, value in values.items():
        if not key.startswith("BATTUTA_WORKER_") or key == "BATTUTA_WORKER_CAPABILITIES":
            continue
        match = re.fullmatch(r"BATTUTA_WORKER_([1-9][0-9]*)_TYPE", key)
        if not match or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value):
            raise click.ClickException(f"Invalid BATTUTA_WORKER_<N>_TYPE selection in {env_file}")
        numbers.append(int(match[1]))
    return [f"worker-{number}" for number in sorted(numbers)]


def deployment_workers(values: dict[str, str], env_file: Path, deployment: str) -> list[str]:
    workers = worker_names(values, env_file)
    if deployment not in {"main", "influencer"}:
        raise click.ClickException("Choose main or influencer deployment")
    if deployment == "influencer" and (
        len(workers) != 1 or values[f"BATTUTA_WORKER_{workers[0].removeprefix('worker-')}_TYPE"] != "influencer"
    ):
        raise click.ClickException("Influencer deployment requires exactly one influencer worker")
    return workers


def worker_profile(root: Path, values: dict[str, str], bot: str) -> Path:
    """The profile a worker's BATTUTA_WORKER_<N>_TYPE selects: bots/worker-<type>."""
    kind = values.get(f"BATTUTA_WORKER_{bot.removeprefix('worker-')}_TYPE", "")
    profile = root / "bots" / f"worker-{kind}"
    if not kind or "/" in kind or not (profile / "bot.toml").is_file():
        known = sorted(path.parent.name.removeprefix("worker-") for path in (root / "bots").glob("worker-*/bot.toml"))
        raise click.ClickException(f"Unknown worker type {kind!r} for {bot}; use one of: {', '.join(known)}")
    return profile


def worker_environment(root: Path, values: dict[str, str], env_file: Path, bot: str) -> dict[str, str]:
    if bot not in worker_names(values, env_file):
        raise click.ClickException("Worker is not selected by BATTUTA_WORKER_<N>_TYPE")
    profile = worker_profile(root, values, bot)
    worker = load_manifest(profile / "bot.toml").worker
    if worker is None:
        raise click.ClickException("Worker manifest requires capabilities")
    source = root / "supabase/functions/assignments/abilities.json"
    catalog_path = source if source.exists() else profile / "abilities.json"
    try:
        catalog = json.loads(catalog_path.read_text())
        if not isinstance(catalog, dict):
            raise ValueError("Expected capability catalog")
    except (OSError, ValueError) as error:
        raise click.ClickException("Cannot read the worker capability catalog") from error
    if set(worker.capabilities) - catalog.keys():
        raise click.ClickException("Unknown worker capabilities in bot.toml; use canonical catalog names")
    return {"BATTUTA_WORKER_CAPABILITIES": json.dumps(sorted(set(worker.capabilities)))}


def _npm_package_name(spec: str) -> str | None:
    """Return the npm package name (scope included) from a Pi package source, ignoring any version pin."""
    if not spec.startswith("npm:"):
        return None
    source = spec.removeprefix("npm:")
    scope = "@" if source.startswith("@") else ""
    return scope + source.removeprefix("@").rsplit("@", 1)[0]


def agy_home_environment(packages: list[str], pi_agent_dir: Path) -> dict[str, str]:
    """Isolate pi-agy-acp state under the bot's Pi agent directory, only for bots that install it."""
    if any(_npm_package_name(package) == "pi-agy-acp" for package in packages):
        return {"PI_AGY_HOME": str(pi_agent_dir / "antigravity-acp")}
    return {}


def validate_mobile_device(env: dict[str, str]) -> None:
    adb = shutil.which("adb", path=env.get("PATH"))
    if not adb:
        raise click.ClickException("Influencer worker requires ADB and an authorized Android device")
    try:
        result = subprocess.run([adb, "get-state"], env=env, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise click.ClickException("Cannot check Android device readiness") from error
    if result.returncode != 0 or result.stdout.strip() != "device":
        raise click.ClickException("Select one authorized Android device before starting the influencer worker")


def profile_identity(bot: str) -> tuple[str, str]:
    if bot in {"cos-bot", "manager-bot"}:
        role = bot.removesuffix("-bot")
        profile = bot
    elif re.fullmatch(r"worker-[1-9][0-9]*", bot):
        role, profile = "worker", ""
    else:
        raise click.ClickException("Bot must be cos-bot, manager-bot, or worker-N (N >= 1)")
    return role, profile


def instance_paths(root: Path, home: Path, bot: str, values: dict[str, str] | None = None) -> tuple[str, Path, Path]:
    role, name = profile_identity(bot)
    profile = root / "bots" / name
    manifest_path = profile / "bot.toml"
    if role == "worker":
        if values is None:
            raise click.ClickException("Worker instances need the BATTUTA_WORKER_<N>_TYPE selection")
        profile = worker_profile(root, values, bot)
        manifest_path = profile / "bot.toml"
    manifest = load_manifest(manifest_path)
    return role, profile, resolve_agent_dir(manifest, bot, home).parent


def acquire_instance_lock(bot_home: Path) -> int:
    pi = bot_home / ".pi"
    for path in (bot_home.parent.parent, bot_home.parent, bot_home, pi):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise click.ClickException(f"Expected a private directory: {path}")
    pi.mkdir(parents=True, mode=0o700, exist_ok=True)
    try:
        fd = os.open(pi / "instance.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.set_inheritable(fd, True)
            return fd
        except OSError:
            os.close(fd)
            raise
    except OSError as error:
        raise click.ClickException(f"Instance is running or its lock is unsafe: {bot_home}") from error
