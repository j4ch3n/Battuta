"""Artifact kinds and deployed Worker identity; unchanged version files are hard-linked and hash-tracked."""

from alembic import op

revision = "0005_apps"
down_revision = "0004_public"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE artifacts ADD COLUMN kind TEXT NOT NULL DEFAULT 'static' "
               "CHECK (kind IN ('static','private-app'))")
    op.execute("ALTER TABLE artifacts ADD COLUMN gateways TEXT")
    op.execute("ALTER TABLE artifacts ADD COLUMN worker_name TEXT")
    op.execute("ALTER TABLE artifact_versions ADD COLUMN worker_version_id TEXT")
    op.execute("ALTER TABLE artifact_versions ADD COLUMN deployed_at TEXT")
    op.execute("ALTER TABLE artifact_version_files ADD COLUMN sha256 TEXT")
    op.execute("ALTER TABLE artifact_version_files ADD COLUMN served INTEGER NOT NULL DEFAULT 1 "
               "CHECK (served IN (0,1))")


def downgrade():
    raise RuntimeError("Destructive registry downgrades are not supported; restore a backup instead.")
