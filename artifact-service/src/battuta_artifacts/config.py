"""Configuration shared by the CLI and HTTP service."""

import os
from pathlib import Path
from urllib.parse import urlsplit

PUBLIC_BASE_URL_VAR = "BATTUTA_PUBLIC_ARTIFACT_BASE_URL"


def database_path() -> Path:
    return Path(os.environ.get("BATTUTA_ARTIFACT_DB", "~/.battuta/artifacts/registry.sqlite3")).expanduser().absolute()


def private_base_url() -> str:
    value = os.environ.get("BATTUTA_PRIVATE_ARTIFACT_BASE_URL", "").rstrip("/")
    if not value:
        raise ValueError("BATTUTA_PRIVATE_ARTIFACT_BASE_URL is required")
    return value


def _public_host() -> str:
    try:
        parts = urlsplit(os.environ.get(PUBLIC_BASE_URL_VAR, ""))
        valid = (parts.scheme == "https" and parts.hostname is not None and parts.netloc.lower() == parts.hostname
                 and parts.path in ("", "/") and not parts.query and not parts.fragment)
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(f"{PUBLIC_BASE_URL_VAR} must be https://<domain> without a port, path, query or credentials")
    return parts.hostname


def public_artifact_base_url() -> str:
    return f"https://{_public_host()}"


def public_domain() -> str:
    return _public_host()
