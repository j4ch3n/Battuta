"""Project files with and without an ads section load through the real registry, with no Google or Linear call."""

from unittest.mock import patch

import click
import pytest
import yaml

from battuta_project.models import AdsConfig

ATLAS = "https://github.com/team/atlas-api"

OLD_PROJECT = """\
version: 1
linear:
  project_id: project-1
  team_id: team-1
github:
  repository: team/atlas-api
obsidian:
  folder: Projects/Atlas
"""

NEW_PROJECT = OLD_PROJECT + """\
ads:
  customer_id: '1234567890'
  login_customer_id: '9876543210'
"""

CUSTOMER_ONLY_PROJECT = OLD_PROJECT + """\
ads:
  customer_id: '1234567890'
"""


@pytest.fixture
def no_network():
    """Fail any attempt to build an HTTP client or Linear client."""
    with patch("httpx.Client", side_effect=AssertionError("network call attempted")) as client, \
            patch("battuta_project.linear.LinearClient", side_effect=AssertionError("network call attempted")) as linear:
        yield client, linear


@pytest.fixture
def write_project(registry, root):
    registry.init("atlas-api", github=ATLAS)

    def write(text: str):
        (root / "atlas-api" / "project.yaml").write_text(text, encoding="utf-8")
    return write


def project_file(root):
    return root / "atlas-api" / "project.yaml"


def test_old_project_file_without_ads_loads_as_unlinked_and_is_not_rewritten(registry, root, write_project, no_network):
    write_project(OLD_PROJECT)
    before = project_file(root).read_bytes()
    project = registry.load("atlas-api")
    assert project.config.ads is None
    assert project.config.linear.project_id == "project-1"
    assert project_file(root).read_bytes() == before
    no_network[0].assert_not_called()
    no_network[1].assert_not_called()


def test_new_project_file_with_ads_loads_both_ids(registry, write_project, no_network):
    write_project(NEW_PROJECT)
    assert registry.load("atlas-api").config.ads == AdsConfig(customer_id="1234567890", login_customer_id="9876543210")
    no_network[0].assert_not_called()


def test_new_project_file_with_customer_only_loads_without_login_id(registry, write_project, no_network):
    write_project(CUSTOMER_ONLY_PROJECT)
    assert registry.load("atlas-api").config.ads == AdsConfig(customer_id="1234567890", login_customer_id=None)
    no_network[0].assert_not_called()


def test_link_ads_on_old_file_persists_ids_and_keeps_other_sections(registry, write_project, root, no_network):
    write_project(OLD_PROJECT)
    project = registry.load("atlas-api")
    linked = registry.link_ads(project, AdsConfig(customer_id="1234567890", login_customer_id="9876543210"))
    assert linked.config.ads == AdsConfig(customer_id="1234567890", login_customer_id="9876543210")
    reloaded = registry.load("atlas-api")
    assert reloaded.config.ads == AdsConfig(customer_id="1234567890", login_customer_id="9876543210")
    config = yaml.safe_load(project_file(root).read_text())
    assert config == {**yaml.safe_load(OLD_PROJECT), "ads": {"customer_id": "1234567890", "login_customer_id": "9876543210"}}
    assert reloaded.config.linear == project.config.linear
    assert reloaded.config.github == project.config.github
    assert reloaded.config.obsidian == project.config.obsidian
    no_network[0].assert_not_called()
    no_network[1].assert_not_called()


@pytest.mark.parametrize("ads", [
    "ads:\n  customer_id: '1234567890'\n  budget: 10\n",
    "ads:\n  customer_id: '1234567890'\n  login_customer_id: '9876543210'\n  budget: 10\n",
], ids=["customer-only", "both-ids"])
def test_unknown_ads_key_is_a_user_facing_error(registry, write_project, root, ads, no_network):
    write_project(OLD_PROJECT + ads)
    with pytest.raises(click.ClickException, match="project.yaml"):
        registry.load("atlas-api")
    no_network[0].assert_not_called()


