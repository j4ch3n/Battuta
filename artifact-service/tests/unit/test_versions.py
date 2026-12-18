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


# Snapshot and registry storage for hard-linked versions (no CLI involved).

import hashlib
import os
import shutil
import sqlite3
from pathlib import Path

from battuta_artifacts.registry import Registry, migrate
from battuta_artifacts.versions import snapshot

FILES = {"index.html": "text/html", "app.js": "text/javascript"}


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    (root / "index.html").write_text("<p>one</p>")
    (root / "app.js").write_text("v1")
    return root


@pytest.fixture
def registry(tmp_path):
    path = tmp_path / "registry.sqlite3"
    migrate(path)
    return Registry(path)


def previous_of(hashes: dict[str, str], directory: Path) -> dict[str, tuple[str, Path]]:
    return {path: (digest, directory / path) for path, digest in hashes.items()}


def inode(path: Path) -> int:
    return os.stat(path).st_ino


def test_unchanged_file_is_linked_and_changed_file_is_copied(source, tmp_path):
    first = tmp_path / "versions" / "1"
    hashes = snapshot(first, str(source), {"index.html": "index.html", "app.js": "app.js"}, link_root=None)
    (source / "app.js").write_text("v2")

    second = tmp_path / "versions" / "2"
    snapshot(second, str(source), {"index.html": "index.html", "app.js": "app.js"}, link_root=None,
             previous=previous_of(hashes, first))

    assert inode(second / "index.html") == inode(first / "index.html")
    assert inode(second / "app.js") != inode(first / "app.js")
    assert (second / "app.js").read_text() == "v2"
    assert (first / "app.js").read_text() == "v1"
    assert inode(second / "index.html") != inode(source / "index.html")


def test_editing_the_working_file_after_build_leaves_the_version_unchanged(source, tmp_path):
    first = tmp_path / "versions" / "1"
    hashes = snapshot(first, str(source), {"index.html": "index.html"}, link_root=None)
    second = tmp_path / "versions" / "2"
    snapshot(second, str(source), {"index.html": "index.html"}, link_root=None, previous=previous_of(hashes, first))

    (source / "index.html").write_text("<p>edited</p>")

    assert (first / "index.html").read_text() == "<p>one</p>"
    assert (second / "index.html").read_text() == "<p>one</p>"


def test_failed_link_falls_back_to_copying_the_bytes(source, tmp_path, monkeypatch):
    first = tmp_path / "versions" / "1"
    hashes = snapshot(first, str(source), {"index.html": "index.html"}, link_root=None)

    def refuse(*args, **kwargs):
        raise OSError("cross-device link")

    monkeypatch.setattr(os, "link", refuse)
    second = tmp_path / "versions" / "2"
    snapshot(second, str(source), {"index.html": "index.html"}, link_root=None, previous=previous_of(hashes, first))

    assert (second / "index.html").read_text() == "<p>one</p>"
    assert inode(second / "index.html") != inode(first / "index.html")


def test_version_files_are_read_only_and_directories_writable(source, tmp_path):
    directory = tmp_path / "versions" / "1"
    snapshot(directory, str(source), {"index.html": "index.html", "app.js": "app.js"}, link_root=None)

    for name in ("index.html", "app.js"):
        assert stat_mode(directory / name) & 0o222 == 0
    assert stat_mode(directory) & 0o200


def stat_mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


def test_registry_links_unchanged_files_and_stores_their_hashes(registry, source):
    registry.register(slug="demo", title="Demo", description="Demo", source_root=str(source), entry_path="index.html",
                      format="html", files=FILES)
    registry.add_version("demo", source_root=str(source), entry_path="index.html", format="html", files=FILES,
                         status="draft")
    first, second = (registry.version("demo", n)["root"] for n in (1, 2))

    assert inode(Path(second, "index.html")) == inode(Path(first, "index.html"))
    with sqlite3.connect(registry.path) as db:
        digests = dict(db.execute("SELECT public_path, sha256 FROM artifact_version_files WHERE version=2"))
    assert digests["app.js"] == hashlib.sha256(b"v1").hexdigest()


def test_previous_version_without_hashes_copies_every_file(registry, source):
    registry.register(slug="demo", title="Demo", description="Demo", source_root=str(source), entry_path="index.html",
                      format="html", files=FILES)
    with sqlite3.connect(registry.path) as db:
        db.execute("UPDATE artifact_version_files SET sha256=NULL WHERE version=1")
    registry.add_version("demo", source_root=str(source), entry_path="index.html", format="html", files=FILES,
                         status="draft")
    first, second = (registry.version("demo", n)["root"] for n in (1, 2))

    assert inode(Path(second, "index.html")) != inode(Path(first, "index.html"))
    assert inode(Path(second, "app.js")) != inode(Path(first, "app.js"))
    with sqlite3.connect(registry.path) as db:
        assert db.execute("SELECT COUNT(*) FROM artifact_version_files WHERE version=2 AND sha256 IS NULL").fetchone()[0] == 0


def test_deregister_removes_read_only_linked_copies(registry, source):
    registry.register(slug="demo", title="Demo", description="Demo", source_root=str(source), entry_path="index.html",
                      format="html", files=FILES)
    registry.add_version("demo", source_root=str(source), entry_path="index.html", format="html", files=FILES,
                         status="draft")
    directories = [Path(registry.version("demo", n)["root"]) for n in (1, 2)]

    report = registry.deregister("demo")

    assert not report.failed
    assert not any(directory.exists() for directory in directories)


def test_deleting_one_version_keeps_the_linked_file_of_another(registry, source):
    registry.register(slug="demo", title="Demo", description="Demo", source_root=str(source), entry_path="index.html",
                      format="html", files=FILES)
    registry.add_version("demo", source_root=str(source), entry_path="index.html", format="html", files=FILES,
                         status="draft")
    first, second = (Path(registry.version("demo", n)["root"]) for n in (1, 2))

    shutil.rmtree(first)

    assert (second / "index.html").read_text() == "<p>one</p>"
