"""Manifest-derived private paths and create-only Pi model preferences."""

import json
from pathlib import Path
import re

import click

from .files import safe_path, write_file
from .json_config import read_config
from .manifest import BotManifest, Defaults

PRIVATE_BASE = Path(".battuta/pi-bots")


def resolve_agent_dir(manifest: BotManifest, instance: str, home: Path) -> Path:
    if manifest.runtime is None or manifest.bot is None:
        raise click.ClickException("Bot manifest requires bot and runtime sections")
    role = manifest.bot.role
    if not (re.fullmatch(r"worker-[1-9][0-9]*", instance) if role == "worker" else instance == f"{role}-bot"):
        raise click.ClickException("Invalid instance for bot profile")
    relative = manifest.runtime.pi_coding_agent_dir
    if ("{instance}" in relative) != (role == "worker"):
        raise click.ClickException("Only worker paths must contain {instance}")
    relative = relative.replace("{instance}", instance)
    if "{" in relative or "}" in relative or Path(relative).name != ".pi" or len(Path(relative).parts) < 2:
        raise click.ClickException("Agent directory must end in .pi and use only {instance} substitution")
    target = safe_path(home / PRIVATE_BASE, relative)
    if target.exists() and not target.is_dir():
        raise click.ClickException(f"Expected a private agent directory: {target}")
    return target


def initialize_settings_if_missing(agent_dir: Path, defaults: Defaults, *, initial_settings: dict | None = None) -> bool:
    path = safe_path(agent_dir, "settings.json")
    if path.exists():
        if not path.is_file():
            raise click.ClickException(f"Expected private regular settings: {path}")
        read_config(path)
        return False
    content = json.dumps({
        **(initial_settings or {}),
        "defaultThinkingLevel": defaults.thinking,
    }, indent=2) + "\n"
    if not write_file(path, content.encode(), policy="create-only"):
        read_config(path)
        return False
    return True


CLAUDE_DIRECTSDK = "claude-directsdk"


def check_claude_catalog(agent_dir: Path, model: str) -> None:
    """Stop before launch when the private catalog snapshot has no claude-directsdk models at all.

    Pi fails with a generic model-not-found error when the provider's list is empty or missing. The snapshot is
    written only by the owner's interactive catalog refresh (docs/model-proxy-setup.md), so name that step here.
    A non-empty list that lacks the manifest model is accepted; Pi's own fallback applies to that case.
    """
    provider = model.partition("/")[0]
    if provider != CLAUDE_DIRECTSDK:
        return
    store = agent_dir / "models-store.json"
    try:
        data = json.loads(store.read_text(encoding="utf-8")) if store.is_file() else {}
    except (OSError, ValueError) as error:
        raise click.ClickException(f"Cannot read the model catalog snapshot {store}: {error}") from error
    entry = data.get(provider) if isinstance(data, dict) else None
    models = entry.get("models") if isinstance(entry, dict) else None
    if not isinstance(models, list) or not models:
        raise click.ClickException(
            f'The private catalog snapshot {store} has no claude-directsdk models for "{model}". '
            "Run the owner catalog preparation in docs/model-proxy-setup.md before launching."
        )


def model_args(defaults: Defaults) -> list[str]:
    """The manifest model is passed on every launch; settings.json is never the source."""
    return ["--model", defaults.model]
