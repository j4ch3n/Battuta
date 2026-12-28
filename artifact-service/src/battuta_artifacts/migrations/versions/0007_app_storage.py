"""App file storage: whether an app has opted in to a per-app R2 bucket."""

from alembic import op

revision = "0007_app_storage"
down_revision = "0006_app_database"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE artifacts ADD COLUMN has_storage INTEGER NOT NULL DEFAULT 0 "
               "CHECK (has_storage IN (0,1))")


def downgrade():
    raise RuntimeError("Destructive registry downgrades are not supported; restore a backup instead.")
