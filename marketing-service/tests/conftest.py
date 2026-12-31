import pytest
from fakes import FakeGoogleAds


@pytest.fixture
def fake_google(monkeypatch) -> FakeGoogleAds:
    """Replaces AdLoop's Google Ads client factory, so AdLoop's own query code runs against the fake."""
    fake = FakeGoogleAds()
    monkeypatch.setattr("adloop.ads.client.get_ads_client", fake.client_factory)
    return fake
