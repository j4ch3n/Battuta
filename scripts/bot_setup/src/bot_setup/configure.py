"""Source bot orchestration using shared configuration implementations."""

import os
from pathlib import Path
from os.path import relpath
import re

import click

from .harness_skills import install_harness_skills
from .browser import browser_defaults, browser_settings, configure_browser
from .env import read_env, required
from .install import install_packages, pin_defuddle, run, warn_running_session
from .instances import agy_home_environment
from .files import prepare_files, safe_path
from .manifest import BotManifest, load_profile
from .json_config import read_config, write_config
from .github import check_github
from .setup_mcp import supabase_origin, configure_bot_mcp, validate_memory_url, write_harness_config
from .release import validate_private_home
from .telegram import prepare_telegram_config
from .skills import load_selection, link_selected_skills, prepare_worker_skill
from .workers import copy_worker_profile
from .runtime import initialize_settings_if_missing, resolve_agent_dir
from .extensions import prepare_source_extensions, profile_settings, source_extension_links
from .instances import instance_paths, worker_names, worker_profile
from .web_config import WEB_CONFIG, report_create_only_web_config


def configure_source(root: Path, *, role: str, bot_dir: Path | None = None, env_file: Path | None = None, env_prefix: str | None = None, telegram_package: str | None = None) -> None:
    if role == "worker":
        selected_env = env_file or root / ".env"
        values = read_env(selected_env)
        names = worker_names(values, selected_env)
        if bot_dir is not None:
            matches = [name for name in names if instance_paths(root, Path.home(), name, values)[2].resolve() == bot_dir.resolve()]
            if len(matches) != 1:
                raise click.ClickException("Worker directory must match BATTUTA_WORKER_<N>_TYPE selection")
            configure_worker(root, bot_dir=bot_dir, env_file=env_file, profile=worker_profile(root, values, matches[0]))
            return
        for profile in sorted({worker_profile(root, values, name) for name in names}):
            configure_worker(root, env_file=env_file, profile=profile)
        return
    if role not in {"cos", "manager"}:
        raise click.ClickException("Bot role must be cos or manager")
    bot_dir = (bot_dir or root / f"bots/{role}-bot").resolve()
    manifest_path = bot_dir / "bot.toml"
    if not manifest_path.exists():
        manifest_path = root / f"bots/{role}-bot/bot.toml"
    manifest = load_profile(manifest_path, role)
    prefix = env_prefix or manifest.bot.env_prefix
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", prefix):
        raise click.ClickException("--env-prefix must contain uppercase letters, numbers, and underscores")
    steps = manifest.setup.steps
    names = load_selection(manifest_path, root / "skills-hub")
    env_file = (env_file or root / ".env").resolve()
    if not (bot_dir / "package.json").is_file():
        raise click.ClickException(f"Missing {bot_dir / 'package.json'}")
    values = read_env(env_file)
    required(values, "LINEAR_API_TOKEN", env_file)
    supabase_url = required(values, "SUPABASE_URL", env_file)
    required(values, "SUPABASE_SECRET_KEY", env_file)
    if role == "cos":
        required(values, "SPARK_LOCAL_TOKEN", env_file)
    supabase_origin(supabase_url)
    private = resolve_agent_dir(manifest, f"{role}-bot", Path.home()).parent
    validate_private_home(private)
    url = validate_memory_url(values.get("BATTUTA_MEMORY_URL"))
    if "github" in steps:
        check_github()
    if "browser" in steps:
        browser_settings(bot_dir, private, home=Path.home(), bot="cos-bot")
    projects = [safe_path(root, project) for project in manifest.packages.node_projects]
    if manifest.defaults is None:
        raise click.ClickException("Bot manifest requires defaults")
    source_extension_links(root, bot_dir, manifest.extensions)
    prepare_files(root, bot_dir, private, manifest.files)
    report_create_only_web_config(private / WEB_CONFIG, bot_dir / WEB_CONFIG)
    write_config(bot_dir / ".pi/settings.json", profile_settings(manifest), ".settings-")
    prepare_source_extensions(root, bot_dir, manifest.extensions)
    initialize_settings_if_missing(private / ".pi", manifest.defaults)
    link_selected_skills(bot_dir, root / "skills-hub", names)
    for project in projects:
        run("pnpm", "--dir", str(project), "install", "--frozen-lockfile")

    def browser():
        configure_browser(bot_dir, private, home=Path.home(), bot=f"{role}-bot")
        path = bot_dir / ".pi/settings.json"
        settings = read_config(path)
        browser_defaults(settings)
        write_config(path, settings, ".settings-")

    def dream():
        herald_env = {**os.environ, **values}
        venv_cli = root / "herald-service/.venv/bin/battuta-herald"
        if venv_cli.is_file():
            run(str(venv_cli), "reconcile-system-jobs", env=herald_env)
        elif (root / "herald-service/pyproject.toml").is_file():
            run("uv", "run", "--project", str(root / "herald-service"), "--locked", "battuta-herald", "reconcile-system-jobs", env=herald_env)
        else:
            run("battuta-herald", "reconcile-system-jobs", env=herald_env)

    def telegram_config():
        path, data, changed = prepare_telegram_config(private, env_file, prefix, values)
        if changed:
            write_config(path, data, ".telegram-")

    handlers = {
        "telegram": telegram_config,
        "browser": browser, "dream": dream,
        "github": lambda: None,  # checked during preflight, before any write
    }
    for step in steps:
        handlers[step]()
    configure_bot_mcp(private, manifest.bot.mcp, role=role, memory_url=url, supabase_url=supabase_url)
    packages = [
        telegram_package if telegram_package and package.startswith("npm:@llblab/pi-telegram@") else package
        for package in manifest.packages.pi
    ]
    install_packages(bot_dir, packages)
    warn_running_session(bot_dir)


