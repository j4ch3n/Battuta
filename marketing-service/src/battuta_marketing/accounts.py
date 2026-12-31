"""Request field checks and the AdLoop config for one Google Ads account."""

from collections.abc import Iterable
from typing import Any

from adloop.config import AdLoopConfig, AdsConfig, SafetyConfig

from battuta_marketing.values import ACCOUNT_ID_PATTERN, parse_account_id

ACCOUNT_ID_SCHEMA: dict[str, Any] = {"type": "string", "pattern": ACCOUNT_ID_PATTERN}


def login_customer_id(arguments: dict[str, Any]) -> str:
    login = arguments.get("login_customer_id")
    return "" if login is None else parse_account_id(login, "login_customer_id")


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
