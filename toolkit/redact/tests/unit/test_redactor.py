import pytest

from battuta_redact import DEFAULT_TOKEN, Redactor

KNOWN = "zz-known-service-token-9X"


@pytest.mark.parametrize(
    "text",
    [
        "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789",
        "key AIzaFAKE0000000000000000000000000000 end",
        "tok sk-proj-FAKEFAKEFAKEFAKE1234567890",
        'api_key = "fakefakefake1234"',
    ],
)
def test_builtin_and_battuta_rules_mask_secret_shapes(text):
    redacted = Redactor().redact(text)
    assert redacted != text
    assert "FAKE" not in redacted and "fakefake" not in redacted and "abcdefghij" not in redacted


def test_known_secret_values_are_masked_and_empty_values_ignored():
    redactor = Redactor([KNOWN, None, ""])
    assert redactor.redact(f"failed with {KNOWN}") == f"failed with {DEFAULT_TOKEN}"


def test_ordinary_text_is_unchanged():
    text = "Spark triage decision failed (HTTP 500, code internal) for project fis-46"
    assert Redactor().redact(text) == text


def test_replacement_token_is_per_redactor():
    assert Redactor([KNOWN], token="[REDACTED]").redact(KNOWN) == "[REDACTED]"
