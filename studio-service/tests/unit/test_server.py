import asyncio
import json
import socket

import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import uvicorn

from battuta_studio.server import create_mcp_app, dispatch, main
from battuta_studio.config import StudioError
from battuta_studio.image import service as image_service
from battuta_studio.speech.service import SpeechService


class Engine:
    def transcribe(self, audio):
        return "hello"

    def synthesize(self, text):
        return b"ogg"


def test_main_reads_studio_models_without_starting_server(tmp_path, monkeypatch):
    from battuta_studio.speech import engines

    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    model_roots = []
    monkeypatch.setattr(engines, "SpeechEngine", lambda root, speaker: model_roots.append(root))
    monkeypatch.setattr("battuta_studio.server.create_mcp_app", lambda factory, image: factory())
    monkeypatch.setattr("battuta_studio.server.uvicorn.run", lambda *args, **kwargs: None)
    main.main(args=[], standalone_mode=False)
    assert model_roots == [tmp_path / ".battuta/studio-service/models"]


def test_dispatch_returns_transcript_and_ogg():
    service = SpeechService(Engine())
    stt = asyncio.run(dispatch(service, "transcribe_audio", {"audio": "YQ=="}))
    tts = asyncio.run(dispatch(service, "synthesize_speech", {"text": "hello"}))
    assert stt["transcript"] == "hello"
    assert tts == {"audio": "b2dn", "mime_type": "audio/ogg"}


def test_dispatch_rejects_unexpected_arguments():
    service = SpeechService(Engine())
    with pytest.raises(ValueError):
        asyncio.run(dispatch(service, "transcribe_audio", {"audio": "YQ==", "path": "/secret"}))


class StubImage:
    configured = True

    def __init__(self, outcome):
        self.outcome, self.calls = outcome, []

    async def generate_async(self, arguments):
        self.calls.append(arguments)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def test_image_tool_listed_and_returns_structured_results_and_errors():
    async def run():
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        result = {"images": [{"path": "/x/a.png", "mime_type": "image/png", "bytes": 3, "sha256": "ab"}], "model": "m"}
        image = StubImage(result)
        server = uvicorn.Server(uvicorn.Config(create_mcp_app(lambda: Engine(), image), log_level="error"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    await asyncio.sleep(0.01)
            async with streamable_http_client(f"http://127.0.0.1:{port}/mcp") as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                    assert set(tools) == {"transcribe_audio", "synthesize_speech", "generate_image"}
                    assert tools["generate_image"].inputSchema == image_service.ImageRequest.model_json_schema()
                    ok = await session.call_tool("generate_image", {"prompt": "a cat"})
                    assert not ok.isError and ok.structuredContent == result and image.calls == [{"prompt": "a cat"}]
                    image.outcome = StudioError("quota_exceeded", "stop for today")
                    failed = await session.call_tool("generate_image", {"prompt": "a cat"})
                    assert failed.isError and json.loads(failed.content[0].text) == {"code": "quota_exceeded", "message": "stop for today"}
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 10)
            sock.close()

    asyncio.run(run())


def test_two_mcp_clients_share_engine():
    async def run():
        created = []

        def factory():
            engine = Engine()
            created.append(engine)
            return engine

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(create_mcp_app(factory), log_level="error"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    if task.done():
                        await task
                        raise AssertionError("server stopped before startup")
                    await asyncio.sleep(0.01)
            url = f"http://127.0.0.1:{port}/mcp"
            async with streamable_http_client(url) as (a_read, a_write, _), streamable_http_client(url) as (b_read, b_write, _):
                async with ClientSession(a_read, a_write) as a, ClientSession(b_read, b_write) as b:
                    await asyncio.gather(a.initialize(), b.initialize())
                    tools = await a.list_tools()
                    assert {tool.name for tool in tools.tools} == {"transcribe_audio", "synthesize_speech", "generate_image"}
                    result = await b.call_tool("transcribe_audio", {"audio": "YQ=="})
                    assert result.structuredContent == {"transcript": "hello"}
                    assert len(created) == 1
                    unconfigured = await b.call_tool("generate_image", {"prompt": "a cat"})
                    assert unconfigured.isError and json.loads(unconfigured.content[0].text)["code"] == "not_configured"
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 10)
            sock.close()

    asyncio.run(run())