def test_ads_show_and_load_make_no_network_call(invoke, registry, write_project, root, no_network):
    write_project(NEW_PROJECT)
    before = project_file(root).read_bytes()
    output = invoke("ads", "show", "atlas-api")
    assert "1234567890" in output and "9876543210" in output
    registry.load("atlas-api")
    registry.list_projects()
    assert project_file(root).read_bytes() == before
    no_network[0].assert_not_called()
    no_network[1].assert_not_called()


def test_old_project_ads_show_reports_not_linked_without_network(invoke, write_project, no_network):
    write_project(OLD_PROJECT)
    assert "not linked" in invoke("ads", "show", "atlas-api")
    no_network[0].assert_not_called()
    no_network[1].assert_not_called()


def test_link_ads_and_show_make_no_network_call_on_old_file(invoke, write_project, no_network):
    write_project(OLD_PROJECT)
    invoke("ads", "link", "atlas-api", "1234567890", "--login-customer-id", "9876543210")
    assert "1234567890" in invoke("ads", "show", "atlas-api")
    no_network[0].assert_not_called()
    no_network[1].assert_not_called()


LANDING_ONLY_PROJECT = OLD_PROJECT + """\
ads:
  landing_slug: atlas-landing
"""


def test_landing_only_project_file_loads_and_is_not_rewritten_on_read(registry, root, write_project, no_network):
    write_project(LANDING_ONLY_PROJECT)
    before = project_file(root).read_bytes()
    project = registry.load("atlas-api")
    assert project.config.ads == AdsConfig(landing_slug="atlas-landing")
    assert project_file(root).read_bytes() == before
    no_network[0].assert_not_called()
    no_network[1].assert_not_called()


def test_link_ads_keeps_existing_landing_slug(registry, write_project, root, no_network):
    write_project(LANDING_ONLY_PROJECT)
    registry.link_ads(registry.load("atlas-api"), AdsConfig(customer_id="1234567890"))
    assert registry.load("atlas-api").config.ads == AdsConfig(customer_id="1234567890", landing_slug="atlas-landing")
    assert yaml.safe_load(project_file(root).read_text())["ads"] == {
        "customer_id": "1234567890", "login_customer_id": None, "landing_slug": "atlas-landing",
    }
    no_network[0].assert_not_called()


def test_changing_customer_id_never_clears_landing_slug(registry, write_project, no_network):
    write_project(NEW_PROJECT)
    registry.link_landing(registry.load("atlas-api"), "atlas-landing")
    registry.link_ads(registry.load("atlas-api"), AdsConfig(customer_id="2222222222"))
    assert registry.load("atlas-api").config.ads == AdsConfig(customer_id="2222222222", landing_slug="atlas-landing")
    no_network[0].assert_not_called()


def test_link_landing_on_old_file_persists_slug_and_keeps_other_sections(registry, write_project, root, no_network):
    write_project(OLD_PROJECT)
    registry.link_landing(registry.load("atlas-api"), "atlas-landing")
    reloaded = registry.load("atlas-api")
    assert reloaded.config.ads == AdsConfig(landing_slug="atlas-landing")
    assert yaml.safe_load(project_file(root).read_text()) == {
        **yaml.safe_load(OLD_PROJECT), "ads": {"customer_id": None, "login_customer_id": None, "landing_slug": "atlas-landing"},
    }
    assert reloaded.config.linear == registry.load("atlas-api").config.linear
    no_network[0].assert_not_called()
    no_network[1].assert_not_called()


def test_link_landing_keeps_existing_account(registry, write_project, root, no_network):
    write_project(NEW_PROJECT)
    registry.link_landing(registry.load("atlas-api"), "atlas-landing")
    assert registry.load("atlas-api").config.ads == AdsConfig(
        customer_id="1234567890", login_customer_id="9876543210", landing_slug="atlas-landing",
    )
    no_network[0].assert_not_called()


def test_landing_only_project_show_is_account_free(invoke, write_project, no_network):
    write_project(LANDING_ONLY_PROJECT)
    output = invoke("ads", "show", "atlas-api")
    assert "not linked" in output and "atlas-landing" in output
    no_network[0].assert_not_called()
    no_network[1].assert_not_called()
