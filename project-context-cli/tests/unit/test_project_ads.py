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


@pytest.mark.parametrize("args, stored", [
    (["atlas", "123-456-7890"], {"customer_id": "1234567890", "login_customer_id": None}),
    (["atlas", "1234567890", "--login-customer-id", "987-654-3210"], {"customer_id": "1234567890", "login_customer_id": "9876543210"}),
], ids=["hyphenated-customer", "hyphenated-login"])
def test_hyphenated_ids_are_stored_as_ten_digits(invoke, root, no_network, args, stored):
    invoke("init", "atlas")
    invoke("ads", "link", *args)
    assert config(root, "atlas")["ads"] == stored
    no_network.assert_not_called()


@pytest.mark.parametrize("args, message", [
    (["atlas", "12345"], "Google Ads customer ID must be 10 digits"),
    (["atlas", "123-456-789"], "Google Ads customer ID must be 10 digits"),
    (["atlas", "1234-567-890"], "Google Ads customer ID must be 10 digits"),
    (["atlas", "12345678901"], "Google Ads customer ID must be 10 digits"),
    (["atlas", "abc-def-ghij"], "Google Ads customer ID must be 10 digits"),
    (["atlas", "123 456 7890"], "Google Ads customer ID must be 10 digits"),
    (["atlas", "1234567890", "--login-customer-id", "12345"], "Google Ads customer ID must be 10 digits"),
    (["atlas", "1234567890", "--login-customer-id", "123-456-789"], "Google Ads customer ID must be 10 digits"),
    (["atlas", "1234567890", "--login-customer-id", "abc-def-ghij"], "Google Ads customer ID must be 10 digits"),
    (["atlas", "1234567890", "--login-customer-id", "123 456 7890"], "Google Ads customer ID must be 10 digits"),
    (["atlas", ""], "must not be blank"),
    (["atlas", "   "], "must not be blank"),
    (["atlas", "1234567890", "--login-customer-id", ""], "must not be blank"),
], ids=[
    "short", "short-hyphenated", "wrong-grouping", "eleven-digits", "letters", "spaces",
    "login-short", "login-short-hyphenated", "login-letters", "login-spaces",
    "empty", "blank", "login-empty",
])
def test_invalid_ids_exit_with_clear_error_and_leave_project_unchanged(runner, invoke, root, no_network, args, message):
    invoke("init", "atlas")
    before = (root / "atlas" / "project.yaml").read_text()
    result = runner.invoke(main, ["ads", "link", *args])
    assert result.exit_code != 0
    assert message in result.output
    assert "Traceback" not in result.output
    assert (root / "atlas" / "project.yaml").read_text() == before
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


def test_show_json_linked_project_without_landing_prints_pre_change_json(invoke, no_network):
    invoke("init", "atlas")
    invoke("ads", "link", "atlas", "1234567890", "--login-customer-id", "9876543210")
    assert invoke("ads", "show", "atlas", "--json") == (
        '{"project": "atlas", "ads": {"customer_id": "1234567890", "login_customer_id": "9876543210"}}\n'
    )
    no_network.assert_not_called()


def test_show_json_linked_project_with_landing_includes_slug(invoke, no_network):
    invoke("init", "atlas")
    invoke("ads", "link", "atlas", "1234567890")
    invoke("ads", "landing", "atlas", "atlas-landing")
    assert json.loads(invoke("ads", "show", "atlas", "--json")) == {
        "project": "atlas",
        "ads": {"customer_id": "1234567890", "login_customer_id": None, "landing_slug": "atlas-landing"},
    }
    no_network.assert_not_called()


def test_show_json_reports_unlinked_project_as_null(invoke, no_network):
    invoke("init", "atlas")
    assert json.loads(invoke("ads", "show", "atlas", "--json")) == {"project": "atlas", "ads": None}
    no_network.assert_not_called()


def test_landing_sets_slug_on_unlinked_project_without_account(invoke, root, no_network):
    invoke("init", "atlas")
    output = invoke("ads", "landing", "atlas", "atlas-landing")
    assert config(root, "atlas")["ads"] == {"customer_id": None, "login_customer_id": None, "landing_slug": "atlas-landing"}
    assert "atlas-landing" in output
    assert "Traceback" not in output
    no_network.assert_not_called()


def test_landing_keeps_linked_account(invoke, root, no_network):
    invoke("init", "atlas")
    invoke("ads", "link", "atlas", "1234567890", "--login-customer-id", "9876543210")
    invoke("ads", "landing", "atlas", "atlas-landing")
    assert config(root, "atlas")["ads"] == {
        "customer_id": "1234567890", "login_customer_id": "9876543210", "landing_slug": "atlas-landing",
    }
    no_network.assert_not_called()


def test_link_keeps_existing_landing_slug(invoke, root, no_network):
    invoke("init", "atlas")
    invoke("ads", "landing", "atlas", "atlas-landing")
    invoke("ads", "link", "atlas", "1234567890")
    assert config(root, "atlas")["ads"] == {
        "customer_id": "1234567890", "login_customer_id": None, "landing_slug": "atlas-landing",
    }
    no_network.assert_not_called()


def test_changing_customer_id_keeps_landing_slug(invoke, root, no_network):
    invoke("init", "atlas")
    invoke("ads", "link", "atlas", "1234567890")
    invoke("ads", "landing", "atlas", "atlas-landing")
    invoke("ads", "link", "atlas", "2222222222")
    assert config(root, "atlas")["ads"]["landing_slug"] == "atlas-landing"
    assert config(root, "atlas")["ads"]["customer_id"] == "2222222222"
    no_network.assert_not_called()


def test_show_landing_only_project_says_not_linked_without_traceback(runner, invoke, no_network):
    invoke("init", "atlas")
    invoke("ads", "landing", "atlas", "atlas-landing")
    result = runner.invoke(main, ["ads", "show", "atlas"])
    assert result.exit_code == 0, result.output
    assert "not linked" in result.output
    assert "atlas-landing" in result.output
    assert "Traceback" not in result.output
    assert "None" not in result.output
    no_network.assert_not_called()


def test_show_json_landing_only_project_reports_null_account(invoke, no_network):
    invoke("init", "atlas")
    invoke("ads", "landing", "atlas", "atlas-landing")
    assert json.loads(invoke("ads", "show", "atlas", "--json")) == {
        "project": "atlas",
        "ads": {"customer_id": None, "login_customer_id": None, "landing_slug": "atlas-landing"},
    }
    no_network.assert_not_called()


@pytest.mark.parametrize("slug", ["", "   "], ids=["empty", "blank"])
def test_blank_landing_slug_is_refused_and_leaves_project_unchanged(runner, invoke, root, no_network, slug):
    invoke("init", "atlas")
    before = (root / "atlas" / "project.yaml").read_text()
    result = runner.invoke(main, ["ads", "landing", "atlas", slug])
    assert result.exit_code != 0
    assert "must not be blank" in result.output
    assert "Traceback" not in result.output
    assert (root / "atlas" / "project.yaml").read_text() == before
    no_network.assert_not_called()


def test_explain_landing_only_project_says_not_linked_and_exits_zero(invoke, memory_call, no_network):
    invoke("init", "atlas")
    invoke("ads", "landing", "atlas", "atlas-landing")
    output = invoke("explain", "atlas")
    assert "Google Ads customer ID: not linked" in output
    assert "Traceback" not in output
    no_network.assert_not_called()
