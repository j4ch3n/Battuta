"""Public flag and subdomain: private by default, and subdomains are unique when set."""

from alembic import op

revision = "0004_public"
down_revision = "0003_versions"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE artifacts ADD COLUMN is_public INTEGER NOT NULL DEFAULT 0 CHECK (is_public IN (0,1))")
    op.execute("ALTER TABLE artifacts ADD COLUMN subdomain TEXT")
    op.execute("CREATE UNIQUE INDEX artifact_subdomain ON artifacts(subdomain) WHERE subdomain IS NOT NULL")


def downgrade():
    raise RuntimeError("Destructive registry downgrades are not supported; restore a backup instead.")
