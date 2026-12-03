"""Run one installed bot with explicit private state and an exec-held lock."""

import os
from pathlib import Path
import subprocess

import click
from bot_setup.browser import validate_browser, configure_browser
from bot_setup.env import read_env, required
from bot_setup.instances import acquire_instance_lock, agy_home_environment, instance_paths, worker_names, worker_environment, validate_mobile_device
from bot_setup.release import validate_private_home
from bot_setup.manifest import has_step, load_profile
from bot_setup.setup_mcp import assignment_environment
from bot_setup.runtime import initialize_settings_if_missing, model_args

from .runtime import check_node, check_packages


def service_name(bot: str) -> str:
    if bot.startswith("worker-"):
        return "battuta-worker@" + bot.removeprefix("worker-") + ".service"
    return "battuta-" + bot.removesuffix("-bot") + ".service"


def run_bot(root: Path, *, bot: str, env_file: Path, node: Path, mode: str) -> None:
    if mode not in {"service", "foreground-maintenance"}:
        raise click.ClickException("Choose service or foreground-maintenance mode explicitly")
    values = read_env(env_file)
    role, profile, private = instance_paths(root, Path.home(), bot, values)
    workers = worker_names(values, env_file)
    if role == "worker" and bot not in workers:
        raise click.ClickException("Worker is not selected by BATTUTA_WORKER_<N>_TYPE")
    worker_type = worker_environment(root, values, env_file, bot) if role == "worker" else {}
    if mode == "foreground-maintenance":
        result = subprocess.run(["systemctl", "--user", "show", service_name(bot), "--property=ActiveState", "--value"], capture_output=True, text=True)
        if result.returncode != 0 or result.stdout.strip() not in {"inactive", "failed"}:
            raise click.ClickException("Stop the named service and verify it is inactive before foreground maintenance")
    metadata = check_node(root, node)
    check_packages(root, profile, metadata)
    validate_private_home(private)
    for key in ("SUPABASE_URL", "SUPABASE_SECRET_KEY", *(["LINEAR_API_TOKEN"] if role != "worker" else [])):
        required(values, key, env_file)
    for name in ("mcp.json", *(["telegram.json"] if role == "cos" else []), *(["harness-mcp.json"] if role == "worker" else [])):
        if not (private / ".pi" / name).is_file():
            raise click.ClickException(f"Configure the private instance first: {private}")
    manifest = load_profile(profile / "bot.toml", role)
    if manifest.defaults is None:
        raise click.ClickException("Bot manifest requires defaults")
    if has_step(manifest, "android"):
        validate_mobile_device({**os.environ, **values, "PATH": str(node.parent) + os.pathsep + os.environ.get("PATH", "")})
    cli = profile / "node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js"
    if not cli.is_file():
        raise click.ClickException("Run install-runtime before launching bots")
    for ancestor in profile.parents:
        for name in ("AGENTS.override.md", "AGENTS.md", "AGENTS.MD", "CLAUDE.md", "CLAUDE.MD"):
            if (ancestor / name).exists():
                raise click.ClickException(f"Unexpected ancestor instructions: {ancestor / name}")
    acquire_instance_lock(private)
    fresh = not (private / ".pi/settings.json").exists()
    initialize_settings_if_missing(private / ".pi", manifest.defaults)
    if fresh and has_step(manifest, "browser"):
        configure_browser(profile, private, home=Path.home(), bot=bot)
    env = {**os.environ, **values, "AGENT_ROLE": role, "AGENT_ID": bot if role == "worker" else role, "PI_CODING_AGENT_DIR": str(private / ".pi"), **agy_home_environment(manifest.packages.pi, private / ".pi")}
    env.update(assignment_environment(Path.home()))
    env.update(worker_type)
    env["PATH"] = str(node.parent) + os.pathsep + env.get("PATH", "")
    if has_step(manifest, "browser"):
        env.update(validate_browser(profile, private, home=Path.home(), bot=bot, path=env["PATH"]))
    env["BATTUTA_MEMORY_URL"] = values.get("BATTUTA_MEMORY_URL", "http://127.0.0.1:8901/mcp")
    if role == "cos":
        helper = root / "bots/_shared/memory-client/dist/configure-scheduler.js"
        for option, key in (("--print-path", "PI_SCHEDULER_STATE_FILE"), ("--print-catchup", "PI_SCHEDULER_CATCHUP_MAX")):
            env[key] = subprocess.check_output([str(node), str(helper), option], env=env, text=True).strip()
        subprocess.run([str(node), str(helper), "--check"], env=env, check=True)
    else:
        env = {key: value for key, value in env.items() if "TELEGRAM" not in key and not key.startswith("PI_SCHEDULER")}
    os.umask(0o077)
    os.chdir(profile)
    # Pi's offline flag prevents startup package installs, not provider requests.
    args = [str(node), str(cli), "--approve", "--offline", "--session-dir", str(private / ".pi" / ("sessions" if role == "worker" else "mail-sessions"))]
    args += model_args(manifest.defaults)
    if role != "worker":
        args.append("--continue")
    os.execve(str(node), args, env)
