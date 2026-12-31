"""Google Ads account IDs, and the AdLoop config for one account."""

import re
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


def config_for(customer_id: str, login: str = "", safety: SafetyConfig | None = None) -> AdLoopConfig:
    return AdLoopConfig(
        ads=AdsConfig(customer_id=customer_id, login_customer_id=login),
        safety=safety or SafetyConfig(),
    )
