"""Documentation indexes are recursive; directory presentation is bounded."""

import json
import subprocess
from unittest.mock import patch

import pytest

from battuta_project.explain import explain_project
from battuta_project.models import AdsConfig, GithubConfig
from battuta_project.presentation import render


def test_overview_reports_workspace_paths_without_creating_files(project):
    before = sorted(path.name for path in project.root.iterdir())
    output = render("explain.md.j2", explain_project(project))
    assert "Managed Project Directory: ~/.battuta/projects/atlas-api" in output
    assert "Project Root: ~/.battuta/projects/atlas-api/code" in output
    assert sorted(path.name for path in project.root.iterdir()) == before


def test_index_finds_deep_docs_but_limits_tree_to_two_directory_levels(project, project_file):
    for path in ("README.md", "AGENTS.md", "docs/README.md", "src/AGENTS.md", "src/api/README.md", "src/api/internal/AGENTS.md"):
        project_file(path)
    project_file("src/api/deep_file.py")
    result = explain_project(project)
    assert result.readme == "README.md"
    assert result.agents == "AGENTS.md"
    assert result.sub_readmes == ["docs/README.md", "src/api/README.md"]
    assert result.sub_agents == ["src/AGENTS.md", "src/api/internal/AGENTS.md"]
    assert result.tree == [
        "code/", "|-- AGENTS.md", "|-- README.md", "|-- docs/", "|   `-- README.md",
        "`-- src/", "    |-- AGENTS.md", "    `-- api/",
    ]


def test_generated_and_symlink_content_is_excluded(project, project_file, home):
    for path in (".git/README.md", "node_modules/pkg/AGENTS.md", ".venv/lib/README.md", "dist/README.md", "__pycache__/README.md"):
        project_file(path)
    outside = home / "outside"
    outside.mkdir()
    (outside / "AGENTS.md").write_text("outside")
    (project.code / "linked").symlink_to(outside, target_is_directory=True)
    (project.code / "README.md").symlink_to(outside / "AGENTS.md")
    result = explain_project(project)
    assert result.readme is None
    assert result.sub_readmes == []
    assert result.sub_agents == []
    assert result.tree == ["code/"]


def test_render_exposes_context_without_internal_registry_files(project, project_file):
    project_file("README.md")
    output = render("explain.md.j2", explain_project(project))
    assert "Project Root: ~/.battuta/projects/atlas-api/code" in output
    assert "- README.md: README.md" in output
    assert "- AGENTS.md: not found" in output
    assert "none found" in output
    for internal in ("MEMORY.md", "project.yaml", ".config.json"):
        assert internal not in output


def test_missing_repository_is_reported_without_inventing_a_url(project):
    unlinked = project.model_copy(update={
        "config": project.config.model_copy(update={"github": GithubConfig()}),
    })
    output = render("explain.md.j2", explain_project(unlinked))
    assert "Repository URL: no GitHub repository linked yet" in output


def _artifact(slug, project, **fields):
    return {"slug": slug, "name": slug, "project": project, "status": "published", **fields}


def test_artifacts_list_only_this_projects_entries_with_default_kind(project, monkeypatch):
    listing = {"ok": True, "artifacts": [
        _artifact("report", "atlas-api", url="https://private/a/report/"),
        _artifact("site", "atlas-api", kind="app", status="published", url="https://site.example.com/",
                  public_url="https://site.example.com/"),
        _artifact("other", "harbor-web"),
    ]}
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, json.dumps(listing), ""))
    artifacts = explain_project(project).artifacts
    assert [(item.slug, item.kind) for item in artifacts] == [("report", "static"), ("site", "app")]
    assert artifacts[0].public_url is None
    assert artifacts[1].public_url == "https://site.example.com/"


def test_explain_links_a_public_app_only_to_its_public_url(project, monkeypatch):
    listing = {"ok": True, "artifacts": [
        _artifact("site", "atlas-api", kind="app", status="published", url="https://site.example.com/",
                  public_url="https://site.example.com/"),
    ]}
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, json.dumps(listing), ""))
    output = render("explain.md.j2", explain_project(project))
    assert "- site (app, published): public https://site.example.com/ (no local copy)" in output
    assert "private" not in output.split("site (app")[1].splitlines()[0]


def _missing_binary(*args, **kwargs):
    raise FileNotFoundError("battuta-artifact")


@pytest.mark.parametrize("behaviour", [
    pytest.param(lambda *args, **kwargs: subprocess.CompletedProcess(args, 1, "", "boom"), id="nonzero-exit"),
    pytest.param(lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, "not json", ""), id="invalid-json"),
    pytest.param(lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, "{}", ""), id="missing-key"),
    pytest.param(_missing_binary, id="missing-binary"),
])
def test_unavailable_artifact_registry_does_not_fail_explain(project, monkeypatch, behaviour):
    monkeypatch.setattr(subprocess, "run", behaviour)
    assert explain_project(project).artifacts is None


def with_ads(project, **ads):
    return project.model_copy(update={
        "config": project.config.model_copy(update={"ads": AdsConfig(**ads)}),
    })


def test_explain_shows_linked_ads_customer_and_login_ids(project):
    output = render("explain.md.j2", explain_project(with_ads(project, customer_id="1234567890", login_customer_id="9876543210")))
    assert "Google Ads customer ID: 1234567890" in output
    assert "Google Ads login customer ID: 9876543210" in output


def test_explain_reports_unset_login_id_when_only_customer_is_linked(project):
    output = render("explain.md.j2", explain_project(with_ads(project, customer_id="1234567890")))
    assert "Google Ads customer ID: 1234567890" in output
    assert "Google Ads login customer ID: not set" in output


def test_explain_reports_ads_not_linked_without_ads_section(project):
    output = render("explain.md.j2", explain_project(project))
    assert "Google Ads customer ID: not linked" in output
    assert "Google Ads login customer ID" not in output


def test_explain_reports_not_linked_for_landing_only_project(project):
    output = render("explain.md.j2", explain_project(with_ads(project, landing_slug="atlas-landing")))
    assert "Google Ads customer ID: not linked" in output
    assert "Google Ads login customer ID" not in output


def test_explain_with_ads_makes_no_network_client_calls(project):
    unlinked = with_ads(project, customer_id="1234567890", login_customer_id="9876543210")
    with patch("httpx.Client") as http_client, patch("battuta_project.linear.LinearClient") as linear_client:
        render("explain.md.j2", explain_project(unlinked))
    http_client.assert_not_called()
    linear_client.assert_not_called()
