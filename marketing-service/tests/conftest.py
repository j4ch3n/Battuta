import pytest
from fakes import FakeGoogleAds


@pytest.fixture
def fake_google(monkeypatch, tmp_path) -> FakeGoogleAds:
    """Replaces AdLoop's Google Ads client factory, so AdLoop's own query code runs against the fake.

    The audit log goes to a temporary file, so a test never writes to the user's home directory.
    """
    fake = FakeGoogleAds()
    monkeypatch.setattr("adloop.ads.client.get_ads_client", fake.client_factory)
    monkeypatch.setattr("battuta_marketing.campaigns.AUDIT_LOG_FILE", str(tmp_path / "audit.log"))
    return fake
