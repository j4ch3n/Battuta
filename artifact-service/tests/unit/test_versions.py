"""Version commands: build, publish and rollback for bundles, and Markdown copies refreshed from their origin."""

import json

import pytest
from fastapi.testclient import TestClient

from battuta_artifacts.app import create_app

PUBLIC = {"BATTUTA_PRIVATE_ARTIFACT_BASE_URL": "https://example.test/artifacts"}


def body(result):
    return json.loads(result.output)


def page(bundle, slug, path=""):
    with TestClient(create_app(bundle.store.path)) as client:
        return client.get(f"/artifacts/a/{slug}/{path}").text


def rollback(bundle, target):
    return bundle.command("rollback", "--project", "procurement", "--artifact", "sizing", "--to", str(target), env=PUBLIC)


def test_build_publish_and_rollback_move_the_served_version(bundle):
    assert bundle.init("--vendor", "mermaid").exit_code == 0
    assert bundle.publish().exit_code == 0
    assert "VRAM" in page(bundle, "sizing")

    (bundle.directory / "index.html").write_text("<p>second</p>")
    built = bundle.build()
    assert built.exit_code == 0, built.output
    assert (body(built)["artifact"]["served_version"], body(built)["artifact"]["latest_version"]) == (1, 2)
    assert "VRAM" in page(bundle, "sizing")

    assert bundle.publish().exit_code == 0
    assert "second" in page(bundle, "sizing")
    assert bundle.store.get("sizing")["served_version"] == 2

    assert rollback(bundle, 1).exit_code == 0
    assert "VRAM" in page(bundle, "sizing")
    assert bundle.store.get("sizing")["served_version"] == 1


def test_rollback_rejects_unknown_versions_and_repeats_without_change(bundle):
    assert bundle.init("--vendor", "mermaid").exit_code == 0
    assert bundle.publish().exit_code == 0
    assert rollback(bundle, 9).exit_code == 3
    revision = bundle.store.get("sizing")["revision"]

    assert rollback(bundle, 1).exit_code == 0
    assert bundle.store.get("sizing")["revision"] == revision


def test_build_respects_the_expected_revision(bundle):
    assert bundle.init("--vendor", "mermaid").exit_code == 0
    assert bundle.build("--expected-revision", "9").exit_code == 4
    assert bundle.store.get("sizing")["latest_version"] == 1


@pytest.fixture
def origin(tmp_path):
    path = tmp_path / "origin" / "research.md"
    path.parent.mkdir()
    path.write_text("# First")
    return path


def add_markdown(bundle, origin):
    return bundle.command("add-file", "--type", "markdown", "--file", str(origin), "--slug", "research",
                          "--title", "Research", "--description", "Notes", env=PUBLIC)


def replace_latest(bundle, slug="research"):
    return bundle.command("add-file", "--type", "markdown", "--slug", slug, "--replace-latest", env=PUBLIC)


def test_markdown_copy_is_version_one_and_keeps_serving_the_copy(bundle, origin):
    assert add_markdown(bundle, origin).exit_code == 0
    origin.write_text("# Edited at origin")

    serving = bundle.store.get("research")["serving"]
    assert (serving["entry_path"], serving["files"]) == ("research-v1.md", {"research-v1.md": "text/markdown"})
    assert "First" in page(bundle, "research")
    assert "Edited" not in page(bundle, "research")


def test_replace_latest_reports_an_unchanged_origin_without_a_version(bundle, origin):
    add_markdown(bundle, origin)

    result = replace_latest(bundle)

    assert (result.exit_code, body(result)["unchanged"]) == (0, True)
    assert bundle.store.get("research")["latest_version"] == 1


def test_replace_latest_publishes_a_new_version_and_rollback_restores_the_first(bundle, origin):
    add_markdown(bundle, origin)
    origin.write_text("# Second")

    result = replace_latest(bundle)

    assert (result.exit_code, body(result)["unchanged"]) == (0, False)
    assert bundle.store.get("research")["served_version"] == 2
    assert "Second" in page(bundle, "research")
    assert bundle.command("rollback", "--slug", "research", "--to", "1", env=PUBLIC).exit_code == 0
    assert bundle.store.get("research")["served_version"] == 1
    assert "First" in page(bundle, "research")
    assert bundle.command("rollback", "--to", "1", env=PUBLIC).exit_code == 2


def test_replace_latest_only_applies_to_recorded_markdown_origins(bundle, origin):
    assert bundle.init("--vendor", "mermaid").exit_code == 0
    add_markdown(bundle, origin)

    assert replace_latest(bundle, slug="sizing").exit_code == 2
    assert bundle.command("add-file", "--type", "markdown", "--slug", "research", "--replace-latest",
                          "--file", str(origin), env=PUBLIC).exit_code == 2


def test_missing_origin_is_reported_and_no_version_is_added(bundle, origin):
    add_markdown(bundle, origin)
    origin.unlink()

    assert replace_latest(bundle).exit_code == 5
    assert bundle.store.get("research")["latest_version"] == 1
