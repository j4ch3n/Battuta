import shutil
import sqlite3
from pathlib import Path

import pytest

from battuta_artifacts import registry as registry_module
from battuta_artifacts.registry import Registry, migrate


@pytest.fixture
def path(tmp_path):
    return tmp_path / "registry.sqlite3"


@pytest.fixture
def registry(path):
    migrate(path)
    return Registry(path)


@pytest.fixture(autouse=True)
def no_project_checkout(monkeypatch):
    monkeypatch.setattr("battuta_artifacts.files.allowed_link_root", lambda project: None)


def make(registry, source: Path, slug: str, *, project=None, versions=2, public="research-v{}.md") -> list[Path]:
    """Register an artifact with `versions` Markdown versions; return the recorded version directories."""
    source.mkdir(parents=True, exist_ok=True)
    for number in range(1, versions + 1):
        (source / "research.md").write_text(f"# {slug} v{number}")
        args = {"source_root": str(source), "entry_path": "research.md", "format": "markdown",
                "files": {"research.md": "text/markdown"}, "version_paths": {"research.md": public.format(number)}}
        if number == 1:
            registry.register(slug=slug, title=slug, description=slug, project=project,
                              name=slug if project else None, **args)
        else:
            registry.add_version(slug, status="draft", **args)
    with sqlite3.connect(registry.path) as db:
        return [Path(row[0]) for row in db.execute(
            "SELECT directory FROM artifact_versions WHERE artifact_id="
            "(SELECT id FROM artifacts WHERE slug=?) ORDER BY version", (slug,))]


def test_deregister_removes_every_recorded_version_copy(registry, tmp_path):
    directories = make(registry, tmp_path / "src", "report")
    assert len(directories) == 2 and (directories[0] / "research-v1.md").read_text() == "# report v1"

    report = registry.deregister("report")

    assert sorted(report.removed) == sorted(str(d) for d in directories)
    assert not report.failed and not report.missing
    assert not any(d.exists() for d in directories)
    assert not directories[0].parent.exists()


def test_deregister_project_removes_owned_copies_and_reports(registry, tmp_path):
    owned = make(registry, tmp_path / "atlas", "owned", project="atlas")
    other = make(registry, tmp_path / "elsewhere", "other", project="other")

    slugs, report = registry.deregister_project("atlas", tmp_path / "atlas")

    assert slugs == ["owned"]
    assert sorted(report.removed) == sorted(str(d) for d in owned)
    assert not any(d.exists() for d in owned)
    assert (other[0] / "research-v1.md").read_text() == "# other v1"


def test_original_source_survives_deregister(registry, tmp_path):
    source = tmp_path / "src"
    directories = make(registry, source, "report", public="research.md")
    assert (directories[0] / "research.md").name == (source / "research.md").name

    registry.deregister("report")

    assert (source / "research.md").read_bytes() == b"# report v2"
    assert not any(d.exists() for d in directories)


def test_missing_paths_are_reported_and_not_fatal(registry, tmp_path):
    directories = make(registry, tmp_path / "src", "report", versions=3)
    shutil.rmtree(directories[1])

    report = registry.deregister("report")

    assert str(directories[1]) in report.missing
    assert sorted(report.removed) == sorted(str(d) for d in (directories[0], directories[2]))
    assert not report.failed and registry.list() == []


def test_missing_versions_root_is_not_fatal(registry, tmp_path):
    make(registry, tmp_path / "src", "report")
    shutil.rmtree(tmp_path / "versions")

    report = registry.deregister("report")

    assert report.removed == [] and report.failed == []
    assert report.missing and registry.list() == []


def test_similar_slug_and_id_prefix_are_untouched(registry, tmp_path):
    first = make(registry, tmp_path / "a", "report")
    second = make(registry, tmp_path / "b", "report-2")

    registry.deregister("report")

    assert not any(d.exists() for d in first)
    assert [item["slug"] for item in registry.list()] == ["report-2"]
    assert (second[0] / "research-v1.md").read_bytes() == b"# report-2 v1"
    assert (second[1] / "research-v2.md").read_bytes() == b"# report-2 v2"


def artifact_id(path, slug):
    with sqlite3.connect(path) as db:
        return db.execute("SELECT id FROM artifacts WHERE slug=?", (slug,)).fetchone()[0]


def test_id_prefix_sibling_directory_is_untouched(registry, path, tmp_path):
    directories = make(registry, tmp_path / "a", "report")
    first_id = artifact_id(path, "report")
    sibling = directories[0].parent.parent / f"{first_id}-2"
    sibling.mkdir()
    (sibling / "sentinel.txt").write_bytes(b"sentinel-bytes")

    registry.deregister("report")

    assert (sibling / "sentinel.txt").read_bytes() == b"sentinel-bytes"
    assert not any(d.exists() for d in directories) and not directories[0].parent.exists()


def test_symlinked_artifact_directory_is_refused_and_target_survives(registry, path, tmp_path):
    directories = make(registry, tmp_path / "a", "report")
    scope = directories[0].parent
    shutil.rmtree(scope)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_bytes(b"keep")
    scope.symlink_to(outside, target_is_directory=True)

    report = registry.deregister("report")

    assert [item["path"] for item in report.failed] == [str(scope)]
    assert report.removed == []
    assert (outside / "keep.txt").read_bytes() == b"keep"


def test_out_of_scope_recorded_directory_is_skipped_and_target_survives(registry, path, tmp_path):
    directories = make(registry, tmp_path / "a", "report")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_bytes(b"keep")
    with sqlite3.connect(path) as db:
        db.execute("UPDATE artifact_versions SET directory=? WHERE directory=?", (str(outside), str(directories[1])))

    report = registry.deregister("report")

    assert [item["path"] for item in report.failed] == [str(outside)]
    assert "outside" in report.failed[0]["error"]
    assert (outside / "keep.txt").read_bytes() == b"keep"


def test_partial_failure_is_reported_and_registry_stays_consistent(registry, tmp_path, monkeypatch):
    directories = make(registry, tmp_path / "src", "report", versions=3)
    real = shutil.rmtree

    def flaky(path, *args, **kwargs):
        if Path(path) == directories[1]:
            raise PermissionError("denied")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(registry_module.shutil, "rmtree", flaky)

    report = registry.deregister("report")

    assert registry.list() == []
    assert [item["path"] for item in report.failed] == [str(directories[1])]
    assert "denied" in report.failed[0]["error"]
    assert not directories[0].exists() and not directories[2].exists() and directories[1].exists()


def test_failed_database_delete_keeps_version_copies(registry, path, tmp_path):
    directories = make(registry, tmp_path / "src", "report")
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TRIGGER refuse_delete BEFORE DELETE ON artifacts
                   BEGIN SELECT RAISE(ABORT, 'blocked'); END""")

    with pytest.raises(sqlite3.IntegrityError, match="blocked"):
        registry.deregister("report")

    assert all((d / f"research-v{n}.md").exists() for n, d in enumerate(directories, 1))
    assert [item["slug"] for item in registry.list()] == ["report"]


def test_symlink_in_scope_is_unlinked_not_followed(registry, tmp_path):
    directories = make(registry, tmp_path / "src", "report", versions=1)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    link = directories[0].parent / "linked"
    link.symlink_to(outside, target_is_directory=True)
    plain = directories[0].parent / "note.txt"
    plain.write_text("stray")

    report = registry.deregister("report")

    assert str(link) in report.removed and str(plain) in report.removed and not report.failed
    assert not link.is_symlink() and not plain.exists()
    assert (outside / "keep.txt").read_text() == "keep"
