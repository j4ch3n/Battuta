"""Shared value types: Google Ads account and entity IDs, criterion IDs, money, amounts, days, names and match types.

Each type is pydantic's own base type with its rule after it. Pydantic's type and pattern checks run first, so a null, a
wrong type or a malformed value is refused in pydantic's words. The rule that follows names the field when it refuses.
The value a type gives on is the one the old handlers passed to AdLoop: an ID is text, a money amount is a float, an
amount keeps the number as it was given, and a day is its YYYY-MM-DD text. The JSON schema each type emits is the one
the tools have always declared.
"""

import math
import re
from datetime import date
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, ValidatorFunctionWrapHandler, WrapValidator

MatchType = Literal["EXACT", "PHRASE", "BROAD"]

# Google Ads customer IDs are ten digits, written with or without dashes.
ACCOUNT_ID_PATTERN = r"\d{3}-?\d{3}-?\d{4}"
DAY_PATTERN = r"^\d{4}-\d{2}-\d{2}$"
_ACCOUNT_ID = re.compile(ACCOUNT_ID_PATTERN)
_NUMERIC = re.compile(r"\d+")


def _account_id(value: str) -> str:
    if not _ACCOUNT_ID.fullmatch(value):
        raise ValueError("must be a ten-digit Google Ads account ID")
    return value.replace("-", "")


def _entity_id(value: int | str) -> str:
    """A Google Ads campaign or ad group ID: a positive whole number, given as a number or as digits. It is kept as text,
    and digits given as text are kept as they were given."""
    if isinstance(value, int) and value > 0:
        return str(value)
    if isinstance(value, str) and value.isdigit() and int(value) > 0:
        return value
    raise ValueError("must be a positive Google Ads ID")


def _criterion_id(value: int | str) -> str:
    """A Google criterion ID (a geo target or a language): digits, given as a whole number or as text."""
    if not _NUMERIC.fullmatch(str(value)):
        raise ValueError("must be a numeric ID")
    return str(value)


def _day(value: str) -> str:
    """A real calendar day in YYYY-MM-DD. The text is kept as it was given."""
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("must be a date, YYYY-MM-DD") from exc
    return value


def _money(value: float) -> float:
    """A positive amount in the account currency. Zero and below are refused in the words pydantic's bound gave them
    before; a value that is not finite is refused as not a positive amount."""
    if value <= 0:
        raise ValueError("must be above 0")
    if not math.isfinite(value):
        raise ValueError("must be a positive amount in the account currency")
    return value


def _amount(value: float) -> float:
    """JSON Schema's minimum 0: refuses only a value below 0, so NaN is not refused by it."""
    if value < 0:
        raise ValueError("must be 0 or more")
    return value


def _name(value: str) -> str:
    if not value.strip():
        raise ValueError("must be a non-empty name")
    return value.strip()


def _keep_as_given(value: object, handler: ValidatorFunctionWrapHandler) -> object:
    """An int is passed on as an int, not as the float that pydantic's float check would make it. Anything else goes
    through the float check, which refuses null, text and a boolean in pydantic's words."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return handler(value)


AccountId = Annotated[str, Field(pattern=ACCOUNT_ID_PATTERN), AfterValidator(_account_id)]
"""A Google Ads customer ID: ten digits, with or without dashes, passed on without them."""

EntityId = Annotated[int | str, AfterValidator(_entity_id)]
"""A campaign or ad group ID: a positive whole number, as a number or as digits. Passed on as text."""

CriterionId = Annotated[int | str, AfterValidator(_criterion_id)]
"""A geo target or language ID: digits, as a number or as text. Passed on as text."""

Day = Annotated[str, Field(pattern=DAY_PATTERN), AfterValidator(_day)]
"""A calendar day, given as YYYY-MM-DD text. It is a real day, and is passed on as that text."""

Money = Annotated[float, Field(json_schema_extra={"exclusiveMinimum": 0}), AfterValidator(_money)]
"""A positive, finite amount in the account currency, passed on as a float."""

Amount = Annotated[float, WrapValidator(_keep_as_given), Field(json_schema_extra={"minimum": 0}), AfterValidator(_amount)]
"""An amount of 0 or more, passed on as it was given: an int stays an int."""

CampaignName = Annotated[str, Field(min_length=1), AfterValidator(_name)]
"""A campaign name: not blank, passed on without surrounding spaces."""
