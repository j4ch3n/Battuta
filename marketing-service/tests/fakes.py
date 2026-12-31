"""Fake Google Ads client for tests: stands in for the google-ads client at AdLoop's client boundary.

No account, network call or credential is involved. Rows are shaped like GoogleAdsRow attribute paths.
"""

from types import SimpleNamespace


class _GoogleAdsService:
    def __init__(self, owner: "FakeGoogleAds"):
        self._owner = owner

    def search(self, customer_id: str, query: str):
        self._owner.searches.append((customer_id, query))
        if self._owner.error is not None:
            raise self._owner.error
        return iter(self._owner.rows)


class FakeGoogleAds:
    def __init__(self):
        self.rows: list[SimpleNamespace] = []
        self.error: Exception | None = None
        self.searches: list[tuple[str, str]] = []
        self.configs: list = []

    def client_factory(self, config):
        self.configs.append(config)
        return self

    def get_service(self, name: str):
        assert name == "GoogleAdsService"
        return _GoogleAdsService(self)


def campaign_row(campaign_id: int, name: str, status: str) -> SimpleNamespace:
    return SimpleNamespace(campaign=SimpleNamespace(id=campaign_id, name=name, status=status))
