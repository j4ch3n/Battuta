"""Gemini image generation saved as local files; never returns image bytes or the API key."""

import asyncio
from datetime import date, timedelta
import hashlib
import logging
import os
from pathlib import Path
import shutil
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from ..config import GEMINI_PROXY_URL, IMAGE_MODELS, ImageModel, StudioConfig, StudioError, from_env

ASPECT_RATIOS = ("1:1", "3:4", "4:3", "9:16", "16:9")
IMAGE_SIZES = ("1K", "2K")
MAX_PROMPT = 8000
MAX_COUNT = 2
TIMEOUT_MS = 120_000
EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
MESSAGES = {
    "not_configured": "Image generation is not configured on this host",
    "invalid_request": "The image request was rejected as invalid",
    "safety_blocked": "The prompt or result was blocked by safety filters; rephrase the prompt",
    "permission_denied": "The image provider denied access; the key or billing needs attention",
    "model_not_found": "The configured image model was not found",
    "rate_limited": "The image provider is rate limiting requests; retry later",
    "quota_exceeded": "The image provider quota is exhausted; stop for today",
    "unavailable": "The image provider is unavailable; retry later",
    "deadline_exceeded": "The image provider timed out; retry once later",
    "storage_failed": "The image could not be saved on this host",
}

class ImageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    prompt: str = Field(min_length=1, max_length=MAX_PROMPT)
    aspect_ratio: Literal[*ASPECT_RATIOS] = "1:1"
    image_size: Literal[*IMAGE_SIZES] = "1K"
    count: int = Field(default=1, ge=1, le=MAX_COUNT)
    model: Literal[*IMAGE_MODELS] = Field(default_factory=lambda: IMAGE_MODELS[0])

    @field_validator("prompt")
    @classmethod
    def validate_prompt(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("prompt must not be blank")
        return value

    @model_validator(mode="after")
    def validate_model_size(self):
        if self.model == ImageModel.FLASH_LITE and self.image_size != "1K":
            raise ValueError("gemini-3.1-flash-lite-image only supports 1K images")
        return self


INPUT_SCHEMA = ImageRequest.model_json_schema()


def error(code: str) -> StudioError:
    return StudioError(code, MESSAGES[code])


def parse_request(arguments: dict, default_model: str) -> dict:
    """Validate tool arguments independently of client-side schema checks."""
    if not isinstance(arguments, dict):
        raise error("invalid_request")
    try:
        return ImageRequest.model_validate({"model": default_model, **arguments}).model_dump()
    except ValidationError:
        raise error("invalid_request") from None


def classify(exc: Exception) -> StudioError:
    """Map an SDK or transport failure to a structured error without echoing its text."""
    if isinstance(exc, TimeoutError) or "Timeout" in type(exc).__name__:
        return error("deadline_exceeded")
    status, code = getattr(exc, "status", None), getattr(exc, "code", None)
    if not isinstance(code, int):
        return error("unavailable")
    text = f"{getattr(exc, 'message', '')} {getattr(exc, 'details', '')}".lower()
    if code == 429 or status == "RESOURCE_EXHAUSTED":
        return error("quota_exceeded" if any(word in text for word in ("perday", "per day", "daily")) else "rate_limited")
    if code in (401, 403) or "api_key_invalid" in text or "api key not valid" in text:
        return error("permission_denied")
    if code == 404:
        return error("model_not_found")
    if code == 504:
        return error("deadline_exceeded")
    if code >= 500:
        return error("unavailable")
    if code == 400 and "safety" in text:
        return error("safety_blocked")
    return error("invalid_request")


def extract(response) -> tuple[tuple[bytes, str], str]:
    """Return the first non-thought image part and the visible text of a response."""
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        raise error("safety_blocked")
    parts = getattr(getattr(candidates[0], "content", None), "parts", None) or []
    parts = [part for part in parts if not getattr(part, "thought", None)]
    text = "\n".join(part.text for part in parts if getattr(part, "text", None))
    for part in parts:
        blob = getattr(part, "inline_data", None)
        if blob is not None and blob.data and (blob.mime_type or "") in EXTENSIONS:
            return (blob.data, blob.mime_type), text
    raise error("safety_blocked")


def private_dir(path: Path) -> None:
    path.mkdir(mode=0o700, exist_ok=True)
    path.chmod(0o700)


def prune_old_images(root: Path, today: date) -> None:
    if root.is_symlink() or root.parent.is_symlink():
        return
    cutoff = today - timedelta(days=60)
    for folder in root.iterdir():
        if folder.is_symlink() or not folder.is_dir():
            continue
        try:
            day = date.fromisoformat(folder.name)
        except ValueError:
            continue
        if folder.name == day.isoformat() and day < cutoff:
            shutil.rmtree(folder)


def save(root: Path, data: bytes, mime_type: str) -> Path:
    try:
        today = date.today()
        day = root / today.isoformat()
        for directory in (root.parent, root, day):
            private_dir(directory)
        path = day / f"{uuid.uuid4()}.{EXTENSIONS[mime_type]}"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        try:
            prune_old_images(root, today)
        except OSError:
            logging.warning("Could not remove old Studio image folders", exc_info=True)
        return path
    except OSError:
        raise error("storage_failed") from None


class ImageService:
    def __init__(self, config: StudioConfig | None, root: Path, client_factory=None):
        self.config, self.root = config, root
        self.client_factory = client_factory or self.default_client
        self.client = None

    @classmethod
    def from_env(cls, env, root: Path) -> "ImageService":
        return cls(from_env(env), root)

    @property
    def configured(self) -> bool:
        return self.config is not None and self.config.proxy_key is not None

    def default_client(self):
        from google import genai  # lazy: a missing or broken SDK must not affect speech

        # A custom base_url drops the SDK's default v1beta, so name it.
        options = genai.types.HttpOptions(base_url=GEMINI_PROXY_URL, api_version="v1beta", timeout=TIMEOUT_MS)
        return genai.Client(api_key=self.config.proxy_key.get_secret_value(), http_options=options)

    def generate_one(self, request: dict) -> tuple[tuple[bytes, str], str]:
        try:
            from google.genai import types

            if self.client is None:
                self.client = self.client_factory()
            response = self.client.models.generate_content(
                model=request["model"],
                contents=[request["prompt"]],
                config=types.GenerateContentConfig(
                    response_modalities=["IMAGE"],
                    image_config=types.ImageConfig(aspect_ratio=request["aspect_ratio"], image_size=request["image_size"]),
                ),
            )
        except StudioError:
            raise
        except Exception as exc:
            raise classify(exc) from None
        return extract(response)

    def generate(self, arguments: dict) -> dict:
        if not self.configured:
            raise error("not_configured")
        request = parse_request(arguments, self.config.image_model.value)
        images, texts = [], []
        for _ in range(request["count"]):
            (data, mime_type), text = self.generate_one(request)
            path = save(self.root, data, mime_type)
            images.append({"path": str(path), "mime_type": mime_type, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
            if text:
                texts.append(text)
        result = {"images": images, "model": request["model"]}
        if texts:
            result["text"] = "\n".join(texts)
        return result

    async def generate_async(self, arguments: dict) -> dict:
        return await asyncio.to_thread(self.generate, arguments)
