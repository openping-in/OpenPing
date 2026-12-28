"""Flows on Instagram: a flow's channel and account, and pausing flows in one chat. contact_links is new,
so init_db makes it."""

from alembic import op

revision, down_revision = "0004", "0003"


def upgrade() -> None:
    # Every flow so far runs on WhatsApp.
    op.execute("ALTER TABLE flow_workflows ADD COLUMN IF NOT EXISTS channel VARCHAR NOT NULL DEFAULT 'whatsapp'")
    op.execute("ALTER TABLE flow_workflows ADD COLUMN IF NOT EXISTS account_id UUID")
    op.execute("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS flows_stopped_at TIMESTAMPTZ")
    op.execute("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS flows_paused_until TIMESTAMPTZ")
