import hashlib
import json
import logging
from collections.abc import AsyncGenerator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.security import decrypt_secret, encrypt_secret, needs_encrypting
from app.core.settings import settings
from app import plugins

logger = logging.getLogger(__name__)

engine = create_async_engine(settings.database_url, echo=False)


def load_models() -> None:
    """Register every table with SQLModel.metadata. Needed before create_all, and in any process
    that inserts rows, so foreign keys to tables it never imports (users) resolve."""
    from app.models import api_tokens as api_tokens_model  # noqa: F401
    from app.models import broadcasts as broadcasts_model  # noqa: F401
    from app.models import contacts as contacts_model  # noqa: F401
    from app.models import flows as flow_workflow_model  # noqa: F401
    from app.models import sessions as sessions_model  # noqa: F401
    from app.models import templates as templates_model  # noqa: F401
    from app.models import uploads as uploads_model  # noqa: F401
    from app.models import users as model  # noqa: F401
    from app.models import whatsapp as whatsapp_model  # noqa: F401

    from app.models import inbox as inbox_model  # noqa: F401
    plugins.setup()  # and the plugins' tables and columns


async def _encrypt_stored_credentials(conn) -> None:
    """Encrypts rows saved as plain text or with an earlier key. Reading every row stops a wrong
    key here, at startup, instead of on the first send."""
    if settings.credentials_key_is_public:
        logger.warning("CREDENTIALS_ENCRYPTION_KEY is not set or is the public default, so it does not protect "
                       "stored WhatsApp credentials. Set your own; stored credentials move to it at the next start.")
    # Locked, so a token saved meanwhile isn't overwritten with the one read here.
    rows = (await conn.execute(text("SELECT id, access_token, app_secret FROM whatsapp_connections FOR UPDATE"))).all()
    for row_id, *stored in rows:
        plain = [decrypt_secret(value) for value in stored]
        if any(map(needs_encrypting, stored)):
            token, secret = map(encrypt_secret, plain)
            await conn.execute(text("UPDATE whatsapp_connections SET access_token = :token, app_secret = :secret WHERE id = :id"),
                               {"token": token, "secret": secret, "id": row_id})


def migrate(conn) -> None:
    """Bring the database to this version: missing tables, then the revisions it hasn't had."""
    from alembic import command
    from alembic.config import Config

    from app.migrations.startup_sql import CONTACT_WABAS, STATEMENTS

    config = Config()
    config.set_main_option("script_location", "app:migrations")
    config.attributes["connection"] = conn
    new = conn.scalar(text("SELECT to_regclass('users') IS NULL"))
    SQLModel.metadata.create_all(conn)
    if new:
        for statement in STATEMENTS:
            if statement not in CONTACT_WABAS:
                conn.execute(text(statement))
        command.stamp(config, "head")
    else:
        command.upgrade(config, "head")


async def init_db() -> None:
    load_models()
    async with engine.begin() as conn:
        # Serialize create_all across processes; its existence check races.
        await conn.execute(text("SELECT pg_advisory_xact_lock(711946205)"))
        # IDs became UUIDs with no migration: a database from before can't be upgraded in place.
        if await conn.scalar(text("SELECT data_type FROM information_schema.columns "
                                  "WHERE table_name = 'users' AND column_name = 'id'")) == "integer":
            raise RuntimeError("This database has integer IDs; IDs are UUIDs now. Recreate it (and ClickHouse's tables).")
        await conn.run_sync(migrate)
        for statement in plugins.hooks.migrations:
            await conn.execute(text(statement))
        await _encrypt_stored_credentials(conn)


async def lock(session: AsyncSession, *parts) -> None:
    # Transaction-scoped cross-process lock. Fixed digest, never Python hash().
    key = int.from_bytes(hashlib.sha256(json.dumps(parts).encode()).digest()[:8], "big", signed=True)
    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSession(engine) as session:
        yield session
