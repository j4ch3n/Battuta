"""Studio settings read from the process environment."""

from collections.abc import Mapping
from dataclasses import dataclass, field

DEFAULT_IMAGE_MODEL = "gemini-nano-banana-2.1"
IMAGE_MODELS = ("gemini-nano-banana-2.1", "gemini-3.1-flash-image", "gemini-3.1-flash-lite-image")


class StudioError(Exception):
    """Structured error whose message is safe to return to tool callers."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class StudioConfig:
    gemini_api_key: str | None = field(default=None, repr=False)
    image_model: str = DEFAULT_IMAGE_MODEL

    def __repr__(self) -> str:
        return f"StudioConfig(image_configured={self.gemini_api_key is not None}, image_model={self.image_model!r})"


def from_env(env: Mapping[str, str]) -> StudioConfig:
    """Read GEMINI_API_KEY and BATTUTA_STUDIO_IMAGE_MODEL; other Google names are never read."""
    key = (env.get("GEMINI_API_KEY") or "").strip() or None
    if key is not None and any(char.isspace() or not char.isprintable() for char in key):
        raise StudioError("invalid_config", "GEMINI_API_KEY is malformed")
    model = (env.get("BATTUTA_STUDIO_IMAGE_MODEL") or "").strip() or DEFAULT_IMAGE_MODEL
    if model not in IMAGE_MODELS:
        raise StudioError("invalid_config", f"BATTUTA_STUDIO_IMAGE_MODEL must be one of: {', '.join(IMAGE_MODELS)}")
    return StudioConfig(gemini_api_key=key, image_model=model)
