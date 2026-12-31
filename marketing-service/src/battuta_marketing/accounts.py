"""Google Ads account IDs, entity IDs, request field checks, and the AdLoop config for one account."""

import re
from collections.abc import Iterable
from typing import Any

from adloop.config import AdLoopConfig, AdsConfig, SafetyConfig

# Google Ads customer IDs are ten digits, written with or without dashes.
_ACCOUNT_ID = re.compile(r"\d{3}-?\d{3}-?\d{4}")
ACCOUNT_ID_SCHEMA: dict[str, Any] = {"type": "string", "pattern": _ACCOUNT_ID.pattern}


def account_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not _ACCOUNT_ID.fullmatch(value):
        raise ValueError(f"{field} must be a ten-digit Google Ads account ID")
    return value.replace("-", "")


def login_customer_id(arguments: dict[str, Any]) -> str:
    login = arguments.get("login_customer_id")
    return "" if login is None else account_id(login, "login_customer_id")


def entity_id(value: object, field: str) -> str:
    """A Google Ads campaign or ad group ID: a positive whole number, given as a number or as digits."""
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a positive Google Ads ID")
    if isinstance(value, int) and value > 0:
        return str(value)
    if isinstance(value, str) and value.isdigit() and int(value) > 0:
        return value
    raise ValueError(f"{field} must be a positive Google Ads ID")


def reject_unknown_fields(arguments: dict[str, Any], allowed: Iterable[str]) -> None:
    unknown = sorted(set(arguments) - set(allowed))
    if unknown:
        raise ValueError(f"{', '.join(unknown)}: not a field of this request, refused rather than dropped")


def require_fields(arguments: dict[str, Any], names: Iterable[str]) -> None:
    missing = [name for name in names if arguments.get(name) in (None, "", [])]
    if missing:
        raise ValueError(f"{', '.join(missing)} required")


def config_for(customer_id: str, login: str = "", safety: SafetyConfig | None = None) -> AdLoopConfig:
    return AdLoopConfig(
        ads=AdsConfig(customer_id=customer_id, login_customer_id=login),
        safety=safety or SafetyConfig(),
    )
