"""Google Ads account links recorded locally, read back without any network access."""

import json
from unittest.mock import patch

import httpx
import pytest
import yaml

from battuta_project.cli import main


def config(root, name):
    return yaml.safe_load((root / name / "project.yaml").read_text())


@pytest.fixture
def no_network():
    """Fail any attempt to build an HTTP client or Linear client; yields the guarded HTTP constructor."""
    with patch("httpx.Client", side_effect=AssertionError("network call attempted")) as client, \
            patch("battuta_project.linear.LinearClient", side_effect=AssertionError("network call attempted")):
        yield client


def test_link_records_customer_and_login_ids(invoke, root, no_network):
    invoke("init", "atlas")
    output = invoke("ads", "link", "atlas", "1234567890", "--login-customer-id", "9876543210")
    assert config(root, "atlas")["ads"] == {"customer_id": "1234567890", "login_customer_id": "9876543210"}
    assert "1234567890" in output and "9876543210" in output
    no_network.assert_not_called()


def test_link_with_only_customer_id_leaves_login_unset(invoke, root, no_network):
    invoke("init", "atlas")
    output = invoke("ads", "link", "atlas", "1234567890")
    assert config(root, "atlas")["ads"] == {"customer_id": "1234567890", "login_customer_id": None}
    assert "not set" in output
    no_network.assert_not_called()


@pytest.mark.parametrize("args", [
    ["atlas", "   "],
    ["atlas", ""],
    ["atlas", "1234567890", "--login-customer-id", "  "],
], ids=["blank-customer", "empty-customer", "blank-login"])
def test_blank_ids_are_refused_and_leave_project_unlinked(runner, invoke, root, no_network, args):
    invoke("init", "atlas")
    result = runner.invoke(main, ["ads", "link", *args])
    assert result.exit_code != 0
    assert "ads" not in config(root, "atlas")
    no_network.assert_not_called()


def test_link_trims_ids(invoke, root):
    invoke("init", "atlas")
    invoke("ads", "link", "atlas", "  1234567890 ", "--login-customer-id", " 9876543210\t")
    assert config(root, "atlas")["ads"] == {"customer_id": "1234567890", "login_customer_id": "9876543210"}


def test_show_prints_linked_ids(invoke, no_network):
    invoke("init", "atlas")
    invoke("ads", "link", "atlas", "1234567890", "--login-customer-id", "9876543210")
    output = invoke("ads", "show", "atlas")
    assert "1234567890" in output and "9876543210" in output
    no_network.assert_not_called()


def test_show_unlinked_project_says_not_linked(invoke, no_network):
    invoke("init", "atlas")
    assert "not linked" in invoke("ads", "show", "atlas")
    no_network.assert_not_called()


def test_show_does_not_modify_project_file(invoke, root):
    invoke("init", "atlas")
    invoke("ads", "link", "atlas", "1234567890")
    before = (root / "atlas" / "project.yaml").read_text()
    invoke("ads", "show", "atlas")
    assert (root / "atlas" / "project.yaml").read_text() == before


def test_show_json_reports_linked_ids(invoke, no_network):
    invoke("init", "atlas")
    invoke("ads", "link", "atlas", "1234567890", "--login-customer-id", "9876543210")
    assert json.loads(invoke("ads", "show", "atlas", "--json")) == {
        "project": "atlas",
        "ads": {"customer_id": "1234567890", "login_customer_id": "9876543210"},
    }
    no_network.assert_not_called()


def test_show_json_reports_unlinked_project_as_null(invoke, no_network):
    invoke("init", "atlas")
    assert json.loads(invoke("ads", "show", "atlas", "--json")) == {"project": "atlas", "ads": None}
    no_network.assert_not_called()
