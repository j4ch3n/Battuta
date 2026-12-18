"""Transactional registry; only explicit setup is allowed to migrate schema.

Each artifact keeps one working source (`source_root`, `entry_path`, `artifact_files`) that
authors edit, and append-only versions. A version is an immutable copy of the working files
at build time. The served version is the highest-numbered published version.
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import URL, create_engine


class ArtifactError(Exception):
    code = "INVALID_INPUT"
    exit_code = 2


class NotFound(ArtifactError):
    code = "NOT_FOUND"
    exit_code = 3


class Conflict(ArtifactError):
    code = "CONFLICT"
    exit_code = 4


class SchemaError(ArtifactError):
    code = "SCHEMA_MISMATCH"
    exit_code = 5


class PublicSyncFailed(ArtifactError):
    code = "PUBLIC_SYNC_FAILED"
    exit_code = 6


class DeployFailed(ArtifactError):
    code = "DEPLOY_FAILED"
    exit_code = 7


class CloudCleanupFailed(ArtifactError):
    code = "CLOUD_CLEANUP_FAILED"
    exit_code = 8


SUBDOMAIN = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")


def validate_subdomain(subdomain: str) -> str:
    if not SUBDOMAIN.fullmatch(subdomain):
        raise ArtifactError(f"Invalid subdomain: {subdomain}")
    return subdomain


def migration_config() -> Config:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    return config


def version_root(path: Path) -> Path:
    """Immutable version snapshots live beside the registry database."""
    return path.parent / "versions"


@dataclass
class VersionCleanup:
    """Outcome of removing managed version copies after a deregistration commit."""
    removed: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    failed: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"removed": self.removed, "missing": self.missing, "failed": self.failed}


def migrate(path: Path) -> None:
    """Explicit setup/upgrade entry point. Never called by Registry or app startup."""
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(URL.create("sqlite", database=str(path)))
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.commit()
            config = migration_config()
            config.attributes["connection"] = connection
            config.attributes["versions_root"] = version_root(path.absolute())
            command.upgrade(config, "head")
    finally:
        engine.dispose()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Registry:
    def __init__(self, path: Path):
        self.path = path.absolute()

    @contextmanager
    def connect(self, *, write=False):
        # mode=rw/ro prevents accidental schema/file creation outside setup.
        connection = sqlite3.connect(self.path.as_uri() + ("?mode=rw" if write else "?mode=ro"), uri=True, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def check_schema(self) -> None:
        try:
            with self.connect() as db:
                rows = db.execute("SELECT version_num FROM alembic_version").fetchall()
                expected = ScriptDirectory.from_config(migration_config()).get_heads()
                if sorted(row[0] for row in rows) != sorted(expected):
                    raise SchemaError("Registry schema is incompatible; run battuta-artifact setup.")
        except sqlite3.Error as exc:
            raise SchemaError("Registry is not initialized; run battuta-artifact setup.") from exc

    @staticmethod
    def _find(db, slug):
        row = db.execute("SELECT * FROM artifacts WHERE slug=?", (slug,)).fetchone()
        if row is None:
            raise NotFound(f"Artifact not found: {slug}")
        return dict(row)

    @staticmethod
    def _expect(item, expected_revision):
        if expected_revision is not None and item["revision"] != expected_revision:
            raise Conflict("Artifact revision changed; inspect it before retrying.")

    def get(self, slug: str) -> dict:
        with self.connect() as db:
            # SELECT does not start a transaction in sqlite3's legacy mode.
            # Pin metadata, working source and serving version to one revision, even under WAL writers.
            db.execute("BEGIN")
            return self._snapshot(db, slug)

    @classmethod
    def _snapshot(cls, db, slug):
        item = cls._find(db, slug)
        item["files"] = dict(db.execute("SELECT public_path, media_type FROM artifact_files WHERE artifact_id=? ORDER BY public_path", (item["id"],)))
        item["gateways"] = json.loads(item["gateways"]) if item["gateways"] else []
        versions = db.execute("SELECT * FROM artifact_versions WHERE artifact_id=? ORDER BY version", (item["id"],)).fetchall()
        published = [row for row in versions if row["status"] == "published"]
        item["latest_version"] = versions[-1]["version"] if versions else None
        item["latest_origin_sha256"] = versions[-1]["origin_sha256"] if versions else None
        item["served_version"] = published[-1]["version"] if published else None
        item["serving"] = None
        if published:
            # Serving reads only the immutable snapshot of the highest published version.
            version = published[-1]
            files = dict(db.execute("SELECT public_path, media_type FROM artifact_version_files WHERE artifact_id=? AND version=? "
                                    "AND served=1 ORDER BY public_path", (item["id"], version["version"])))
            item["serving"] = {"root": version["directory"], "entry_path": version["entry_path"],
                               "format": version["format"], "files": files}
        return item

    @staticmethod
    def _previous_hashes(db, identifier) -> dict[str, tuple[str, Path]] | None:
        # Hashed files of the newest version, keyed by stored path; rows without a hash are copied, never linked.
        latest = db.execute("SELECT version, directory FROM artifact_versions WHERE artifact_id=? "
                            "ORDER BY version DESC LIMIT 1", (identifier,)).fetchone()
        if latest is None:
            return None
        rows = db.execute("SELECT public_path, sha256 FROM artifact_version_files WHERE artifact_id=? AND version=? "
                          "AND sha256 IS NOT NULL", (identifier, latest["version"])).fetchall()
        return {row["public_path"]: (row["sha256"], Path(latest["directory"]) / row["public_path"]) for row in rows}

    @staticmethod
    def _sync_status(db, identifier):
        db.execute("UPDATE artifacts SET status = CASE WHEN EXISTS (SELECT 1 FROM artifact_versions WHERE artifact_id=? "
                   "AND status='published') THEN 'published' ELSE 'draft' END WHERE id=?", (identifier, identifier))

    def _append_version(self, db, identifier, *, link_root, source_root: str, entry_path: str, format: str,
                        files: dict[str, str], version_paths: dict[str, str], status: str,
                        origin_sha256: str | None = None, source_files: dict[str, str] | None = None,
                        read_root: str | None = None) -> int:
        # source_files (source path -> stored path) are copied into the snapshot with served=0: stored, never served.
        # read_root, when given, is where the snapshot reads its files (an app build's copy); source_root stays the working folder.
        from .versions import snapshot

        version = db.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM artifact_versions WHERE artifact_id=?",
                             (identifier,)).fetchone()[0]
        public = {path: version_paths.get(path, path) for path in files}
        stored = dict(source_files or {})
        entry = version_paths.get(entry_path, entry_path)
        kind = db.execute("SELECT kind FROM artifacts WHERE id=?", (identifier,)).fetchone()[0]
        # Apps may take their entry from stored (unserved) source files; pages must serve their entry.
        allowed = set(public.values()) | (set(stored.values()) if kind == "app" else set())
        if entry not in allowed:
            # Checked before copying anything: a version without its entry must never exist on disk.
            raise sqlite3.IntegrityError(f"Entry is not one of the artifact files: {entry_path}")
        previous = self._previous_hashes(db, identifier)
        directory = version_root(self.path) / identifier / str(version)
        try:
            hashes = snapshot(directory, read_root or source_root, {**public, **stored}, link_root=link_root,
                              previous=previous)
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        now = _now()
        db.execute("""INSERT INTO artifact_versions (artifact_id, version, status, entry_path, format, directory,
                   origin_sha256, created_at, published_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                   (identifier, version, status, version_paths.get(entry_path, entry_path), format, str(directory),
                    origin_sha256, now, now if status == "published" else None))
        rows = [(identifier, version, public[path], media, hashes[public[path]], 1) for path, media in files.items()]
        rows += [(identifier, version, dst, "application/octet-stream", hashes[dst], 0) for dst in stored.values()]
        db.executemany("""INSERT INTO artifact_version_files (artifact_id, version, public_path, media_type, sha256, served)
                       VALUES (?, ?, ?, ?, ?, ?)""", rows)
        self._sync_status(db, identifier)
        return version

    @staticmethod
    def _working_rows(identifier, files: dict[str, str], entry_path: str, source_files: dict[str, str] | None,
                      kind: str) -> list[tuple]:
        # Stored source files are not working files (build would request them), except an app's entry,
        # which the deferred entry foreign key requires in the working source. An app's working source is its
        # entry alone: its build output is served from versions, never read from the working folder.
        if kind == "app":
            return [(identifier, entry_path, "application/json")]
        rows = dict(files)
        if entry_path in (source_files or {}):
            rows.setdefault(entry_path, "application/json")
        return [(identifier, path, media) for path, media in rows.items()]

    def list(self, *, published_only=False) -> list[dict]:
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM artifacts" +
                    (" WHERE status='published'" if published_only else "") + " ORDER BY updated_at DESC, slug")]

    def project_artifact(self, project: str, name: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT slug FROM artifacts WHERE project=? AND name=?", (project, name)).fetchone()
            if row is None:
                raise NotFound(f"Artifact not found in project {project}: {name}")
            return self.get(row["slug"])

    def register(self, *, slug: str, title: str, description: str, source_root: str,
                 entry_path: str, format: str, files: dict[str, str], status="draft", template=None,
                 project=None, name=None, version_paths: dict[str, str] | None = None,
                 origin_sha256: str | None = None, source_files: dict[str, str] | None = None,
                 kind: str = "static", gateways: list[str] | None = None, worker_name: str | None = None,
                 subdomain: str | None = None, is_public: bool = False) -> dict:
        """Create an artifact with its working source and its first version (draft or published).

        A subdomain makes the artifact public on it; a public artifact without a subdomain is refused.
        """
        from .files import allowed_link_root

        if subdomain is not None:
            validate_subdomain(subdomain)
        elif is_public:
            raise ArtifactError("A public artifact needs a subdomain.")
        now = _now()
        identifier = str(uuid4())
        with self.connect(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM artifacts WHERE slug=?", (slug,)).fetchone():
                raise Conflict(f"Slug already registered: {slug}")
            if project is not None and db.execute("SELECT 1 FROM artifacts WHERE project=? AND name=?", (project, name)).fetchone():
                raise Conflict(f"Artifact already exists in project {project}: {name}")
            if subdomain is not None and db.execute("SELECT 1 FROM artifacts WHERE subdomain=?", (subdomain,)).fetchone():
                raise Conflict(f"Subdomain already taken: {subdomain}")
            db.execute("""INSERT INTO artifacts
                       (id, slug, title, description, source_root, entry_path, format, revision, created_at, updated_at,
                        status, template, project, name, kind, gateways, worker_name, subdomain, is_public)
                       VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, 'draft', ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (identifier, slug, title, description, source_root, entry_path, format, now, now, template, project,
                        name, kind, json.dumps(gateways) if gateways else None, worker_name, subdomain,
                        int(subdomain is not None or is_public)))
            db.executemany("INSERT INTO artifact_files VALUES (?, ?, ?)", self._working_rows(identifier, files, entry_path, source_files, kind))
            self._append_version(db, identifier, link_root=allowed_link_root(project), source_root=source_root,
                                 entry_path=entry_path, format=format, files=files,
                                 version_paths=version_paths or {}, status=status, origin_sha256=origin_sha256,
                                 source_files=source_files)
            return self._snapshot(db, slug)

    @staticmethod
    def _set_visibility(db, item: dict, *, public: bool, subdomain: str | None) -> None:
        """Inside a write transaction: a subdomain another artifact holds raises and rolls the whole commit back."""
        next_public, next_subdomain = (1, subdomain or item["subdomain"]) if public else (0, None)
        if next_subdomain is not None and db.execute("SELECT 1 FROM artifacts WHERE subdomain=? AND id<>?",
                                                     (next_subdomain, item["id"])).fetchone():
            raise Conflict(f"Subdomain already taken: {next_subdomain}")
        if (next_public, next_subdomain) != (item["is_public"], item["subdomain"]):
            db.execute("UPDATE artifacts SET is_public=?, subdomain=?, revision=revision+1, updated_at=? WHERE id=?",
                       (next_public, next_subdomain, _now(), item["id"]))

    def set_public(self, slug: str, *, public: bool, subdomain: str | None = None, expected_revision=None) -> dict:
        """Make the artifact public on `subdomain` (kept when omitted) or private, which clears the subdomain."""
        if subdomain is not None:
            validate_subdomain(subdomain)
        with self.connect(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            item = self._find(db, slug)
            self._expect(item, expected_revision)
            self._set_visibility(db, item, public=public, subdomain=subdomain)
            return self._snapshot(db, slug)

    def version(self, slug: str, number: int) -> dict:
        """The served-shape snapshot of one version, published or not."""
        with self.connect() as db:
            db.execute("BEGIN")
            item = self._find(db, slug)
            row = db.execute("SELECT * FROM artifact_versions WHERE artifact_id=? AND version=?",
                             (item["id"], number)).fetchone()
            if row is None:
                raise NotFound(f"Version not found for {slug}: {number}")
            files = dict(db.execute("SELECT public_path, media_type FROM artifact_version_files WHERE artifact_id=? "
                                    "AND version=? AND served=1 ORDER BY public_path", (item["id"], number)))
            return {"root": row["directory"], "entry_path": row["entry_path"], "format": row["format"], "files": files}

    def public_artifacts(self) -> list[dict]:
        """Snapshots of public static pages that have a served version, ordered by slug. Apps are never shared."""
        with self.connect() as db:
            db.execute("BEGIN")
            slugs = [row["slug"] for row in db.execute("SELECT slug FROM artifacts WHERE is_public=1 AND kind='static' "
                                                       "ORDER BY slug")]
            snapshots = [self._snapshot(db, slug) for slug in slugs]
            return [item for item in snapshots if item["serving"] is not None]

    def add_version(self, slug: str, *, source_root: str, entry_path: str, format: str, files: dict[str, str],
                    status: str, version_paths: dict[str, str] | None = None, origin_sha256: str | None = None,
                    source_files: dict[str, str] | None = None, expected_revision=None,
                    snapshot_root: str | None = None) -> dict:
        """Append a new version from the given working source and set it as the working source.

        `snapshot_root`, when given, is the folder the version's files are read from (an app build's copy); the
        working source stays `source_root`.
        """
        from .files import allowed_link_root

        with self.connect(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            item = self._find(db, slug)
            self._expect(item, expected_revision)
            db.execute("DELETE FROM artifact_files WHERE artifact_id=?", (item["id"],))
            db.executemany("INSERT INTO artifact_files VALUES (?, ?, ?)", self._working_rows(item["id"], files, entry_path, source_files, item["kind"]))
            db.execute("UPDATE artifacts SET source_root=?, entry_path=?, format=? WHERE id=?",
                       (source_root, entry_path, format, item["id"]))
            self._append_version(db, item["id"], link_root=allowed_link_root(item["project"]), source_root=source_root,
                                 entry_path=entry_path, format=format, files=files,
                                 version_paths=version_paths or {}, status=status, origin_sha256=origin_sha256,
                                 source_files=source_files, read_root=snapshot_root)
            db.execute("UPDATE artifacts SET revision=revision+1, updated_at=? WHERE id=?", (_now(), item["id"]))
            return self._snapshot(db, slug)

    def discard_version(self, slug: str, version: int) -> None:
        """Remove the newest version when it is a draft: its rows and snapshot directory, in one transaction."""
        with self.connect(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            item = self._find(db, slug)
            row = db.execute("SELECT version, status, directory FROM artifact_versions WHERE artifact_id=? AND version=?",
                             (item["id"], version)).fetchone()
            if row is None:
                raise NotFound(f"Version not found for {slug}: {version}")
            newest = db.execute("SELECT MAX(version) FROM artifact_versions WHERE artifact_id=?", (item["id"],)).fetchone()[0]
            if row["status"] != "draft" or row["version"] != newest:
                raise Conflict(f"Only the newest draft version can be discarded: {slug} {version}")
            db.execute("DELETE FROM artifact_version_files WHERE artifact_id=? AND version=?", (item["id"], version))
            db.execute("DELETE FROM artifact_versions WHERE artifact_id=? AND version=?", (item["id"], version))
            # Removed before the commit: a failed removal rolls the rows back too.
            if Path(row["directory"]).exists():
                shutil.rmtree(row["directory"])
            self._sync_status(db, item["id"])
            db.execute("UPDATE artifacts SET revision=revision+1, updated_at=? WHERE id=?", (_now(), item["id"]))

    def publish(self, slug: str, *, expected_revision=None, public: bool | None = None,
                subdomain: str | None = None) -> dict:
        """Publish the newest version and, when `public` is given, its visibility in the same commit.

        Publishing an already published newest version changes nothing. A refused visibility change refuses the publish too.
        """
        if subdomain is not None:
            validate_subdomain(subdomain)
        with self.connect(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            item = self._find(db, slug)
            self._expect(item, expected_revision)
            latest = db.execute("SELECT version, status FROM artifact_versions WHERE artifact_id=? ORDER BY version DESC LIMIT 1",
                                (item["id"],)).fetchone()
            if latest is None:
                raise NotFound(f"Artifact has no versions: {slug}")
            if latest["status"] == "draft":
                db.execute("UPDATE artifact_versions SET status='published', published_at=? WHERE artifact_id=? AND version=?",
                           (_now(), item["id"], latest["version"]))
                self._sync_status(db, item["id"])
                db.execute("UPDATE artifacts SET revision=revision+1, updated_at=? WHERE id=?", (_now(), item["id"]))
            if public is not None:
                self._set_visibility(db, item, public=public, subdomain=subdomain)
            return self._snapshot(db, slug)

    def rollback(self, slug: str, *, to: int, expected_revision=None) -> dict:
        """Make `to` the served version: publish it if it is a draft and demote every published version above it."""
        with self.connect(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            item = self._find(db, slug)
            self._expect(item, expected_revision)
            target = db.execute("SELECT status FROM artifact_versions WHERE artifact_id=? AND version=?",
                                (item["id"], to)).fetchone()
            if target is None:
                raise NotFound(f"Version not found for {slug}: {to}")
            changed = False
            if target["status"] == "draft":
                db.execute("UPDATE artifact_versions SET status='published', published_at=? WHERE artifact_id=? AND version=?",
                           (_now(), item["id"], to))
                changed = True
            demoted = db.execute("UPDATE artifact_versions SET status='draft', published_at=NULL WHERE artifact_id=? "
                                 "AND version>? AND status='published'", (item["id"], to)).rowcount
            if changed or demoted:
                self._sync_status(db, item["id"])
                db.execute("UPDATE artifacts SET revision=revision+1, updated_at=? WHERE id=?", (_now(), item["id"]))
            return self._snapshot(db, slug)

    def update_metadata(self, slug: str, *, title=None, description=None, expected_revision=None) -> dict:
        with self.connect(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            item = self._find(db, slug)
            self._expect(item, expected_revision)
            db.execute("UPDATE artifacts SET title=?, description=?, revision=revision+1, updated_at=? WHERE id=?",
                       (title if title is not None else item["title"], description if description is not None else item["description"],
                        _now(), item["id"]))
        return self.get(slug)

    def replace_files(self, slug: str, *, source_root: str, entry_path: str, format: str,
                      files: dict[str, str], expected_revision=None) -> dict:
        """Change the working source only; served versions are unchanged until the next build."""
        with self.connect(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            item = self._find(db, slug)
            self._expect(item, expected_revision)
            db.execute("DELETE FROM artifact_files WHERE artifact_id=?", (item["id"],))
            db.executemany("INSERT INTO artifact_files VALUES (?, ?, ?)",
                           [(item["id"], path, media) for path, media in files.items()])
            db.execute("UPDATE artifacts SET source_root=?, entry_path=?, format=?, revision=revision+1, updated_at=? WHERE id=?",
                       (source_root, entry_path, format, _now(), item["id"]))
        return self.get(slug)

    def deregister(self, slug: str, *, expected_revision=None) -> VersionCleanup:
        with self.connect(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            item = self._find(db, slug)
            self._expect(item, expected_revision)
            recorded = self._recorded_directories(db, item["id"])
            db.execute("DELETE FROM artifacts WHERE id=?", (item["id"],))
        return self._remove_version_copies({item["id"]: recorded})

    @staticmethod
    def _project_rows(db, project: str, root: Path) -> list:
        """Artifacts owned by the project, or whose working source lies under its checkout."""
        root = root.resolve()
        selected = []
        for row in db.execute("SELECT id, slug, project, source_root, is_public, kind FROM artifacts ORDER BY slug").fetchall():
            source = Path(row["source_root"]).resolve()
            files = db.execute("SELECT public_path FROM artifact_files WHERE artifact_id=?", (row["id"],))
            if (row["project"] == project or source.is_relative_to(root)
                    or any((source / item["public_path"]).is_relative_to(root) for item in files)):
                selected.append(row)
        return selected

    def project_apps(self, project: str, root: Path) -> list[dict]:
        """Apps (private or public) the project owns, or whose working source lies under its checkout."""
        with self.connect() as db:
            slugs = [row["slug"] for row in self._project_rows(db, project, root) if row["kind"] == "app"]
        return [self.get(slug) for slug in slugs]

    def project_has_public(self, project: str, root: Path) -> bool:
        """Whether deregistering the project would withdraw a public artifact."""
        with self.connect() as db:
            return any(row["is_public"] for row in self._project_rows(db, project, root))

    def deregister_project(self, project: str, root: Path) -> "tuple[list[str], VersionCleanup]":
        with self.connect(write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            selected = self._project_rows(db, project, root)
            recorded = {row["id"]: self._recorded_directories(db, row["id"]) for row in selected}
            db.executemany("DELETE FROM artifacts WHERE id=?", [(row["id"],) for row in selected])
        return [row["slug"] for row in selected], self._remove_version_copies(recorded)

    @staticmethod
    def _recorded_directories(db, artifact_id: str) -> list[str]:
        return [row["directory"] for row in
                db.execute("SELECT directory FROM artifact_versions WHERE artifact_id=?", (artifact_id,))]

    def _remove_version_copies(self, recorded: "dict[str, list[str]]") -> VersionCleanup:
        """Best-effort removal after the deregistration commit; only paths under versions/<artifact_id>."""
        report = VersionCleanup()
        versions = version_root(self.path)
        for artifact_id, directories in recorded.items():
            scope = versions / artifact_id
            resolved_scope = None
            try:
                if scope.is_symlink():
                    raise OSError("version directory is a symlink; not followed")
                resolved_scope = scope.resolve(strict=True)
                if resolved_scope.parent != versions.resolve():
                    raise OSError("version directory is outside the versions root")
            except FileNotFoundError:
                report.missing.append(str(scope))
                resolved_scope = None
            except OSError as exc:
                report.failed.append({"path": str(scope), "error": str(exc)})
                continue
            candidates: dict[Path, None] = {}
            if resolved_scope is not None:
                try:
                    candidates.update(dict.fromkeys(sorted(scope.glob("*"))))
                except OSError as exc:
                    report.failed.append({"path": str(scope), "error": str(exc)})
            for directory in directories:
                path = Path(directory)
                try:
                    inside = (resolved_scope is not None and path.name not in ("", ".", "..")
                              and path.parent.resolve() == resolved_scope)
                except OSError:
                    inside = False
                if inside:
                    candidates.setdefault(scope / path.name)
                elif not path.exists() and not path.is_symlink():
                    report.missing.append(directory)
                else:
                    report.failed.append({"path": directory,
                                          "error": "recorded directory is outside its artifact's version directory; skipped"})
            for path in candidates:
                try:
                    if path.is_dir() and not path.is_symlink():
                        shutil.rmtree(path)
                    else:
                        path.unlink()  # links are removed, never followed; so are plain files
                    report.removed.append(str(path))
                except FileNotFoundError:
                    report.missing.append(str(path))
                except OSError as exc:
                    report.failed.append({"path": str(path), "error": str(exc)})
            if resolved_scope is not None:
                try:
                    scope.rmdir()
                except OSError:
                    pass  # not empty (failures kept) or already gone
        return report
