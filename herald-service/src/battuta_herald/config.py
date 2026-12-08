"""Settings, path defaults, and domain errors for Battuta Herald."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8905
DEFAULT_FAILURE_COOLDOWN_SECONDS = 21600
DEFAULT_MAX_TIMEOUT_SECONDS = 900
DEFAULT_UV_BIN = "uv"

DRILL_ID_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
JOB_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{1,80}$")


class HeraldError(Exception):
    """Domain error with a stable machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _parse_int(
    source: Mapping[str, str],
    key: str,
    default: int,
    *,
    min_value: int,
    max_value: int | None = None,
) -> int:
    raw = source.get(key)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise HeraldError("invalid_config", f"{key} must be an integer") from exc
    if value < min_value or (max_value is not None and value > max_value):
        bound = f"{min_value}..{max_value}" if max_value is not None else f">= {min_value}"
        raise HeraldError("invalid_config", f"{key} must be in range {bound}")
    return value


@dataclass(frozen=True)
class Settings:
    """Runtime configuration for the Herald daemon and CLI."""

    drills_dir: Path
    db_path: Path
    locks_dir: Path
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    # repr=False keeps credentials out of logs and tracebacks.
    gemini_api_key: str | None = field(default=None, repr=False)
    spark_local_token: str | None = field(default=None, repr=False)
    owner_timezone: str | None = None
    supabase_url: str | None = None
    supabase_secret_key: str | None = field(default=None, repr=False)
    failure_cooldown_seconds: int = DEFAULT_FAILURE_COOLDOWN_SECONDS
    max_timeout_seconds: int = DEFAULT_MAX_TIMEOUT_SECONDS
    uv_bin: str = DEFAULT_UV_BIN

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        """Load settings from `env` (or `os.environ` when omitted)."""
        source: Mapping[str, str] = os.environ if env is None else env
        battuta_home = Path.home() / ".battuta"

        drills_raw = source.get("HERALD_DRILLS_DIR") or str(battuta_home / "herald-drills")
        db_raw = source.get("HERALD_DB_PATH") or str(battuta_home / "herald.db")
        locks_raw = source.get("HERALD_LOCKS_DIR") or str(battuta_home / "herald-locks")
        owner_timezone = source.get("HERALD_OWNER_TIMEZONE") or None
        if owner_timezone:
            try:
                ZoneInfo(owner_timezone)
            except (ZoneInfoNotFoundError, ValueError):
                raise HeraldError("invalid_config", "HERALD_OWNER_TIMEZONE must be a valid IANA timezone") from None

        return cls(
            drills_dir=Path(drills_raw).expanduser(),
            db_path=Path(db_raw).expanduser(),
            locks_dir=Path(locks_raw).expanduser(),
            host=source.get("HERALD_HOST") or DEFAULT_HOST,
            port=_parse_int(source, "HERALD_PORT", DEFAULT_PORT, min_value=1, max_value=65535),
            gemini_api_key=source.get("GEMINI_API_KEY") or None,
            spark_local_token=source.get("SPARK_LOCAL_TOKEN") or None,
            owner_timezone=owner_timezone,
            supabase_url=source.get("SUPABASE_URL") or None,
            supabase_secret_key=source.get("SUPABASE_SECRET_KEY") or None,
            failure_cooldown_seconds=_parse_int(
                source,
                "HERALD_FAILURE_COOLDOWN_SECONDS",
                DEFAULT_FAILURE_COOLDOWN_SECONDS,
                min_value=0,
            ),
            max_timeout_seconds=_parse_int(
                source,
                "HERALD_MAX_TIMEOUT_SECONDS",
                DEFAULT_MAX_TIMEOUT_SECONDS,
                min_value=5,
            ),
            uv_bin=source.get("HERALD_UV_BIN") or DEFAULT_UV_BIN,
        )
