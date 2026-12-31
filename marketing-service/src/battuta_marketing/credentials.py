"""Google Ads credentials for this service. A login never starts on the server.

AdLoop's local provider runs its browser login whenever it has a credentials file but no token file, and whenever the
stored token lacks a requested scope. This service refuses before that point: a Google Ads call needs a token file, or
no credentials file with Application Default Credentials set for the process. Only existence is checked here. No
credential file is opened or read by this check.
"""

import os
from pathlib import Path

from adloop.auth import LocalFileCredentialsProvider, _get_credentials_path
from adloop.config import AdLoopConfig

ADC_ENV = "GOOGLE_APPLICATION_CREDENTIALS"


class MissingCredentialError(RuntimeError):
    """No Google Ads credential this service can use without a browser login. The message names what is missing."""


def check_login_source(config: AdLoopConfig) -> None:
    """Raises MissingCredentialError unless a token file exists, or Application Default Credentials are configured
    and no credentials file would route AdLoop to its OAuth flow."""
    token = Path(config.google.token_path).expanduser()
    if token.is_file():
        return
    if _get_credentials_path(config) is not None:
        raise MissingCredentialError(
            f"No Google Ads token file at {token}. A credentials file is present, so AdLoop would open a browser "
            "login to create the token, and this service never starts a browser login. Create the token on a machine "
            f"with a browser, then copy it to {token}."
        )
    adc = os.environ.get(ADC_ENV, "")
    if adc and Path(adc).expanduser().is_file():
        return
    raise MissingCredentialError(
        f"No Google Ads token file at {token}, no credentials file, and no Application Default Credentials "
        f"({ADC_ENV} is not set to an existing file). Set up one of them on this machine; this service never starts "
        "a browser login."
    )


class ServiceCredentialsProvider(LocalFileCredentialsProvider):
    """AdLoop's local provider, after the check above. The Ads login is never reached without a token or ADC."""

    def ads_credentials(self, config: AdLoopConfig):
        check_login_source(config)
        return super().ads_credentials(config)
