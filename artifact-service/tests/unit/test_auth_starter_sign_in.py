import re
from pathlib import Path

import pytest

SIGN_IN = Path(__file__).parents[2] / "src/battuta_artifacts/starters/auth/src/components/SignIn.tsx"
ACCOUNT_BRANCH = re.compile(
    r"no account|not registered|does ?n[o']t exist|account (exists|not found)|unknown (email|user)",
    re.IGNORECASE,
)


@pytest.fixture(scope="module")
def source() -> str:
    return SIGN_IN.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "pattern",
    [
        pytest.param(r'fetch\(\s*"/api/auth/email-otp/send-verification-otp"', id="send-route"),
        pytest.param(r'body:\s*JSON\.stringify\(\{\s*email,\s*type:\s*"sign-in"\s*\}\)', id="send-body"),
        pytest.param(r'fetch\(\s*"/api/auth/sign-in/email-otp"', id="sign-in-route"),
        pytest.param(r'body:\s*JSON\.stringify\(\{\s*email,\s*otp\s*\}\)', id="sign-in-body"),
        pytest.param(r'type="email"', id="email-field"),
        pytest.param(r'maxLength=\{6\}', id="six-digit-code-field"),
        pytest.param(r'redirect:\s*"manual"', id="manual-redirect"),
        pytest.param(r'opaqueredirect', id="pending-redirect-detected"),
    ],
)
def test_sign_in_has_the_email_code_contract(source, pattern):
    assert re.search(pattern, source)


def test_sign_in_calls_only_gateway_auth_routes(source):
    urls = re.findall(r'fetch\(\s*"([^"]+)"', source)

    assert urls
    assert all(url.startswith("/api/auth/") for url in urls), urls


def test_sign_in_has_no_account_existence_text_or_status_branch(source):
    assert not ACCOUNT_BRANCH.search(source)
    assert ".status" not in source
