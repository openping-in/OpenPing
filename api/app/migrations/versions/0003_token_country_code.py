"""The dialing code an API token adds to numbers written without one."""

from alembic import op

revision, down_revision = "0003", "0002"


def upgrade() -> None:
    # May be there already: a release without versions added it at startup.
    op.execute("ALTER TABLE api_tokens ADD COLUMN IF NOT EXISTS country_code VARCHAR")
