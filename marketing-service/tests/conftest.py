import importlib
import socket
from pathlib import Path

import pytest
from fakes import FakeD1, FakeGoogleAds, ProjectCommands, SocketBlocked

from battuta_marketing import (
    ads,
    budget,
    campaigns,
    env_file,
    keywords,
    landing,
    outcomes,
    plans,
    reads,
    results,
    rows,
    status,
    tools,
)


@pytest.fixture
def fake_google(monkeypatch, tmp_path) -> FakeGoogleAds:
    """Replaces AdLoop's Google Ads client factory, so AdLoop's own query code runs against the fake.

    The audit log goes to a temporary file, so a test never writes to the user's home directory.
    """
    fake = FakeGoogleAds()
    monkeypatch.setattr("adloop.ads.client.get_ads_client", fake.client_factory)
    monkeypatch.setattr("battuta_marketing.settings.DEFAULT_AUDIT_LOG_FILE", str(tmp_path / "audit.log"))
    return fake


@pytest.fixture(autouse=True)
def isolated_settings_file(monkeypatch, tmp_path):
    """No test reads the real settings file (~/.battuta/.env.marketer), project files or artifact registry, or the settings
    variables of the environment it runs in: the home folder is a temporary one. A variable the settings file sets during a
    test is removed when it ends."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for name in env_file.SETTINGS_VARIABLES:
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)


@pytest.fixture
def cli_bin(monkeypatch, tmp_path) -> Path:
    """A folder that is the only PATH entry, so a battuta command runs only if a test installs a fake for it."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))
    return bin_dir


@pytest.fixture
def commands(cli_bin) -> ProjectCommands:
    """The fake battuta-project and battuta-artifact commands on PATH."""
    return ProjectCommands(cli_bin)


@pytest.fixture
def d1_database(monkeypatch) -> FakeD1:
    """Replaces the D1 query endpoint's client with a fake that runs each query on a temporary SQLite database."""
    fake = FakeD1()
    monkeypatch.setattr("battuta_marketing.d1.query", fake.query)
    return fake


@pytest.fixture
def fresh_process(monkeypatch):
    """Returns restart(), which makes the next call run as a fresh process: the campaign, change and tool modules are
    reloaded, so any in-process state is gone. Google, the fake client, keeps what it holds.

    Reload order matters: each module is reloaded after the modules it imports from, so the model classes that results
    and rows define are the same ones every later module holds, and tools holds the handler references last.
    """

    def restart() -> None:
        for module in (rows, results, outcomes, landing, campaigns, plans, status, budget, ads, keywords, reads, tools):
            importlib.reload(module)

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
