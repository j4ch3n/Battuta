from __future__ import annotations

import pytest

from battuta_colab import machines
from battuta_colab.jobs import JobError

SESSIONS = "[c22b9f] m-s-a | Hardware: CPU | Shape: Standard | Variant: DEFAULT\n"
STATUS = (
    "[c22b9f] m-s-a | Hardware: CPU | Shape: Standard | Variant: DEFAULT | Status: BUSY (run)\n"
    "  Last Execution: stdin at 2026-12-06 19:26:39\n"
)


def test_parse_sessions_reads_name_hardware_and_state() -> None:
    rows = machines.parse_sessions(SESSIONS, STATUS)
    assert rows == [{"name": "c22b9f", "hardware": "CPU", "state": "BUSY"}]


def test_parse_sessions_marks_a_session_without_status_unknown() -> None:
    rows = machines.parse_sessions(SESSIONS, "")
    assert rows[0]["state"] == "UNKNOWN"


def test_busy_session_needs_confirmation_before_stop(fake_colab) -> None:
    fake_colab.set_sessions([("ml-a1", "T4", "BUSY (run)")])
    result = machines.stop_session("ml-a1", root=fake_colab.root)
    assert result["requires_confirmation"] is True
    assert result["stopped"] is False
    assert not any(call[:1] == ["stop"] for call in fake_colab.calls())


def test_confirmed_busy_session_is_stopped(fake_colab) -> None:
    fake_colab.set_sessions([("ml-a1", "T4", "BUSY (run)")])
    result = machines.stop_session("ml-a1", confirmed=True, root=fake_colab.root)
    assert result["stopped"] is True
    assert ["stop", "-s", "ml-a1"] in fake_colab.calls()


def test_idle_session_stops_without_confirmation(fake_colab) -> None:
    fake_colab.set_sessions([("ml-b2", "CPU", "IDLE")])
    result = machines.stop_session("ml-b2", root=fake_colab.root)
    assert result == {"stopped": True, "session": "ml-b2"}


def test_unknown_session_is_reported_not_stopped(fake_colab) -> None:
    fake_colab.set_sessions([])
    result = machines.stop_session("ghost", root=fake_colab.root)
    assert result == {"stopped": False, "reason": "no such session"}
    assert not any(call[:1] == ["stop"] for call in fake_colab.calls())


def test_unknown_state_session_needs_confirmation_before_stop(fake_colab) -> None:
    fake_colab.set_sessions([("ml-u1", "CPU", "UNKNOWN")])
    result = machines.stop_session("ml-u1", root=fake_colab.root)
    assert result["requires_confirmation"] is True
    assert not any(call[:1] == ["stop"] for call in fake_colab.calls())


def test_force_stops_a_busy_session_without_confirmation(fake_colab) -> None:
    fake_colab.set_sessions([("ml-a1", "T4", "BUSY (run)")])
    result = machines.stop_session("ml-a1", force=True, root=fake_colab.root)
    assert result["stopped"] is True
    assert ["stop", "-s", "ml-a1"] in fake_colab.calls()


@pytest.mark.parametrize("name", ["bad name", "a;b", ""])
def test_invalid_session_name_is_refused(fake_colab, name) -> None:
    with pytest.raises(JobError):
        machines.stop_session(name, root=fake_colab.root)
