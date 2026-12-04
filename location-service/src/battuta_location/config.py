"""Settings, limits and the error type shared by the location service."""

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PORT = 8904
RETENTION_SECONDS = 7 * 86400
PLACES_DAILY_LIMIT = 500
GEOCODE_DAILY_LIMIT = 500
OVERPASS_DAILY_LIMIT = 200


class LocationError(Exception):
    """A failure with a stable code; the message never carries keys, coordinates or upstream payloads."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    # repr=False keeps the key out of logs and tracebacks.
    server_key: str | None = field(default=None, repr=False)
    port: int = DEFAULT_PORT

    @property
    def store_path(self) -> Path:
        return self.data_dir / "location.sqlite3"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            data_dir=Path.home() / ".battuta" / "location-service",
            server_key=os.environ.get("GOOGLE_MAP_SERVER_API_KEY") or None,
        )
