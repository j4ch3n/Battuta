import sqlite3
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import URL, create_engine

from battuta_artifacts.registry import Conflict, NotFound, Registry, SchemaError, migrate, migration_config


@pytest.fixture
def path(tmp_path):
    return tmp_path / "registry.sqlite3"


@pytest.fixture
def registry(path):
    migrate(path)
    return Registry(path)


@pytest.fixture(autouse=True)
def no_project_checkout(monkeypatch):
    # Registrations with a project would otherwise resolve the sibling project registry.
    monkeypatch.setattr("battuta_artifacts.files.allowed_link_root", lambda project: None)


def write_source(directory: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (directory / name).parent.mkdir(parents=True, exist_ok=True)
        (directory / name).write_text(text)
    return directory


def version_states(path: Path, slug: str) -> list[tuple[int, str]]:
    with sqlite3.connect(path) as db:
        return db.execute("SELECT version, status FROM artifact_versions WHERE artifact_id="
                          "(SELECT id FROM artifacts WHERE slug=?) ORDER BY version", (slug,)).fetchall()


def test_deregister_project_withdraws_owned_and_path_artifacts_only(registry, tmp_path):
    root = tmp_path / "atlas"
    source = write_source(root, {"source.md": "keep me"})
    other = write_source(tmp_path / "atlas-other", {"source.md": "other"})
    for slug, project, source_root in (("owned", "atlas", source), ("path", None, source), ("other", "other", other)):
        registry.register(slug=slug, title=slug, description=slug, source_root=str(source_root),
                          entry_path="source.md", format="markdown", files={"source.md": "text/markdown"},
                          project=project, name=slug if project else None)

    assert set(registry.deregister_project("atlas", root)[0]) == {"owned", "path"}
    assert [item["slug"] for item in registry.list()] == ["other"]
    assert source.joinpath("source.md").read_text() == "keep me"


def test_deregister_project_rolls_back_on_failure(registry, path, tmp_path):
    source = write_source(tmp_path / "atlas", {"index.html": "<p>x</p>"})
    for slug in ("one", "two"):
        registry.register(slug=slug, title=slug, description=slug, source_root=str(source),
                          entry_path="index.html", format="html", files={"index.html": "text/html"},
                          project="atlas", name=slug)
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TRIGGER refuse_delete BEFORE DELETE ON artifacts
                   WHEN OLD.slug = 'two' BEGIN SELECT RAISE(ABORT, 'blocked'); END""")

    with pytest.raises(sqlite3.IntegrityError, match="blocked"):
        registry.deregister_project("atlas", source)
    assert {item["slug"] for item in registry.list()} == {"one", "two"}


def test_deregister_project_finds_allowlisted_files_below_project(registry, tmp_path):
    write_source(tmp_path, {"index.html": "<p>x</p>", "atlas/report.md": "# r"})
    registry.register(slug="nested", title="Nested", description="Nested",
                      source_root=str(tmp_path), entry_path="index.html", format="html",
                      files={"index.html": "text/html", "atlas/report.md": "text/markdown"})

    assert registry.deregister_project("atlas", tmp_path / "atlas")[0] == ["nested"]
    assert registry.list() == []


def test_upgrade_snapshots_published_records_and_defaults_new_rows_to_draft(path, tmp_path):
    source = write_source(tmp_path / "source", {"index.html": "<p>old</p>"})
    engine = create_engine(URL.create("sqlite", database=str(path)))
    with engine.begin() as connection:
        config = migration_config()
        config.attributes["connection"] = connection
        command.upgrade(config, "0002_publication_status")
        connection.exec_driver_sql(f"INSERT INTO artifacts VALUES ('old', 'old', 'Old', 'Existing', '{source}', 'index.html', 'html', 1, 'then', 'then', 'published', NULL, NULL, NULL)")
        connection.exec_driver_sql("INSERT INTO artifact_files VALUES ('old', 'index.html', 'text/html')")
    engine.dispose()
    migrate(path)
    registry = Registry(path)

    old = registry.get("old")
    assert old["status"] == "published"
    assert old["serving"]["files"] == {"index.html": "text/html"}
    assert Path(old["serving"]["root"], "index.html").read_text() == "<p>old</p>"
    item = registry.register(slug="new", title="New", description="Draft", source_root=str(source),
                             entry_path="index.html", format="html", files={"index.html": "text/html"},
                             template="report", project=None, name=None)
    assert (item["status"], item["serving"]) == ("draft", None)
    assert item["template"] == "report"
    assert [row["slug"] for row in registry.list(published_only=True)] == ["old"]
    with sqlite3.connect(path) as db:
        db.execute("""INSERT INTO artifacts (id, slug, title, description, source_root, entry_path, format, created_at, updated_at)
                   VALUES ('raw', 'raw', 'Raw', 'Default', '/source', 'index.html', 'html', 'now', 'now')""")
        db.execute("INSERT INTO artifact_files VALUES ('raw', 'index.html', 'text/html')")
        assert db.execute("SELECT status FROM artifacts WHERE id='raw'").fetchone()[0] == "draft"
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE artifacts SET status='private'")


def test_first_publish_is_idempotent_and_revision_guarded(registry, tmp_path):
    source = write_source(tmp_path / "source", {"index.html": "<p>v1</p>"})
    item = registry.register(slug="draft", title="Draft", description="Hidden", source_root=str(source),
                             entry_path="index.html", format="html", files={"index.html": "text/html"})
    item = registry.publish("draft", expected_revision=1)

    assert (item["status"], item["revision"], item["served_version"]) == ("published", 2, 1)
    assert registry.publish("draft", expected_revision=2) == item
    with pytest.raises(Conflict):
        registry.publish("draft", expected_revision=1)


def build(registry: Registry, source: Path, text: str) -> None:
    (source / "index.html").write_text(text)
    registry.add_version("demo", source_root=str(source), entry_path="index.html", format="html",
                         files={"index.html": "text/html"}, status="draft")


def apply(registry: Registry, source: Path, step: str) -> None:
    if step == "build":
        build(registry, source, f"<p>{registry.get('demo')['latest_version'] + 1}</p>")
    elif step == "publish":
        registry.publish("demo")
    else:
        registry.rollback("demo", to=int(step.split(":")[1]))


@pytest.mark.parametrize("steps, served, states", [
    (["publish", "build", "publish"], 2, [(1, "published"), (2, "published")]),
    (["publish", "build", "publish", "rollback:1"], 1, [(1, "published"), (2, "draft")]),
    (["publish", "build", "publish", "build", "publish", "rollback:1"], 1,
     [(1, "published"), (2, "draft"), (3, "draft")]),
    (["publish", "build", "build", "rollback:1"], 1, [(1, "published"), (2, "draft"), (3, "draft")]),
    (["publish", "build", "publish", "build", "rollback:2"], 2, [(1, "published"), (2, "published"), (3, "draft")]),
    (["publish", "build", "publish", "rollback:1", "publish"], 2, [(1, "published"), (2, "published")]),
    (["publish", "build", "publish", "rollback:1", "rollback:2"], 2, [(1, "published"), (2, "published")]),
])
def test_served_version_is_highest_published_after_each_sequence(registry, path, tmp_path, steps, served, states):
    source = write_source(tmp_path / "source", {"index.html": "<p>1</p>"})
    registry.register(slug="demo", title="Demo", description="Versions", source_root=str(source),
                      entry_path="index.html", format="html", files={"index.html": "text/html"})
    for step in steps:
        apply(registry, source, step)

    assert registry.get("demo")["served_version"] == served
    assert version_states(path, "demo") == states


def test_served_bytes_come_from_the_version_not_the_working_copy(registry, tmp_path):
    source = write_source(tmp_path / "source", {"index.html": "<p>one</p>"})
    registry.register(slug="demo", title="Demo", description="Versions", source_root=str(source),
                      entry_path="index.html", format="html", files={"index.html": "text/html"})
    registry.publish("demo")
    (source / "index.html").write_text("<p>unbuilt edit</p>")
    serving_root = Path(registry.get("demo")["serving"]["root"])
    assert (serving_root / "index.html").read_text() == "<p>one</p>"

    build(registry, source, "<p>two</p>")
    registry.publish("demo")
    assert (Path(registry.get("demo")["serving"]["root"]) / "index.html").read_text() == "<p>two</p>"
    registry.rollback("demo", to=1)
    assert (Path(registry.get("demo")["serving"]["root"]) / "index.html").read_text() == "<p>one</p>"


def test_rollback_to_missing_version_changes_nothing(registry, path, tmp_path):
    source = write_source(tmp_path / "source", {"index.html": "<p>1</p>"})
    registry.register(slug="demo", title="Demo", description="Versions", source_root=str(source),
                      entry_path="index.html", format="html", files={"index.html": "text/html"})
    registry.publish("demo")
    with pytest.raises(NotFound):
        registry.rollback("demo", to=9)
    assert registry.get("demo")["revision"] == 2


def test_schema_requires_explicit_setup_and_setup_is_idempotent(path):
    with pytest.raises(SchemaError, match="setup"):
        Registry(path).check_schema()
    assert not path.exists()
    migrate(path)
    migrate(path)
    Registry(path).check_schema()


def test_register_conflict_update_and_deregister(registry, path, tmp_path):
    source = write_source(tmp_path / "source", {"index.html": "<p>x</p>", "app.js": "1"})
    item = registry.register(slug="demo", title="Demo", description="Walkthrough",
                             source_root=str(source), entry_path="index.html", format="html",
                             files={"index.html": "text/html", "app.js": "text/javascript"})
    assert item["revision"] == 1
    assert len(registry.list()) == 1
    with pytest.raises(Conflict):
        registry.register(slug="demo", title="Other", description="Other", source_root=str(source),
                          entry_path="index.html", format="html", files={"index.html": "text/html"})
    with pytest.raises(Conflict):
        registry.update_metadata("demo", title="Changed", expected_revision=2)
    registry.update_metadata("demo", title="Changed", expected_revision=1)
    assert registry.get("demo")["title"] == "Changed"
    assert len(registry.get("demo")["files"]) == 2
    registry.replace_files("demo", source_root=str(source), entry_path="index.html", format="html",
                           files={"index.html": "text/html"}, expected_revision=2)
    assert registry.get("demo")["files"] == {"index.html": "text/html"}
    assert registry.get("demo")["revision"] == 3
    registry.deregister("demo", expected_revision=3)
    assert registry.list() == []
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM artifact_files").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM artifact_versions").fetchone()[0] == 0


def test_missing_entry_rolls_back_registration_without_writing_a_version(registry, tmp_path):
    source = write_source(tmp_path / "source", {"other.html": "<p>x</p>"})
    with pytest.raises(sqlite3.IntegrityError):
        registry.register(slug="demo", title="Demo", description="Description", source_root=str(source),
                          entry_path="missing.html", format="html", files={"other.html": "text/html"})
    assert registry.list() == []
    assert not (registry.path.parent / "versions").exists()


def test_incompatible_schema_is_not_modified(registry, path):
    with sqlite3.connect(path) as db:
        db.execute("UPDATE alembic_version SET version_num='future'")
    before = path.read_bytes()

    with pytest.raises(SchemaError, match="setup"):
        Registry(path).check_schema()
    assert path.read_bytes() == before


def test_fresh_registry_at_head_has_apps_and_hash_columns(path):
    migrate(path)
    with sqlite3.connect(path) as db:
        artifact_columns = {row[1] for row in db.execute("PRAGMA table_info(artifacts)")}
        file_columns = {row[1] for row in db.execute("PRAGMA table_info(artifact_version_files)")}
        kind = db.execute("INSERT INTO artifacts (id, slug, title, description, source_root, entry_path, format, created_at, updated_at) "
                          "VALUES ('a', 'a', 'A', 'A', '/s', 'index.html', 'html', 'now', 'now') RETURNING kind").fetchone()[0]

    assert {"kind", "gateways", "worker_name", "has_database", "d1_database_id"} <= artifact_columns
    assert {"sha256", "served"} <= file_columns
    assert kind == "static"


@pytest.mark.parametrize("kind", ["static", "app"])
def test_kind_accepts_static_and_app(path, kind):
    migrate(path)
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO artifacts (id, slug, title, description, source_root, entry_path, format, created_at, updated_at, kind) "
                   "VALUES ('a', 'a', 'A', 'A', '/s', 'index.html', 'html', 'now', 'now', ?)", (kind,))


@pytest.mark.parametrize("kind", ["private-app", "page"])
def test_kind_rejects_other_values(path, kind):
    migrate(path)
    with sqlite3.connect(path) as db, pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO artifacts (id, slug, title, description, source_root, entry_path, format, created_at, updated_at, kind) "
                   "VALUES ('a', 'a', 'A', 'A', '/s', 'index.html', 'html', 'now', 'now', ?)", (kind,))


def test_database_flag_and_id_round_trip(registry, tmp_path):
    source = write_source(tmp_path / "source", {"package.json": "{}"})
    item = registry.register(slug="ledger", title="Ledger", description="Ledger", source_root=str(source),
                             entry_path="package.json", format="html", files={},
                             source_files={"package.json": "package.json"}, kind="app",
                             worker_name="battuta-app-ledger", has_database=True)
    assert item["has_database"] is True
    assert item["d1_database_id"] is None

    registry.set_database_id("ledger", "db-1")

    item = registry.get("ledger")
    assert (item["has_database"], item["d1_database_id"], item["revision"]) == (True, "db-1", 1)
