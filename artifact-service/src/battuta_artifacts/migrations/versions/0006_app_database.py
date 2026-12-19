"""App D1 databases: whether an app has one, and the ID of the database it is bound to."""

from alembic import op

revision = "0006_app_database"
down_revision = "0005_apps"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE artifacts ADD COLUMN has_database INTEGER NOT NULL DEFAULT 0 "
               "CHECK (has_database IN (0,1))")
    op.execute("ALTER TABLE artifacts ADD COLUMN d1_database_id TEXT")


def downgrade():
    raise RuntimeError("Destructive registry downgrades are not supported; restore a backup instead.")
