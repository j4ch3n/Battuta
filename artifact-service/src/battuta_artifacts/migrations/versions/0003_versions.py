"""Append-only versions: every existing artifact becomes version 1 with a copy of its current files."""

from alembic import context, op

from battuta_artifacts.files import allowed_link_root
from battuta_artifacts.versions import snapshot

revision = "0003_versions"
down_revision = "0002_publication_status"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE artifact_versions (
        artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
        version INTEGER NOT NULL CHECK (version > 0),
        status TEXT NOT NULL CHECK (status IN ('draft', 'published')),
        entry_path TEXT NOT NULL,
        format TEXT NOT NULL,
        directory TEXT NOT NULL,
        origin_sha256 TEXT,
        created_at TEXT NOT NULL,
        published_at TEXT,
        PRIMARY KEY (artifact_id, version))""")
    op.execute("""CREATE TABLE artifact_version_files (
        artifact_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        public_path TEXT NOT NULL,
        media_type TEXT NOT NULL,
        PRIMARY KEY (artifact_id, version, public_path),
        FOREIGN KEY (artifact_id, version) REFERENCES artifact_versions(artifact_id, version) ON DELETE CASCADE)""")
    bind = op.get_bind()
    versions = context.config.attributes["versions_root"]
    artifacts = bind.exec_driver_sql("SELECT id, project, source_root, entry_path, format, status, created_at, updated_at "
                                     "FROM artifacts").fetchall()
    for identifier, project, source_root, entry_path, file_format, status, created_at, updated_at in artifacts:
        files = bind.exec_driver_sql("SELECT public_path, media_type FROM artifact_files WHERE artifact_id=?",
                                     (identifier,)).fetchall()
        # Copy now: serving reads snapshots, so the live source files stop being the served content.
        snapshot(versions / identifier / "1", source_root, {path: path for path, _ in files},
                 link_root=allowed_link_root(project))
        bind.exec_driver_sql("INSERT INTO artifact_versions VALUES (?, 1, ?, ?, ?, ?, NULL, ?, ?)",
                             (identifier, status, entry_path, file_format, str(versions / identifier / "1"),
                              created_at, updated_at if status == "published" else None))
        if files:
            bind.exec_driver_sql("INSERT INTO artifact_version_files VALUES (?, 1, ?, ?)",
                                 [(identifier, path, media) for path, media in files])


def downgrade():
    raise RuntimeError("Destructive registry downgrades are not supported; restore a backup instead.")
