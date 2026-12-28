"""Mask secrets in text: known values plus built-in and Battuta-specific rules."""

from __future__ import annotations

import threading
from collections.abc import Iterable
from functools import lru_cache

from microsoft_security_utilities_secret_masker import RegexPattern, SecretMasker, load_regex_patterns_from_json_file

__all__ = ["DEFAULT_TOKEN", "Redactor"]

DEFAULT_TOKEN = "***"

# Gaps in the masker's built-in set: Bearer tokens, Google and OpenAI-style keys, and key=value pairs.
_BATTUTA_RULES = (
    r"\bBearer\s+\S+",
    r"\bAIza[0-9A-Za-z_-]{8,}",
    r"\bsk-[A-Za-z0-9_-]{6,}",
    r"(?i)\b(api[_-]?key|key|token|secret|password)\s*[=:]\s*\S+",
)
_BUILTIN_RULE_FILES = (
    "HighConfidenceSecurityModels.json",
    "MediumConfidenceSecurityModels.json",
    "LowConfidenceSecurityModels.json",
    "PreciselyClassifiedSecurityKeys.json",
    "UnclassifiedPotentialSecurityKeys.json",
)


@lru_cache(maxsize=1)
def _rules() -> tuple[RegexPattern, ...]:
    builtin = [rule for name in _BUILTIN_RULE_FILES for rule in load_regex_patterns_from_json_file(name)]
    return tuple(builtin) + tuple(RegexPattern(pattern) for pattern in _BATTUTA_RULES)


class _ExclusiveLock:
    """Stands in for the masker's RWLock, which calls the deprecated `notifyAll` and warns on every use."""

    def __init__(self) -> None:
        self._lock = threading.RLock()

    def acquire_read(self) -> None:
        self._lock.acquire()

    def acquire_write(self) -> None:
        self._lock.acquire()

    def release(self) -> None:
        self._lock.release()


class _TokenMasker(SecretMasker):
    """The masker's detections default to `***`; this sets the replacement token per redactor."""

    def __init__(self, token: str) -> None:
        super().__init__()
        self._rw_lock = _ExclusiveLock()
        self._token = token

    def detect_secrets(self, input: str):
        detections = super().detect_secrets(input)
        for detection in detections:
            detection.redaction_token = self._token
        return detections


class Redactor:
    """Masks known secret values and built-in secret patterns; add each secret before redacting text."""

    def __init__(self, secrets: Iterable[str | None] = (), *, token: str = DEFAULT_TOKEN) -> None:
        self._masker = _TokenMasker(token)
        for rule in _rules():
            self._masker.add_regex(rule)
        for secret in secrets:
            self.add_secret(secret)

    def add_secret(self, value: str | None) -> None:
        if value:
            self._masker.add_value(value)

    def redact(self, text: str) -> str:
        return self._masker.mask_secrets(text)
