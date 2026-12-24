"""Bring a database from before versions were tracked up to the last release without them."""

from alembic import op

from app.migrations.startup_sql import STATEMENTS

revision, down_revision = "0001", None


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)
