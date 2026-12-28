"""Studio settings read from the process environment."""

from collections.abc import Mapping
from enum import StrEnum

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class ImageModel(StrEnum):
    # LiteLLM proxy aliases, not upstream model IDs.
    NANO_BANANA = "image-nano-banana"
    PRO = "image-pro"
    FLASH_LITE = "image-flash-lite"


DEFAULT_IMAGE_MODEL = ImageModel.NANO_BANANA.value
# The host LiteLLM proxy's Gemini-native route; it maps these aliases to upstream models and holds the key.
GEMINI_PROXY_URL = "http://127.0.0.1:8908"
IMAGE_MODELS = tuple(model.value for model in ImageModel)


class StudioError(Exception):
    """Structured error whose message is safe to return to tool callers."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class StudioConfig(BaseSettings):
    model_config = SettingsConfigDict(populate_by_name=True, frozen=True)

    proxy_key: SecretStr | None = Field(default=None, validation_alias="LITELLM_MASTER_KEY", repr=False)
    image_model: ImageModel = Field(default=ImageModel.NANO_BANANA, validation_alias="BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE")

    @field_validator("proxy_key", mode="before")
    @classmethod
    def validate_key(cls, value):
        if isinstance(value, str):
            value = value.strip() or None
            if value is not None and any(char.isspace() or not char.isprintable() for char in value):
                raise ValueError("LITELLM_MASTER_KEY is malformed")
        return value

    @field_validator("image_model", mode="before")
    @classmethod
    def validate_model(cls, value):
        if isinstance(value, str):
            value = value.strip() or DEFAULT_IMAGE_MODEL
        return value


def from_env(env: Mapping[str, str]) -> StudioConfig:
    """Read LITELLM_MASTER_KEY and BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE; Google key names are never read."""
    try:
        return StudioConfig(proxy_key=env.get("LITELLM_MASTER_KEY"), image_model=env.get("BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE") or DEFAULT_IMAGE_MODEL)
    except ValidationError as exc:
        if any("LITELLM_MASTER_KEY" in error["loc"] for error in exc.errors()):
            raise StudioError("invalid_config", "LITELLM_MASTER_KEY is malformed") from None
        raise StudioError("invalid_config", f"BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE must be one of: {', '.join(IMAGE_MODELS)}") from None
