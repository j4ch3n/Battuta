"""Read-after-apply helpers: a read that fails comes back as a result with its error, never as a bare exception."""

from collections.abc import Callable
from typing import Any

from battuta_marketing.results import Status

UNCONFIRMED_STATUSES = (Status.UNKNOWN_OUTCOME, Status.PARTIAL_APPLY)
"""Apply outcomes in which Google may already hold part or all of the change."""


def read_or_error(read: Callable[[], Any]) -> tuple[Any, str | None]:
    """Runs a read of Google. Returns (what it read, None), or (None, the error text) when the read fails."""
    try:
        return read(), None
    except Exception as exc:  # any failure of a read is reported to the caller, not raised
        return None, f"{type(exc).__name__}: {exc}"


def unclear_if_unread(status: Status, read_error: str | None) -> Status:
    """UNCLEAR when an unconfirmed outcome could not be read back; any other status is kept as it is."""
    if read_error is not None and status in UNCONFIRMED_STATUSES:
        return Status.UNCLEAR
    return status
