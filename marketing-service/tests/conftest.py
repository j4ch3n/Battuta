import importlib
import socket

import pytest
from fakes import FakeGoogleAds, FakeLandingPage, SocketBlocked

from battuta_marketing import campaigns, changes, tools


@pytest.fixture
def fake_google(monkeypatch, tmp_path) -> FakeGoogleAds:
    """Replaces AdLoop's Google Ads client factory, so AdLoop's own query code runs against the fake.

    The audit log goes to a temporary file, so a test never writes to the user's home directory.
    """
    fake = FakeGoogleAds()
    monkeypatch.setattr("adloop.ads.client.get_ads_client", fake.client_factory)
    monkeypatch.setattr("battuta_marketing.campaigns.AUDIT_LOG_FILE", str(tmp_path / "audit.log"))
    return fake


LANDING_ADDRESS = "https://landing.example.test/sign-ups"
LANDING_ADDRESS_VARIABLE = "BATTUTA_MARKETING_SIGN_UP_COUNT_URL"


@pytest.fixture(autouse=True)
def no_landing_address(monkeypatch):
    """No test reads the landing page address from the environment it runs in."""
    monkeypatch.delenv(LANDING_ADDRESS_VARIABLE, raising=False)


@pytest.fixture
def landing_address(monkeypatch) -> str:
    monkeypatch.setenv(LANDING_ADDRESS_VARIABLE, LANDING_ADDRESS)
    return LANDING_ADDRESS


@pytest.fixture
def landing_page(monkeypatch) -> FakeLandingPage:
    """Replaces urllib's opener factory, so the landing page is never reached over a real socket."""
    page = FakeLandingPage()
    monkeypatch.setattr("urllib.request.build_opener", page.build_opener)
    return page


@pytest.fixture
def fresh_process(monkeypatch):
    """Returns restart(), which makes the next call run as a fresh process: the campaign, change and tool modules are
    reloaded, so any in-process state is gone. Google, the fake client, keeps what it holds.

    The reload resets the audit log path to AdLoop's default, so the path the test set is put back straight after it.
    Reload order matters: changes and tools import from campaigns, and tools holds handler references from changes.
    """

    def restart() -> None:
        audit_log = campaigns.AUDIT_LOG_FILE
        importlib.reload(campaigns)
        importlib.reload(changes)
        importlib.reload(tools)
        monkeypatch.setattr(campaigns, "AUDIT_LOG_FILE", audit_log)

    return restart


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
