import socket

import pytest
from fakes import FakeGoogleAds, SocketBlocked


@pytest.fixture
def fake_google(monkeypatch, tmp_path) -> FakeGoogleAds:
    """Replaces AdLoop's Google Ads client factory, so AdLoop's own query code runs against the fake.

    The audit log goes to a temporary file, so a test never writes to the user's home directory.
    """
    fake = FakeGoogleAds()
    monkeypatch.setattr("adloop.ads.client.get_ads_client", fake.client_factory)
    monkeypatch.setattr("battuta_marketing.campaigns.AUDIT_LOG_FILE", str(tmp_path / "audit.log"))
    return fake


@pytest.fixture
def no_sockets(monkeypatch):
    """Blocks socket creation and connection for the test. Each attempt is recorded and raised.

    The teardown fails the test if any attempt was made, so code that catches the error still fails the test.
    """
    attempts: list[str] = []

    def blocked(name: str):
        def attempt(*args, **kwargs):
            attempts.append(name)
            raise SocketBlocked(f"{name} is blocked in tests: no socket may be opened")

        return attempt

    monkeypatch.setattr(socket.socket, "__init__", blocked("socket.socket"))
    monkeypatch.setattr(socket.socket, "connect", blocked("socket.connect"))
    monkeypatch.setattr(socket.socket, "connect_ex", blocked("socket.connect_ex"))
    monkeypatch.setattr(socket, "create_connection", blocked("socket.create_connection"))
    yield attempts
    assert attempts == [], f"a test opened a socket: {attempts}"
