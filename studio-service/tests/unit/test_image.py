import hashlib
import json
import re
import shutil
import stat
from datetime import date, timedelta

import pytest
from google.genai import errors, types
from pydantic import BaseModel

from battuta_studio.config import DEFAULT_IMAGE_MODEL, GEMINI_PROXY_URL, StudioConfig, StudioError
from battuta_studio.image import service as image_service
from battuta_studio.image.service import ImageService

KEY = "AIza-test-secret-value"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 24


def image_part(data=PNG, mime="image/png", **extra):
    return types.Part(inline_data=types.Blob(data=data, mime_type=mime), **extra)


def response(*parts):
    return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=list(parts)))])


class Models:
    def __init__(self, *outcomes):
        self.outcomes, self.calls = list(outcomes), []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def make(tmp_path, *outcomes, key=KEY):
    models = Models(*outcomes)
    client = type("Client", (), {"models": models})()
    service = ImageService(StudioConfig(proxy_key=key), tmp_path / "studio-service/images", client_factory=lambda: client)
    return service, models


def generate(service, **arguments):
    return service.generate({"prompt": "a lighthouse", **arguments})


@pytest.fixture
def today(monkeypatch):
    fixed = date(2026, 12, 7)

    class FixedDate(date):
        @classmethod
        def today(cls):
            return fixed

    monkeypatch.setattr(image_service, "date", FixedDate)
    return fixed


def test_success_writes_private_files_and_returns_metadata(tmp_path):
    service, models = make(tmp_path, response(image_part(b"first-png"), types.Part(text="caption")), response(image_part(b"second-png")))
    result = generate(service, count=2, aspect_ratio="16:9", image_size="2K")
    assert result["model"] == DEFAULT_IMAGE_MODEL and result["text"] == "caption"
    assert [image["bytes"] for image in result["images"]] == [9, 10]
    for image, data in zip(result["images"], (b"first-png", b"second-png")):
        path = service.root.joinpath(*image["path"].split("/")[-2:])
        assert re.fullmatch(r".*/\d{4}-\d{2}-\d{2}/[0-9a-f-]{36}\.png", image["path"])
        assert path.read_bytes() == data and image["sha256"] == hashlib.sha256(data).hexdigest()
        assert image["mime_type"] == "image/png"
        assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert len(models.calls) == 2
    config = models.calls[0]["config"]
    assert config.response_modalities == ["IMAGE"]
    assert (config.image_config.aspect_ratio, config.image_config.image_size) == ("16:9", "2K")
    assert json.dumps(result)  # JSON-serialisable, no raw bytes


def test_writing_image_removes_only_date_folders_older_than_60_days(tmp_path, today):
    service, _ = make(tmp_path, response(image_part()))
    cutoff = today - timedelta(days=60)
    old = service.root / (cutoff - timedelta(days=1)).isoformat()
    boundary = service.root / cutoff.isoformat()
    newer = service.root / (cutoff + timedelta(days=1)).isoformat()
    unrelated = service.root / "keep-me"
    for folder in (old, boundary, newer, unrelated):
        folder.mkdir(parents=True)
        (folder / "image.png").write_bytes(PNG)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "image.png").write_bytes(PNG)
    (service.root / (cutoff - timedelta(days=2)).isoformat()).symlink_to(outside, target_is_directory=True)

    result = generate(service)

    assert not old.exists()
    assert all((folder / "image.png").read_bytes() == PNG for folder in (boundary, newer, unrelated, outside))
    assert result["images"][0]["path"] and (service.root / (cutoff - timedelta(days=2)).isoformat()).is_symlink()


def test_cleanup_failure_does_not_lose_successfully_written_image(tmp_path, monkeypatch, caplog, today):
    service, _ = make(tmp_path, response(image_part()))
    old = service.root / (today - timedelta(days=61)).isoformat()
    old.mkdir(parents=True)
    (old / "image.png").write_bytes(PNG)

    def cannot_remove(path):
        raise PermissionError("folder is locked")

    monkeypatch.setattr(shutil, "rmtree", cannot_remove)
    result = generate(service)

    assert (service.root / today.isoformat() / result["images"][0]["path"].split("/")[-1]).exists()
    assert old.exists()
    assert "old Studio image" in caplog.text


def test_symlinked_image_root_never_prunes_target(tmp_path, today):
    service, _ = make(tmp_path, response(image_part()))
    target = tmp_path / "outside"
    old = target / (today - timedelta(days=61)).isoformat()
    old.mkdir(parents=True)
    (old / "image.png").write_bytes(PNG)
    service.root.parent.mkdir(parents=True)
    service.root.symlink_to(target, target_is_directory=True)

    generate(service)

    assert (old / "image.png").read_bytes() == PNG


