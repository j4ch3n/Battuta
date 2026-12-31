"""The Cloudflare D1 query endpoint, called with the read-only token only: one POST per query, with the SQL and its
parameters. A failed query raises D1Error with the kind of failure, never the token. Redirects are not followed, so the
token is never sent to another address.
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

API_BASE = "https://api.cloudflare.com/client/v4"
TIMEOUT_SECONDS = 10


class D1Error(RuntimeError):
    """The query could not run, or D1 refused it. The message names the failure and never a credential."""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def query(account_id: str, token: str, database_id: str, sql: str, params: list[Any]) -> list[dict[str, Any]]:
    """The rows of one query on the account's database. Raises D1Error when the query cannot run or D1 refuses it."""
    url = (
        f"{API_BASE}/accounts/{urllib.parse.quote(account_id, safe='')}"
        f"/d1/database/{urllib.parse.quote(database_id, safe='')}/query"
    )
    body = json.dumps({"sql": sql, "params": params}).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        reply = _send(request)
    except urllib.error.HTTPError as error:
        raise D1Error(f"HTTP {error.code}") from None
    except (OSError, ValueError) as error:
        raise D1Error(type(error).__name__) from None
    return _rows(reply)


def _send(request: urllib.request.Request) -> bytes:
    opener = urllib.request.build_opener(_NoRedirects)
    with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
        return response.read()


def _rows(reply: bytes) -> list[dict[str, Any]]:
    try:
        payload = json.loads(reply)
    except ValueError as error:
        raise D1Error("the reply is not JSON") from error
    if not isinstance(payload, dict) or payload.get("success") is not True:
        raise D1Error(_refusal(payload))
    results = payload.get("result")
    if not isinstance(results, list) or len(results) != 1 or not isinstance(results[0], dict):
        raise D1Error("the reply has no single result")
    statement = results[0]
    if statement.get("success") is not True or not isinstance(statement.get("results"), list):
        raise D1Error("the query did not succeed")
    return statement["results"]


def _refusal(payload: Any) -> str:
    errors = payload.get("errors") if isinstance(payload, dict) else None
    first = errors[0] if isinstance(errors, list) and errors and isinstance(errors[0], dict) else {}
    message = first.get("message")
    return f"D1 refused the query: {message}" if isinstance(message, str) and message else "D1 refused the query"
