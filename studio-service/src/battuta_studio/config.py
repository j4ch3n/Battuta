"""Studio settings read from the process environment."""

from collections.abc import Mapping
from enum import StrEnum

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class ImageModel(StrEnum):
    NANO_BANANA = "gemini-nano-banana-2.1"
    PRO = "gemini-3-pro-image"
    FLASH_LITE = "gemini-3.1-flash-lite-image"


DEFAULT_IMAGE_MODEL = ImageModel.NANO_BANANA.value
IMAGE_MODELS = tuple(model.value for model in ImageModel)


class StudioError(Exception):
    """Structured error whose message is safe to return to tool callers."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class StudioConfig(BaseSettings):
    model_config = SettingsConfigDict(populate_by_name=True, frozen=True)

    gemini_api_key: SecretStr | None = Field(default=None, validation_alias="GEMINI_API_KEY", repr=False)
    image_model: ImageModel = Field(default=ImageModel.NANO_BANANA, validation_alias="BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE")

    @field_validator("gemini_api_key", mode="before")
    @classmethod
    def validate_key(cls, value):
        if isinstance(value, str):
            value = value.strip() or None
            if value is not None and any(char.isspace() or not char.isprintable() for char in value):
                raise ValueError("GEMINI_API_KEY is malformed")
        return value

    @field_validator("image_model", mode="before")
    @classmethod
    def validate_model(cls, value):
        if isinstance(value, str):
            value = value.strip() or DEFAULT_IMAGE_MODEL
        return value


def from_env(env: Mapping[str, str]) -> StudioConfig:
    """Read GEMINI_API_KEY and BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE; other Google names are never read."""
    try:
        return StudioConfig(gemini_api_key=env.get("GEMINI_API_KEY"), image_model=env.get("BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE") or DEFAULT_IMAGE_MODEL)
    except ValidationError as exc:
        if any("GEMINI_API_KEY" in error["loc"] for error in exc.errors()):
            raise StudioError("invalid_config", "GEMINI_API_KEY is malformed") from None
        raise StudioError("invalid_config", f"BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE must be one of: {', '.join(IMAGE_MODELS)}") from None
