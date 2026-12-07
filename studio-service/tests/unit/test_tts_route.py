import pytest
from starlette.testclient import TestClient

from battuta_studio.config import StudioConfig
from battuta_studio.image.service import ImageService
from battuta_studio.server import create_mcp_app


class Engine:
    def synthesize(self, text):
        return b"ogg:" + text.encode()


def test_tts_route_returns_ogg_bytes():
    with TestClient(create_mcp_app(lambda: Engine())) as client:
        response = client.post("/tts", content=b"hello")
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/ogg"
    assert response.content == b"ogg:hello"


@pytest.mark.parametrize("body", [b"", b"   ", b"\xff", b"x" * 4001],
                         ids=["empty", "blank", "invalid-utf8", "too-long"])
def test_tts_route_rejects_invalid_text(body):
    with TestClient(create_mcp_app(lambda: Engine())) as client:
        response = client.post("/tts", content=body)
    assert response.status_code in {400, 413}


def test_tts_route_rejects_oversized_body_with_413():
    with TestClient(create_mcp_app(lambda: Engine())) as client:
        assert client.post("/tts", content=b"x" * 16_385).status_code == 413


def test_health_is_ok_for_speech_without_image_key():
    with TestClient(create_mcp_app(lambda: Engine())) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"ready": True, "speech": True, "image": "not_configured"}


def test_health_reports_configured_image_without_calling_gemini(tmp_path):
    def forbidden():
        raise AssertionError("health must not create a Gemini client")

    image = ImageService(StudioConfig(gemini_api_key="k"), tmp_path, client_factory=forbidden)
    with TestClient(create_mcp_app(lambda: Engine(), image)) as client:
        assert client.get("/health").json() == {"ready": True, "speech": True, "image": "configured"}


def test_health_is_503_before_speech_is_ready():
    response = TestClient(create_mcp_app(lambda: Engine())).get("/health")
    assert response.status_code == 503
    assert response.json() == {"ready": False, "speech": False, "image": "not_configured"}
