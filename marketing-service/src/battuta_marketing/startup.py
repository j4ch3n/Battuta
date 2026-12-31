"""The service's startup: the Google client logger level and the credential provider. Idempotent.

tools.call_tool runs it before each call, so nothing is set at import time and every tool call has it in place.
"""

import logging

from adloop import auth

from battuta_marketing.credentials import ServiceCredentialsProvider

GOOGLE_CLIENT_LOGGER = "google.ads.googleads.client"


def start() -> None:
    logging.getLogger(GOOGLE_CLIENT_LOGGER).setLevel(logging.WARNING)
    if not isinstance(auth.get_credentials_provider(), ServiceCredentialsProvider):
        auth.set_credentials_provider(ServiceCredentialsProvider())
