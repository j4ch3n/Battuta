"""Opt-in live check of the real image path through the running LiteLLM proxy: one call, run manually only.

Runs only with BATTUTA_STUDIO_LIVE=1 and LITELLM_MASTER_KEY set; never part of the default run or CI.
"""

import logging
import os

import pytest

from battuta_studio.config import DEFAULT_IMAGE_MODEL, StudioError
from battuta_studio.image.service import ImageService

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}


def has_magic(data: bytes, mime_type: str) -> bool:
    if mime_type == "image/png":
        return data.startswith(PNG_MAGIC)
    if mime_type == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    return mime_type == "image/webp" and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
MAX_BYTES = 8 * 1024 * 1024

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("BATTUTA_STUDIO_LIVE") != "1" or not os.environ.get("LITELLM_MASTER_KEY"),
        reason="set BATTUTA_STUDIO_LIVE=1 and LITELLM_MASTER_KEY with the proxy running to run the live image check",
    ),
]


class RedactKey(logging.Filter):
    def __init__(self, secret: str):
        super().__init__()
        self.secret = secret

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if self.secret in message:
            record.msg, record.args = message.replace(self.secret, "***"), None
        return True


def test_generates_one_image(tmp_path, caplog):
    key = os.environ["LITELLM_MASTER_KEY"].strip()
    redact = RedactKey(key)
    handlers = [caplog.handler, *logging.getLogger().handlers]
    for handler in handlers:
        handler.addFilter(redact)
    try:
        service = ImageService.from_env(os.environ, tmp_path / "studio-service/images")
        model = os.environ.get("BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE", "").strip() or DEFAULT_IMAGE_MODEL
        try:
            result = service.generate(
                {"prompt": "A plain blue circle on a white background", "aspect_ratio": "1:1", "image_size": "1K", "count": 1, "model": model}
            )
        except StudioError as exc:
            raise AssertionError(f"live image generation failed: {exc.code}") from None
    finally:
        for handler in handlers:
            handler.removeFilter(redact)

    assert result["model"] == model
    assert len(result["images"]) == 1
    image = result["images"][0]
    assert image["mime_type"] in EXTENSIONS and image["path"].endswith(EXTENSIONS[image["mime_type"]])
    path = service.root.joinpath(*image["path"].split("/")[-2:])
    data = path.read_bytes()
    assert has_magic(data, image["mime_type"])
    assert 0 < len(data) < MAX_BYTES
