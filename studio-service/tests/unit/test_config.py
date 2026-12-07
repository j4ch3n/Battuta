import pytest
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings

from battuta_studio.config import DEFAULT_IMAGE_MODEL, ImageModel, StudioConfig, StudioError, from_env

KEY = "AIza-test-secret-value"


def test_empty_env_leaves_image_unconfigured_with_default_model():
    config = from_env({})
    assert isinstance(config, BaseSettings)
    assert config.gemini_api_key is None
    assert config.image_model == DEFAULT_IMAGE_MODEL
    assert isinstance(config.image_model, ImageModel)


@pytest.mark.parametrize("model", ["gemini-nano-banana-2.1", "gemini-3-pro-image", "gemini-3.1-flash-lite-image"])
def test_model_override_accepts_allowlisted_models(model):
    assert from_env({"GEMINI_API_KEY": KEY, "BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE": model}).image_model == model


def test_settings_reject_invalid_model_at_construction():
    with pytest.raises(ValidationError):
        StudioConfig(image_model="gemini-9-unknown")


@pytest.mark.parametrize("env", [
    {"BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE": "gemini-9-unknown"},
    {"GEMINI_API_KEY": "has space"},
    {"GEMINI_API_KEY": "line\nbreak"},
], ids=["model-not-allowlisted", "key-with-space", "key-with-newline"])
def test_invalid_values_raise_invalid_config(env):
    with pytest.raises(StudioError) as caught:
        from_env(env)
    assert caught.value.code == "invalid_config"
    assert "has space" not in caught.value.message


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_values_count_as_unset(blank):
    config = from_env({"GEMINI_API_KEY": blank, "BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE": blank})
    assert config.gemini_api_key is None and config.image_model == DEFAULT_IMAGE_MODEL


def test_other_google_names_are_never_read():
    assert from_env({"GOOGLE_API_KEY": KEY, "GOOGLE_MAP_SERVER_API_KEY": KEY}).gemini_api_key is None


def test_key_never_appears_in_repr_or_error_text():
    config = from_env({"GEMINI_API_KEY": KEY})
    assert isinstance(config.gemini_api_key, SecretStr)
    assert config.gemini_api_key.get_secret_value() == KEY
    assert KEY not in repr(config) and KEY not in str(config)
    assert KEY not in repr(config.model_dump())
    with pytest.raises(StudioError) as caught:
        from_env({"GEMINI_API_KEY": KEY, "BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE": "bad"})
    assert KEY not in caught.value.message


def test_explicit_env_mapping_ignores_ambient_values(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    monkeypatch.setenv("BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE", "gemini-3.1-flash-lite-image")
    assert from_env({}).gemini_api_key is None
    assert from_env({}).image_model == DEFAULT_IMAGE_MODEL
    assert StudioConfig().gemini_api_key is not None
    assert StudioConfig().image_model is ImageModel.FLASH_LITE


def test_settings_reject_invalid_ambient_model_at_construction(monkeypatch):
    monkeypatch.setenv("BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE", "gemini-9-unknown")
    with pytest.raises(ValidationError):
        StudioConfig()
