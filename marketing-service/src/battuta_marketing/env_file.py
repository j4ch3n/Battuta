"""The service's private settings file, ~/.battuta/.env.marketer, read by the service itself on each call.

It holds only the settings this service reads from its environment: GOOGLE_APPLICATION_CREDENTIALS (the absolute path to
the service-account key, which is not read here), and the Cloudflare account ID and read-only D1 token for the sign-up
totals (never the publishing token). A variable already in the process environment wins. A missing file is not an error.
A file readable by its group or others is refused; the error names the path and never a value.
"""

import os
import stat
from pathlib import Path

ENV_FILE_NAME = ".env.marketer"
SETTINGS_VARIABLES = (
    "GOOGLE_APPLICATION_CREDENTIALS",
    "BATTUTA_CLOUDFLARE_ACCOUNT_ID",
    "BATTUTA_CLOUDFLARE_D1_READ_TOKEN",
)


class SettingsFileError(RuntimeError):
    """The settings file cannot be used. The message names the path and never a value."""


def settings_file() -> Path:
    return Path.home() / ".battuta" / ENV_FILE_NAME


def load() -> None:
    """Sets each settings variable the file gives that the process environment does not already have."""
    path = settings_file()
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        return
    except OSError as error:
        raise SettingsFileError(f"the settings file {path} cannot be read ({type(error).__name__})") from error
    if mode & (stat.S_IRGRP | stat.S_IROTH):
        raise SettingsFileError(f"the settings file {path} is readable by its group or others: set its mode to 0600")
    for name, value in _read(path).items():
        if name in SETTINGS_VARIABLES and name not in os.environ and value:
            os.environ[name] = value


def _read(path: Path) -> dict[str, str]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise SettingsFileError(f"the settings file {path} cannot be read ({type(error).__name__})") from error
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        values[name.strip()] = value.strip().strip("\"'")
    return values
