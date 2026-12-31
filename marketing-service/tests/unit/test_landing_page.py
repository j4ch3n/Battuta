"""The landing page's own sign-up count: read over HTTPS from BATTUTA_MARKETING_SIGN_UP_COUNT_URL, with no token.

The page is assumed to answer a GET with {"count": N}. That response shape is not verified against the real page. These
tests use a fake opener: no socket opens and no real site is called. They read the landing page only, so they make no
Google call and return no conversions key.
"""

import http.client
import json
import urllib.error
import urllib.request
from datetime import date

import pytest
from fakes import campaign_row

from battuta_marketing import landing

pytestmark = pytest.mark.usefixtures("no_sockets")


def _read_sign_ups(start_date):
    """The JSON the tools return for the landing count, which is what these tests check."""
    return landing.read_sign_ups(start_date).model_dump(mode="json", exclude_unset=True)


@pytest.mark.parametrize("count", [7, 0])
def test_a_count_is_read_from_the_configured_address_with_no_token(count, landing_address, landing_page, fake_google):
    landing_page.body = json.dumps({"count": count}).encode()
    fake_google.rows = [campaign_row(1, "Water purifier - UK", "ENABLED", conversions=9.0)]

    result = _read_sign_ups(None)

    assert result["status"] == "READ"
    assert result["sign_ups"] == count
    assert [request.full_url for request in landing_page.requests] == [landing_address]
    assert landing_page.requests[0].get_header("Authorization") is None
    assert fake_google.calls == []
    assert "google_recorded_conversions" not in result


@pytest.mark.parametrize("address", [None, "", "   "], ids=["unset", "empty", "blank"])
def test_an_unset_or_blank_address_is_not_read(address, landing_page, fake_google, monkeypatch):
    if address is not None:
        monkeypatch.setenv("BATTUTA_MARKETING_SIGN_UP_COUNT_URL", address)

    result = _read_sign_ups(None)

    assert result["status"] == "NOT_CONFIGURED"
    assert result["sign_ups"] is None
    assert landing_page.requests == []
    assert fake_google.calls == []
    assert "google_recorded_conversions" not in result


@pytest.mark.parametrize(
    "case",
    [
        pytest.param({"error": urllib.error.HTTPError("https://x", 500, "Server Error", {}, None)}, id="http-500"),
        pytest.param({"error": TimeoutError("timed out")}, id="timeout"),
        pytest.param({"body": b"<html>sign-ups</html>"}, id="not-json"),
        pytest.param({"body": b'{"total": 7}'}, id="no-count"),
        pytest.param({"body": b'{"count": -1}'}, id="negative"),
        pytest.param({"body": b'{"count": true}'}, id="boolean"),
        pytest.param({"body": b'{"count": "7"}'}, id="string"),
        pytest.param({"body": b'{"count": 7.5}'}, id="fraction"),
    ],
)
def test_a_count_that_cannot_be_read_is_unreadable_with_no_count_and_no_address(
    case, landing_address, landing_page, fake_google
):
    landing_page.error = case.get("error")
    if "body" in case:
        landing_page.body = case["body"]

    result = _read_sign_ups(None)

    assert result["status"] == "UNREADABLE"
    assert result["sign_ups"] is None
    assert result["read_error"]
    assert landing_address not in json.dumps(result)
    assert len(landing_page.requests) == 1
    assert fake_google.calls == []
    assert "google_recorded_conversions" not in result


def test_a_body_cut_off_mid_read_is_unreadable_with_no_count(landing_address, landing_page, monkeypatch):
    class CutOffResponse:
        def read(self):
            raise http.client.IncompleteRead(b"partial", 10)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

    monkeypatch.setattr(landing_page, "open", lambda request, timeout=None: CutOffResponse())

    result = _read_sign_ups(None)

    assert result["status"] == "UNREADABLE"
    assert result["sign_ups"] is None
    assert result["read_error"] == "IncompleteRead"


def test_an_http_address_is_refused_before_anything_is_opened(landing_page, monkeypatch):
    monkeypatch.setenv("BATTUTA_MARKETING_SIGN_UP_COUNT_URL", "http://landing.example.test/sign-ups")

    result = _read_sign_ups(None)

    assert result["status"] == "UNREADABLE"
    assert landing_page.requests == []


def test_a_start_date_is_sent_as_a_query_parameter_and_named_in_the_window(landing_address, landing_page):
    result = _read_sign_ups(date(2026, 12, 1))

    assert [request.full_url for request in landing_page.requests] == [f"{landing_address}?start_date=2026-12-01"]
    assert result["window"] == "from 2026-12-01"


def test_without_a_start_date_the_window_is_all_time(landing_address, landing_page):
    result = _read_sign_ups(None)

    assert "all time" in result["window"]


def test_a_redirect_is_followed_only_to_the_same_https_host(landing_address, landing_page):
    _read_sign_ups(None)
    assert landing_page.handlers, "the landing page is read through an opener with a redirect rule"
    handler = landing_page.handlers[0]()
    request = urllib.request.Request(landing_address)

    moved = handler.redirect_request(request, None, 302, "Found", {}, f"{landing_address}/moved")

    assert moved.full_url == f"{landing_address}/moved"
    with pytest.raises(OSError):
        handler.redirect_request(request, None, 302, "Found", {}, "https://elsewhere.example.test/sign-ups")
    with pytest.raises(OSError):
        handler.redirect_request(request, None, 302, "Found", {}, "http://landing.example.test/sign-ups")
