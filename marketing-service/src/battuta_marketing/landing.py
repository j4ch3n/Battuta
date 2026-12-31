"""The landing page's own sign-up count, read over HTTPS.

The address comes from BATTUTA_MARKETING_SIGN_UP_COUNT_URL, read on each call, and no token is sent. The page is assumed
to answer a GET with {"count": N}; that shape is not verified against the real page. A redirect is followed only to the
same host over HTTPS. Nothing here reads Google, and a count that cannot be read is never replaced by Google's
conversions.
"""

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

from battuta_marketing import settings
from battuta_marketing.results import LandingSignUps, Status

ALL_TIME = "all time (no start date given)"


class RedirectRefused(OSError):
    """The page redirected to another host, or to an address that is not HTTPS."""


class _UnexpectedResponse(ValueError):
    """The page answered, but not with a whole-number count of 0 or more."""


class _SameHostRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        origin = urllib.parse.urlsplit(req.full_url)
        target = urllib.parse.urlsplit(newurl)
        if target.scheme != "https" or target.netloc != origin.netloc:
            raise RedirectRefused("the page redirected to another host or to an address that is not HTTPS")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read_sign_ups(start_date: date | None) -> LandingSignUps:
    """The landing page's sign-up count, for all time or from start_date. A failed read is returned, not raised."""
    window = ALL_TIME if start_date is None else f"from {start_date.isoformat()}"
    limits = settings.load()
    address = limits.landing_page_address
    if not address:
        return LandingSignUps(
            status=Status.NOT_CONFIGURED,
            sign_ups=None,
            window=window,
            message=(
                f"{settings.LANDING_PAGE_VARIABLE} is not set, so the landing page's sign-up count was not read. Google's "
                "conversions are not used in its place."
            ),
        )
    if urllib.parse.urlsplit(address).scheme != "https":
        return _unreadable(window, "the address is not HTTPS")
    if start_date is not None:
        separator = "&" if urllib.parse.urlsplit(address).query else "?"
        address += separator + urllib.parse.urlencode({"start_date": start_date.isoformat()})
    try:
        opener = urllib.request.build_opener(_SameHostRedirects)
        with opener.open(
            urllib.request.Request(address), timeout=limits.landing_page_timeout_seconds
        ) as response:
            count = _count(response.read())
    except urllib.error.HTTPError as error:
        return _unreadable(window, f"HTTP {error.code}")
    except (_UnexpectedResponse, RedirectRefused) as error:
        return _unreadable(window, str(error))
    except (OSError, ValueError) as error:
        return _unreadable(window, type(error).__name__)
    except http.client.HTTPException as error:
        return _unreadable(window, type(error).__name__)
    return LandingSignUps(
        status=Status.READ,
        sign_ups=count,
        window=window,
        message="The landing page's own count of sign-ups. It is not Google's conversions.",
    )


def _count(body: bytes) -> int:
    try:
        data = json.loads(body)
    except ValueError as error:
        raise _UnexpectedResponse("the response is not JSON") from error
    count = data.get("count") if isinstance(data, dict) else None
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise _UnexpectedResponse("the response has no count of 0 or more")
    return count


def _unreadable(window: str, read_error: str) -> LandingSignUps:
    return LandingSignUps(
        status=Status.UNREADABLE,
        sign_ups=None,
        window=window,
        read_error=read_error,
        message=(
            "The landing page's sign-up count could not be read, so it is not known. Google's conversions are not used "
            "in its place."
        ),
    )
