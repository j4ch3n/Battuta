"""A preview and a create made in separate CLI processes, against a fake Google client whose campaigns are kept in a state file.

Each battuta-marketing call is its own process, so nothing held in memory carries from a preview to the create. The create
finds a campaign of the same name in Google, not in the process that previewed it. Each run gets a temporary home folder,
so it never reads the user's settings file or writes its plan store or audit log there.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

RUNNER = Path(__file__).resolve().parents[1] / "cli_with_fake_google.py"
ADS_ID = "123-456-7890"
ARGUMENTS = {
    "customer_id": ADS_ID,
    "campaign_name": "water-purifier - UK",
    "total_budget": 300,
    "start_date": "2027-01-10",
    "end_date": "2027-02-09",
    "max_cpc": 1.5,
}


class Account:
    """The fake Google account, kept in a state file that each CLI process reads and writes."""

    def __init__(self, directory: Path):
        self.directory = directory
        self.state_file = directory / "google-state.json"

    def run(self, tool: str, arguments: dict) -> tuple[int, dict]:
        """Runs one CLI process for the tool. Returns its exit code and its JSON output."""
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(self.directory / "home"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "FAKE_GOOGLE_STATE": str(self.state_file),
            "FAKE_AUDIT_LOG": str(self.directory / "audit.log"),
        }
        completed = subprocess.run(
            [sys.executable, str(RUNNER), "call", tool],
            input=json.dumps(arguments),
            capture_output=True,
            text=True,
            env=env,
            check=False,
            timeout=120,
        )
        return completed.returncode, json.loads(completed.stdout)

    def _state(self) -> dict:
        return json.loads(self.state_file.read_text()) if self.state_file.exists() else {"campaigns": [], "runs": []}

    def campaigns(self) -> list[dict]:
        return self._state()["campaigns"]

    def runs(self) -> list[list[str]]:
        """The Google calls each CLI process made, in order of the processes."""
        return self._state()["runs"]


@pytest.fixture
def account(tmp_path) -> Account:
    return Account(tmp_path)


def test_a_preview_in_one_process_creates_nothing_and_a_create_in_another_makes_the_paused_campaign(account):
    code, preview = account.run("ads_create_search_campaign", {**ARGUMENTS, "owner_confirmed": False})

    assert code == 0
    assert preview["status"] == "READY_TO_APPLY"
    assert account.campaigns() == []
    assert account.runs() == [["search", "validate"]]

    code, created = account.run("ads_create_search_campaign", {**ARGUMENTS, "owner_confirmed": True})

    assert code == 0
    assert created["status"] == "CREATED"
    assert created["read_back"]["status"] == "PAUSED"
    assert created["matches_request"] is True
    [campaign] = account.campaigns()
    assert campaign["status"] == "PAUSED"
    assert account.runs()[1][:4] == ["search", "validate", "search", "apply"]


def test_a_later_process_finds_the_campaign_in_google_and_creates_nothing(account):
    account.run("ads_create_search_campaign", {**ARGUMENTS, "owner_confirmed": True})

    code, again = account.run("ads_create_search_campaign", {**ARGUMENTS, "owner_confirmed": True})

    assert code == 0
    assert again["status"] == "ALREADY_IN_PLACE"
    assert len(account.campaigns()) == 1
    assert account.runs()[-1] == ["search"]


@pytest.mark.parametrize(
    "owner_confirmed",
    [pytest.param(None, id="owner-confirmation-missing"), pytest.param("true", id="confirmation-not-a-boolean")],
)
def test_a_create_without_a_true_yes_is_refused_by_its_own_process_and_creates_nothing(owner_confirmed, account):
    arguments = dict(ARGUMENTS)
    if owner_confirmed is not None:
        arguments["owner_confirmed"] = owner_confirmed

    code, refusal = account.run("ads_create_search_campaign", arguments)

    assert code == 1
    assert refusal["error"]["type"] == "ValidationError"
    assert account.campaigns() == []
    assert account.runs() == [[]]