def _worker_mcp_inputs(root: Path, *, profile: Path, env_file: Path | None) -> tuple[BotManifest, str]:
    """Validate what a worker instance's MCP configuration needs, before any instance write."""
    env_file = (env_file or root / ".env").resolve()
    values = read_env(env_file)
    supabase_url = required(values, "SUPABASE_URL", env_file)
    required(values, "SUPABASE_SECRET_KEY", env_file)
    supabase_origin(supabase_url)
    return load_profile(profile / "bot.toml", "worker"), supabase_url


def _write_worker_mcp(bot_dir: Path, manifest: BotManifest, supabase_url: str) -> None:
    configure_bot_mcp(bot_dir, manifest.bot.mcp, role="worker", supabase_url=supabase_url)
    write_harness_config(bot_dir / ".pi", manifest.harness.mcp if manifest.harness else [])


def configure_worker(root: Path, *, profile: Path, bot_dir: Path | None = None, env_file: Path | None = None, shared_catalog: bool = False) -> None:
    root = root.resolve()
    profile = profile.resolve()
    bot_dir = (bot_dir or profile).resolve()
    if bot_dir != profile:
        manifest, supabase_url = _worker_mcp_inputs(root, profile=profile, env_file=env_file)
        copy_worker_profile(profile, bot_dir)
        _write_worker_mcp(bot_dir, manifest, supabase_url)
        return
    env_file = (env_file or root / ".env").resolve()
    manifest = load_profile(profile / "bot.toml", "worker")
    if "worker-profile" not in manifest.setup.steps:
        return
    values = read_env(env_file)
    supabase_url = required(values, "SUPABASE_URL", env_file)
    required(values, "SUPABASE_SECRET_KEY", env_file)
    supabase_origin(supabase_url)
    validate_memory_url(values.get("BATTUTA_MEMORY_URL"))
    names = load_selection(profile / "bot.toml", root / "skills-hub")
    source_extension_links(root, bot_dir, manifest.extensions)
    path = bot_dir / ".pi/settings.json"
    settings = profile_settings(manifest)
    runtime = root / "assignment-worker"
    if not shared_catalog:
        for project in manifest.packages.node_projects:
            run("pnpm", "--dir", str(safe_path(root, project)), "install", "--frozen-lockfile")
    prepare_source_extensions(root, bot_dir, manifest.extensions)
    for name in names:
        prepare_worker_skill(root / "skills-hub" / name, bot_dir)
    selected = [
        relpath(bot_dir / ".pi/skills" / name, path.parent)
        for name in names
    ]
    settings["skills"] = selected
    bot_dir.mkdir(parents=True, exist_ok=True)
    prepare_files(root, profile, bot_dir, [rule for rule in manifest.files if rule.destination == "profile"])
    write_config(path, settings, ".settings-")
    install_harness_skills(root / "skills-hub", manifest, Path.home())
    if not shared_catalog:
        agent_env = {**os.environ, "PI_CODING_AGENT_DIR": str(bot_dir / ".pi"), **agy_home_environment(manifest.packages.pi, bot_dir / ".pi")}
        for package in manifest.packages.pi:
            run(str(runtime / "node_modules/.bin/pi"), "install", "-l", "--approve",
                package, cwd=bot_dir, env=agent_env)
        pin_defuddle(bot_dir)