@pytest.mark.parametrize("data,mime,extension,magic", [
    (PNG, "image/png", "png", lambda d: d.startswith(b"\x89PNG\r\n\x1a\n")),
    (JPEG, "image/jpeg", "jpg", lambda d: d.startswith(b"\xff\xd8\xff")),
    (WEBP, "image/webp", "webp", lambda d: d[:4] == b"RIFF" and d[8:12] == b"WEBP"),
], ids=["png", "jpeg", "webp"])
def test_extension_and_metadata_follow_the_returned_mime_type(tmp_path, data, mime, extension, magic):
    service, _ = make(tmp_path, response(image_part(data, mime)))
    image = generate(service)["images"][0]
    path = service.root.joinpath(*image["path"].split("/")[-2:])
    assert path.suffix == f".{extension}" and image["mime_type"] == mime
    assert magic(path.read_bytes()) and path.read_bytes() == data
    assert image["bytes"] == len(data) and image["sha256"] == hashlib.sha256(data).hexdigest()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_defaults_and_model_override(tmp_path):
    service, models = make(tmp_path, response(image_part()))
    generate(service, model="gemini-3.1-flash-lite-image")
    call = models.calls[0]
    assert call["model"] == "gemini-3.1-flash-lite-image" and call["contents"] == ["a lighthouse"]
    assert (call["config"].image_config.aspect_ratio, call["config"].image_config.image_size) == ("1:1", "1K")


def test_image_request_model_drives_tool_schema():
    assert issubclass(image_service.ImageRequest, BaseModel)
    schema = image_service.ImageRequest.model_json_schema()
    assert image_service.INPUT_SCHEMA == schema
    assert schema["required"] == ["prompt"]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["prompt"]["minLength"] == 1
    assert schema["properties"]["prompt"]["maxLength"] == 8000
    assert schema["properties"]["aspect_ratio"]["enum"] == list(image_service.ASPECT_RATIOS)
    assert schema["properties"]["image_size"]["enum"] == list(image_service.IMAGE_SIZES)
    assert schema["properties"]["model"]["enum"] == list(image_service.IMAGE_MODELS)
    assert "default" not in schema["properties"]["model"]
    assert schema["properties"]["count"]["minimum"] == 1
    assert schema["properties"]["count"]["maximum"] == 2


def test_configured_default_model_applies_when_request_omits_model(tmp_path):
    service, models = make(tmp_path, response(image_part()))
    service.config = StudioConfig(proxy_key=KEY, image_model="gemini-3-pro-image")
    generate(service)
    assert models.calls[0]["model"] == "gemini-3-pro-image"


@pytest.mark.parametrize("configured,overrides", [
    ("gemini-3.1-flash-lite-image", {}),
    ("gemini-nano-banana-2.1", {"model": "gemini-3.1-flash-lite-image"}),
])
def test_lite_model_rejects_2k_before_call(tmp_path, configured, overrides):
    service, models = make(tmp_path, response(image_part()))
    service.config = StudioConfig(proxy_key=KEY, image_model=configured)
    with pytest.raises(StudioError) as caught:
        service.generate({"prompt": "a lighthouse", "image_size": "2K", **overrides})
    assert caught.value.code == "invalid_request"
    assert models.calls == []


def test_pro_model_allows_2k(tmp_path):
    service, models = make(tmp_path, response(image_part()))
    service.generate({"prompt": "a lighthouse", "model": "gemini-3-pro-image", "image_size": "2K"})
    assert models.calls[0]["model"] == "gemini-3-pro-image"
    assert models.calls[0]["config"].image_config.image_size == "2K"


def test_thought_parts_are_ignored(tmp_path):
    service, _ = make(tmp_path, response(image_part(b"draft", thought=True), types.Part(text="thinking", thought=True), image_part(b"final")))
    result = generate(service)
    assert result["images"][0]["bytes"] == 5 and "text" not in result


@pytest.mark.parametrize("outcome", [
    response(types.Part(text="I cannot draw that")),
    types.GenerateContentResponse(candidates=[]),
    types.GenerateContentResponse(),
    response(image_part(b"", "image/png")),
    response(image_part(b"x", "application/pdf")),
], ids=["text-only", "no-candidates", "empty-response", "empty-bytes", "unexpected-mime"])
def test_response_without_usable_image_is_safety_blocked(tmp_path, outcome):
    service, models = make(tmp_path, outcome)
    with pytest.raises(StudioError) as caught:
        generate(service)
    assert caught.value.code == "safety_blocked" and len(models.calls) == 1
    assert not service.root.exists() or not any(service.root.rglob("*.*"))


@pytest.mark.parametrize("arguments", [
    {"prompt": ""}, {"prompt": "  "}, {"prompt": "x" * 8001}, {"prompt": 5}, {},
    {"prompt": "p", "aspect_ratio": "2:1"}, {"prompt": "p", "image_size": "4K"},
    {"prompt": "p", "count": 0}, {"prompt": "p", "count": 3}, {"prompt": "p", "count": True}, {"prompt": "p", "count": "1"},
    {"prompt": "p", "model": "gemini-9-unknown"}, {"prompt": "p", "extra": 1},
])
def test_invalid_requests_never_call_gemini(tmp_path, arguments):
    service, models = make(tmp_path)
    with pytest.raises(StudioError) as caught:
        service.generate(arguments)
    assert caught.value.code == "invalid_request" and models.calls == []


