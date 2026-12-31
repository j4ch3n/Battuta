"""Shared value types: Google Ads account and entity IDs, criterion IDs, money, days and match types.

Each parse_* function returns the normalised value, or raises ValueError naming the field. These are the only places
the rules live; request handling uses them.
"""

import math
import re
from datetime import date
from typing import Literal

MatchType = Literal["EXACT", "PHRASE", "BROAD"]
MATCH_TYPES = ("EXACT", "PHRASE", "BROAD")

# Google Ads customer IDs are ten digits, written with or without dashes.
ACCOUNT_ID_PATTERN = r"\d{3}-?\d{3}-?\d{4}"
_ACCOUNT_ID = re.compile(ACCOUNT_ID_PATTERN)
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_NUMERIC_ID = re.compile(r"\d+")

AccountId = str  # ten digits, dashes removed
EntityId = str  # a positive Google Ads campaign or ad group ID, as digits
CriterionId = str  # a Google geo target or language ID, as digits
Money = float  # a positive amount in the account currency
Day = date  # a calendar day, given as YYYY-MM-DD text


def parse_account_id(value: object, field: str) -> AccountId:
    if not isinstance(value, str) or not _ACCOUNT_ID.fullmatch(value):
        raise ValueError(f"{field} must be a ten-digit Google Ads account ID")
    return value.replace("-", "")


def parse_entity_id(value: object, field: str) -> EntityId:
    """A Google Ads campaign or ad group ID: a positive whole number, given as a number or as digits."""
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a positive Google Ads ID")
    if isinstance(value, int) and value > 0:
        return str(value)
    if isinstance(value, str) and value.isdigit() and int(value) > 0:
        return value
    raise ValueError(f"{field} must be a positive Google Ads ID")


def parse_criterion_id(value: object, field: str) -> CriterionId:
    """A Google criterion ID, given as digits in a string or as a whole number."""
    if isinstance(value, bool) or not isinstance(value, (int, str)) or not _NUMERIC_ID.fullmatch(str(value)):
        raise ValueError(f"{field} must be a numeric ID")
    return str(value)


def parse_money(value: object, field: str) -> Money:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{field} must be a positive amount in the account currency")
    return float(value)


def parse_day(value: object, field: str) -> Day:
    if not isinstance(value, str) or not _DAY.fullmatch(value):
        raise ValueError(f"{field} must be a date, YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field} must be a date, YYYY-MM-DD") from exc
