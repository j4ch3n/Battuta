"""The service's startup sets the Google client logger at WARNING or above. Without a token or Application Default
Credentials, a Google Ads call is refused before AdLoop's login runs: no consent, no browser and no local server.
Fake client only: the home folder is a temporary one, and no sockets, accounts or credentials are used.
"""

import logging
from pathlib import Path

import pytest
from adloop import auth
from adloop.ads.client import get_ads_client
from adloop.auth import LocalFileCredentialsProvider

from battuta_marketing import startup, tools
from battuta_marketing.accounts import config_for
from battuta_marketing.credentials import MissingCredentialError, ServiceCredentialsProvider

pytestmark = pytest.mark.usefixtures("no_sockets")

CUSTOMER_ID = "1234567890"
LOGGER = logging.getLogger(startup.GOOGLE_CLIENT_LOGGER)


def test_google_client_logger_is_at_warning_or_above_after_startup(monkeypatch):
    monkeypatch.setattr(LOGGER, "level", logging.DEBUG)

    startup.start()

    assert LOGGER.level >= logging.WARNING


def test_a_tool_call_runs_the_startup_so_the_logger_is_at_warning(fake_google, monkeypatch):
    monkeypatch.setattr(LOGGER, "level", logging.DEBUG)

    tools.call_tool("ads_campaign_status", {"customer_id": "123-456-7890"})

    assert LOGGER.level >= logging.WARNING


@pytest.fixture
def home(tmp_path, monkeypatch):
    """An empty home folder, with no Application Default Credentials set for the process."""
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    monkeypatch.setattr(auth, "_active_provider", LocalFileCredentialsProvider())
    startup.start()
    return folder


@pytest.fixture
def no_login(monkeypatch):
    """Any path that would start AdLoop's login, its browser or its local server, fails the test when it runs."""
    attempts: list[str] = []

    def refused(name: str):
        def attempt(*args, **kwargs):
            attempts.append(name)
            raise AssertionError(f"{name} must not run: a login was started")

        return attempt

    monkeypatch.setattr(auth, "_oauth_flow", refused("consent (_oauth_flow)"))
    monkeypatch.setattr(auth, "_run_oauth_with_fallback", refused("browser (_run_oauth_with_fallback)"))
    monkeypatch.setattr("google_auth_oauthlib.flow.InstalledAppFlow.run_local_server", refused("local server"))
    monkeypatch.setattr("google.auth.default", refused("google.auth.default"))
    monkeypatch.setattr("google.ads.googleads.client.GoogleAdsClient", refused("GoogleAdsClient"))
    yield attempts
    assert attempts == [], f"a login was started: {attempts}"


def token_path(home: Path) -> Path:
    return home / ".adloop" / "token.json"


def make_file(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}")
    return path


@pytest.mark.parametrize(
    "setup, names",
    [
        pytest.param(lambda home, monkeypatch: None, "token", id="nothing-configured"),
        pytest.param(
            lambda home, monkeypatch: make_file(home / ".adloop" / "credentials.json"),
            "browser login",
            id="credentials-file-without-token",
        ),
        pytest.param(
            lambda home, monkeypatch: monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(home / "missing.json")),
            "Application Default Credentials",
            id="adc-set-to-a-missing-file",
        ),
    ],
)
def test_a_missing_token_is_refused_with_a_clear_error_and_no_login_is_started(
    setup, names, home, monkeypatch, no_login
):
    setup(home, monkeypatch)
    config = config_for(CUSTOMER_ID)

    with pytest.raises(MissingCredentialError) as refused:
        get_ads_client(config)

    assert str(token_path(home)) in str(refused.value)
    assert names in str(refused.value)
    assert no_login == []


@pytest.mark.parametrize(
    "setup",
    [
        pytest.param(lambda home, monkeypatch: make_file(token_path(home)), id="token-file"),
        pytest.param(
            lambda home, monkeypatch: monkeypatch.setenv(
                "GOOGLE_APPLICATION_CREDENTIALS", str(make_file(home / "adc.json"))
            ),
            id="adc-file",
        ),
    ],
)
def test_a_source_that_exists_passes_the_check_and_is_handed_to_adloops_provider(setup, home, monkeypatch):
    setup(home, monkeypatch)
    monkeypatch.setattr(LocalFileCredentialsProvider, "ads_credentials", lambda self, config: "adloop-credentials")

    assert ServiceCredentialsProvider().ads_credentials(config_for(CUSTOMER_ID)) == "adloop-credentials"
