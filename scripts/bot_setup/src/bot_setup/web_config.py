"""Battuta-owned web fetch settings in pi-web-access's web configuration file.

Setup seeds a missing file from the profile and never replaces an existing one. The update
command rewrites only the OWNED_PATHS keys, keeps every other setting, and writes only after
showing each change.
"""

import copy
import json
from pathlib import Path

import click

from .env import read_env
from .files import safe_path
from .instances import instance_paths, worker_names
from .json_config import read_config, write_config

WEB_CONFIG = ".pi/web-search.json"
# Keys Battuta writes from the profile template. Any other key in a live file belongs to its owner.
# pi-web-access reads youtube, fetchRouting and customFetchProviders only at the top level; nested under fetchContent they are ignored.
OWNED_PATHS: tuple[tuple[str, ...], ...] = (
    ("fetchContent", "userAgent"),
    ("youtube", "enabled"),
    ("fetchRouting", "providers"),
    ("fetchRouting", "allowRemoteHostedProviders"),
    ("customFetchProviders", "caravan"),
)
_MISSING = object()


def _dotted(path: tuple[str, ...]) -> str:
    return ".".join(path)


def _lookup(data: dict, path: tuple[str, ...]):
    """The value at path, or _MISSING when a key is absent or an intermediate value is not an object."""
    value = data
    for key in path:
        if not isinstance(value, dict) or key not in value:
            return _MISSING
        value = value[key]
    return value


def _template_values(template: dict, template_path: Path) -> list[tuple[tuple[str, ...], object]]:
    values = []
    for path in OWNED_PATHS:
        value = _lookup(template, path)
        if value is _MISSING:
            raise click.ClickException(f"Web config template lacks {_dotted(path)}: {template_path}")
        values.append((path, value))
    return values


def owned_drift(live: dict, template: dict) -> list[str]:
    """Owned keys the template defines whose live value differs; a missing live key counts as drift."""
    drift = []
    for path in OWNED_PATHS:
        expected = _lookup(template, path)
        if expected is not _MISSING and _lookup(live, path) != expected:
            drift.append(_dotted(path))
    return drift


def merge_owned(live: dict, template: dict, *, live_path: Path, template_path: Path) -> dict:
    """A copy of live with the owned keys taken from template; every other key is kept as it was."""
    merged = copy.deepcopy(live)
    for path, value in _template_values(template, template_path):
        parent = merged
        for depth, key in enumerate(path[:-1]):
            parent = parent.setdefault(key, {})
            if not isinstance(parent, dict):
                raise click.ClickException(f"Expected a JSON object at {_dotted(path[:depth + 1])} in {live_path}")
        parent[path[-1]] = value
    return merged


def report_create_only_web_config(live: Path, template: Path) -> None:
    """Create-only setup keeps an existing file; say so when its Battuta-owned keys no longer match the profile."""
    if not live.is_file() or not template.is_file():
        return
    stale = owned_drift(read_config(live), read_config(template))
    if stale:
        click.echo(
            f"Kept existing web config {live}; Battuta-owned keys differ from the profile: {', '.join(stale)}. "
            "Run `battuta-bot-setup update-web-config` to review and apply them."
        )


def _show(value) -> str:
    return "(unset)" if value is _MISSING else json.dumps(value)


def update_live_web_config(root: Path, *, env_file: Path, home: Path, apply: bool) -> None:
    """Show the owned-key changes to each selected live web config; with apply, write them after every file is planned."""
    values = read_env(env_file)
    bots = [bot for bot in ("cos-bot", "manager-bot") if (root / "bots" / bot / "bot.toml").is_file()]
    plans = []
    for bot in [*bots, *worker_names(values, env_file)]:
        _, profile, private = instance_paths(root, home, bot, values)
        live = safe_path(private, WEB_CONFIG)
        if not live.exists():
            click.echo(f"{bot}: no web config at {live}; setup creates it when the instance is configured.")
            continue
        if not live.is_file():
            raise click.ClickException(f"Expected a regular web config file: {live}")
        template = profile / WEB_CONFIG
        if not template.is_file():
            raise click.ClickException(f"Missing web config template: {template}")
        current = read_config(live)
        updated = merge_owned(current, read_config(template), live_path=live, template_path=template)
        plans.append((bot, live, current, updated))
    for bot, live, current, updated in plans:
        changes = [(path, _lookup(current, path), _lookup(updated, path)) for path in OWNED_PATHS if _lookup(current, path) != _lookup(updated, path)]
        if not changes:
            click.echo(f"{bot}: owned web config is current at {live}.")
            continue
        click.echo(f"{bot}: {live}")
        for path, before, after in changes:
            click.echo(f"  {_dotted(path)}: {_show(before)} -> {_show(after)}")
        if apply:
            write_config(live, updated, ".web-")
            click.echo(f"{bot}: updated {live}.")
        else:
            click.echo(f"{bot}: not written; re-run with --apply to write these changes.")
