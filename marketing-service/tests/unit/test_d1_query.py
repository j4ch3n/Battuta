"""The D1 query client: one POST to the account's database query endpoint with the read-only token, the SQL and its
parameters. The one HTTP call is replaced by a canned reply, so no socket opens and no Cloudflare account is reached."""

import json
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from battuta_marketing import d1
from battuta_marketing.d1 import D1Error

pytestmark = pytest.mark.usefixtures("no_sockets")

ACCOUNT = "acct-test-0001"
DATABASE = "db-sample"
TOKEN = "read-only-token-test"
SQL = "SELECT COUNT(*) AS total FROM sign_ups WHERE created_at >= ?"


@pytest.fixture
def send(monkeypatch):
    """Replaces the one HTTP call. The test sets the body it returns, or an error it raises."""
    sent = SimpleNamespace(requests=[], body=b"", error=None)

    def fake_send(request):
        sent.requests.append(request)
        if sent.error is not None:
            raise sent.error
        return sent.body

    monkeypatch.setattr(d1, "_send", fake_send)
    return sent


def reply(rows) -> bytes:
    return json.dumps(
        {"success": True, "errors": [], "messages": [], "result": [{"success": True, "results": rows, "meta": {}}]}
    ).encode()


def test_the_query_posts_the_sql_and_parameters_with_the_read_token(send):
    send.body = reply([{"total": 2}])

    rows = d1.query(ACCOUNT, TOKEN, DATABASE, SQL, ["2026-12-01"])

    [request] = send.requests
    assert request.get_method() == "POST"
    assert request.full_url == f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}/d1/database/{DATABASE}/query"
    assert request.get_header("Authorization") == f"Bearer {TOKEN}"
    assert json.loads(request.data) == {"sql": SQL, "params": ["2026-12-01"]}
    assert rows == [{"total": 2}]


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(("error", urllib.error.HTTPError("https://api.cloudflare.com", 403, "Forbidden", {}, None)), id="http-403"),
        pytest.param(("error", TimeoutError("timed out")), id="timeout"),
        pytest.param(("body", b"<html>denied</html>"), id="not-json"),
        pytest.param(
            ("body", json.dumps({"success": False, "errors": [{"code": 7500, "message": "no such table"}], "result": []}).encode()),
            id="refused",
        ),
        pytest.param(("body", json.dumps({"success": True, "result": []}).encode()), id="no-result"),
        pytest.param(
            ("body", json.dumps({"success": True, "result": [{"success": False, "results": []}]}).encode()),
            id="statement-failed",
        ),
    ],
)
def test_a_failed_query_raises_without_the_token(send, failure):
    kind, value = failure
    if kind == "error":
        send.error = value
    else:
        send.body = value

    with pytest.raises(D1Error) as raised:
        d1.query(ACCOUNT, TOKEN, DATABASE, SQL, [])

    assert TOKEN not in str(raised.value)


def test_a_redirect_is_not_followed_so_the_token_is_never_sent_elsewhere():
    request = urllib.request.Request(f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}/d1/database/{DATABASE}/query")

    moved = d1._NoRedirects().redirect_request(request, None, 302, "Found", {}, "https://elsewhere.example.test/")

    assert moved is None
