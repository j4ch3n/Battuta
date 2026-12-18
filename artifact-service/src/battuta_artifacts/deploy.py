"""Generated Wrangler config for private-app backends. Pure functions: no subprocess, no network."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .registry import ArtifactError

FORBIDDEN_KEYS = ("name", "routes", "route", "services", "workers_dev", "preview_urls", "account_id", "custom_domain", "vars")
GENERATED_CONFIG_NAME = ".wrangler-battuta.jsonc"
ACCESS_TEAM_DOMAIN_VAR = "BATTUTA_PRIVATE_ARTIFACT_ACCESS_TEAM_DOMAIN"
ACCESS_AUD_VAR = "BATTUTA_PRIVATE_ARTIFACT_ACCESS_AUD"
MODES = ("deploy", "preview")
_TEAM_DOMAIN_RE = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+")


def _strip_comments(text: str) -> str:
    out: list[str] = []
    i = 0
    n = len(text)
    in_string = False
    escaped = False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end == -1 else end
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end == -1:
                raise ArtifactError("unterminated block comment in JSONC")
            i = end + 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _strip_trailing_commas(text: str) -> str:
    out: list[str] = []
    in_string = False
    escaped = False
    for i, ch in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            out.append(ch)
            continue
        if ch == '"':
            in_string = True
        elif ch == ",":
            rest = text[i + 1:].lstrip()
            if rest[:1] in ("}", "]"):
                continue
        out.append(ch)
    return "".join(out)


def parse_jsonc(text: str) -> dict:
    """Parse JSON with comments and trailing commas (JSONC) into a dict."""
    try:
        data = json.loads(_strip_trailing_commas(_strip_comments(text)))
    except json.JSONDecodeError as exc:
        raise ArtifactError(f"invalid JSONC: {exc}") from exc
    if not isinstance(data, dict):
        raise ArtifactError("wrangler config must be a JSON object")
    return data


def load_author_config(path: Path) -> dict:
    """Load the app author's wrangler.jsonc and reject keys that battuta-artifact owns."""
    author = parse_jsonc(path.read_text(encoding="utf-8"))
    for key in FORBIDDEN_KEYS:
        if key in author:
            raise ArtifactError(f"wrangler.jsonc must not set {key}; battuta-artifact sets it")
    for key in ("main", "compatibility_date"):
        if not isinstance(author.get(key), str):
            raise ArtifactError(f"wrangler.jsonc must set {key} as a string")
    return author


@dataclass(frozen=True)
class Binding:
    binding: str
    service: str


@dataclass(frozen=True)
class AccessSettings:
    team_domain: str
    aud: str = field(repr=False)


def route_pattern(private_base_url: str, slug: str) -> str:
    try:
        host = urlsplit(private_base_url).hostname
    except ValueError as exc:
        raise ArtifactError("private artifact base URL is not a valid URL") from exc
    if not host:
        raise ArtifactError("private artifact base URL must include a hostname")
    return f"{host}/artifacts/a/{slug}/api/*"


def render_config(
    author: dict,
    *,
    slug: str,
    worker_name: str,
    bindings: list[Binding],
    mode: str,
    private_base_url: str | None = None,
    access: AccessSettings | None = None,
) -> dict:
    if mode not in MODES:
        raise ValueError(f"unknown deploy mode: {mode}")
    if mode == "deploy":
        if not private_base_url or access is None:
            raise ArtifactError("deploy requires the private artifact base URL and Access settings")
        app_id = slug
        injected = {
            "routes": [route_pattern(private_base_url, slug)],
            "vars": {"ACCESS_TEAM_DOMAIN": access.team_domain, "ACCESS_AUD": access.aud},
        }
    else:
        app_id = f"{slug}-dev"
        injected = {"vars": {"ACCESS_MODE": "preview"}}
    services = [
        {"binding": b.binding, "service": b.service, "props": {"appId": app_id}} for b in bindings
    ]
    return {
        **author,
        **injected,
        "name": worker_name,
        "workers_dev": False,
        "preview_urls": False,
        "services": services,
    }


def write_config(api_dir: Path, config: dict) -> Path:
    path = api_dir / GENERATED_CONFIG_NAME
    path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return path


def access_settings_from_env() -> AccessSettings:
    team_domain = os.environ.get(ACCESS_TEAM_DOMAIN_VAR, "").strip()
    aud = os.environ.get(ACCESS_AUD_VAR, "").strip()
    missing = [name for name, value in ((ACCESS_TEAM_DOMAIN_VAR, team_domain), (ACCESS_AUD_VAR, aud)) if not value]
    if missing:
        raise ArtifactError(f"missing required environment variable(s): {', '.join(missing)}")
    if not _TEAM_DOMAIN_RE.fullmatch(team_domain.lower()):
        raise ArtifactError(f"{ACCESS_TEAM_DOMAIN_VAR} must be a bare hostname without scheme or path")
    return AccessSettings(team_domain=team_domain.lower(), aud=aud)
