"""The audit log is created before AdLoop writes to it: its folder owner-only (0700) and the file 0600. Tests use a
temporary folder; the real host file is not checked or changed. Fake client only.
"""

import os
import stat

import pytest
from adloop.safety.audit import FileAuditSink
from fakes import campaign

from battuta_marketing import campaigns, settings, tools

pytestmark = pytest.mark.usefixtures("no_sockets")


def mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


@pytest.fixture
def private_log(tmp_path, monkeypatch):
    """An audit log path in a folder that does not exist yet, in the temporary folder."""
    log = tmp_path / "private" / "audit.log"
    monkeypatch.setattr(settings, "DEFAULT_AUDIT_LOG_FILE", str(log))
    return log


def test_live_safety_creates_the_audit_folder_owner_only_and_the_file_owner_read_write(private_log):
    campaigns.live_safety()

    assert mode(private_log.parent) == 0o700
    assert mode(private_log) == 0o600


def test_adloop_writes_to_the_audit_log_only_after_it_is_owner_only(fake_google, private_log, monkeypatch):
    """Records the file's mode at each write AdLoop makes, and checks it is 0600 and its folder 0700 at that moment."""
    fake_google.campaigns = [campaign(1, "Water purifier - UK", "ENABLED", total_micros=500_000_000)]
    seen: list[tuple[int, int]] = []
    real_record = FileAuditSink.record

    def record_checking_modes(self, entry, *, log_file):
        seen.append((mode(log_file), mode(os.path.dirname(log_file))))
        return real_record(self, entry, log_file=log_file)

    monkeypatch.setattr(FileAuditSink, "record", record_checking_modes)

    result = tools.call_tool("ads_pause_campaign", {"customer_id": "123-456-7890", "campaign_id": 1})

    assert result["status"] == "CHANGED"
    assert seen and all(file_mode == 0o600 and folder_mode == 0o700 for file_mode, folder_mode in seen)
    assert len(private_log.read_text().splitlines()) == len(seen)
