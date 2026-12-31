"""Runs the battuta-marketing CLI against the fake Google client, for test_create_across_processes.py.

Each run is a separate process, as a drill or an agent runs the CLI. The fake's campaigns and the record of each run's
calls to Google are kept in a state file, so a later run sees only what the earlier runs left in Google. The audit log
goes to the path in the environment, not to the user's home.
"""

import json
import os
import sys
from pathlib import Path
from unittest import mock

from fakes import FakeGoogleAds

from battuta_marketing import cli, settings


def main() -> int:
    state_file = Path(os.environ["FAKE_GOOGLE_STATE"])
    state = json.loads(state_file.read_text()) if state_file.exists() else {"campaigns": [], "runs": []}
    fake = FakeGoogleAds()
    fake.campaigns = state["campaigns"]
    settings.DEFAULT_AUDIT_LOG_FILE = os.environ["FAKE_AUDIT_LOG"]
    with mock.patch("adloop.ads.client.get_ads_client", fake.client_factory):
        code = cli.main(sys.argv[1:])
    state_file.write_text(json.dumps({"campaigns": fake.campaigns, "runs": [*state["runs"], fake.calls]}))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