def api_error(code, status, message="boom", extra=None):
    return errors.APIError(code, {"error": {"code": code, "status": status, "message": message, **(extra or {})}})


@pytest.mark.parametrize("failure,expected", [
    (api_error(400, "INVALID_ARGUMENT"), "invalid_request"),
    (api_error(400, "FAILED_PRECONDITION"), "invalid_request"),
    (api_error(400, "INVALID_ARGUMENT", "Request blocked for SAFETY reasons"), "safety_blocked"),
    (api_error(400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key."), "permission_denied"),
    (api_error(403, "PERMISSION_DENIED"), "permission_denied"),
    (api_error(404, "NOT_FOUND"), "model_not_found"),
    (api_error(429, "RESOURCE_EXHAUSTED", "Too many requests"), "rate_limited"),
    (api_error(429, "RESOURCE_EXHAUSTED", "Quota exceeded for GenerateRequestsPerDay"), "quota_exceeded"),
    (api_error(500, "INTERNAL"), "unavailable"),
    (api_error(503, "UNAVAILABLE"), "unavailable"),
    (api_error(504, "DEADLINE_EXCEEDED"), "deadline_exceeded"),
    (TimeoutError("read timed out"), "deadline_exceeded"),
    (ConnectionError("refused"), "unavailable"),
], ids=lambda value: value if isinstance(value, str) else type(value).__name__)
def test_gemini_failures_map_to_codes_with_a_single_call(tmp_path, failure, expected):
    service, models = make(tmp_path, failure)
    with pytest.raises(StudioError) as caught:
        generate(service)
    assert caught.value.code == expected and len(models.calls) == 1
    assert caught.value.message == image_service.MESSAGES[expected]


def test_error_text_never_carries_key_or_request(tmp_path):
    service, _ = make(tmp_path, api_error(403, "PERMISSION_DENIED", f"bad key {KEY} for prompt 'a lighthouse'"))
    with pytest.raises(StudioError) as caught:
        generate(service)
    assert KEY not in caught.value.message and "lighthouse" not in caught.value.message
    assert KEY not in repr(service.config) and KEY not in str(vars(caught.value))


def test_missing_key_is_not_configured_without_calling_gemini(tmp_path):
    service, models = make(tmp_path, key=None)
    assert not service.configured
    with pytest.raises(StudioError) as caught:
        generate(service)
    assert caught.value.code == "not_configured" and models.calls == []


def test_invalid_config_fails_before_image_service_starts(tmp_path):
    with pytest.raises(StudioError) as caught:
        ImageService.from_env({"LITELLM_MASTER_KEY": KEY, "BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE": "nope"}, tmp_path)
    assert caught.value.code == "invalid_config" and KEY not in caught.value.message


def test_unwritable_storage_is_storage_failed(tmp_path):
    service, models = make(tmp_path, response(image_part()))
    service.root.parent.parent.joinpath("studio-service").write_text("a file blocks the directory")
    with pytest.raises(StudioError) as caught:
        generate(service)
    assert caught.value.code == "storage_failed"


def test_default_client_gets_explicit_key_and_ignores_google_api_key(tmp_path, monkeypatch):
    from google import genai

    seen = {}

    class Client:
        def __init__(self, **kwargs):
            seen.update(kwargs)
            self.models = Models(response(image_part()))

    monkeypatch.setenv("GOOGLE_API_KEY", "google-env-key")
    monkeypatch.setattr(genai, "Client", Client)
    service = ImageService(StudioConfig(proxy_key=KEY), tmp_path / "studio-service/images")
    generate(service)
    assert seen["api_key"] == KEY and seen["http_options"].timeout == image_service.TIMEOUT_MS
    assert (seen["http_options"].base_url, seen["http_options"].api_version) == (GEMINI_PROXY_URL, "v1beta")


def test_missing_sdk_surfaces_as_unavailable(tmp_path):
    def broken():
        raise ImportError("google-genai is broken")

    service = ImageService(StudioConfig(proxy_key=KEY), tmp_path / "studio-service/images", client_factory=broken)
    with pytest.raises(StudioError) as caught:
        generate(service)
    assert caught.value.code == "unavailable"


def test_broken_sdk_import_only_affects_image_generation(tmp_path, monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "google.genai", None)
    service = ImageService(StudioConfig(proxy_key=KEY), tmp_path / "studio-service/images")
    with pytest.raises(StudioError) as caught:
        generate(service)
    assert caught.value.code == "unavailable"


def test_server_import_does_not_load_the_sdk():
    import subprocess
    import sys

    code = "import sys, battuta_studio.server; sys.exit('google.genai' in sys.modules)"
    assert subprocess.run([sys.executable, "-I", "-c", code], check=False).returncode == 0
