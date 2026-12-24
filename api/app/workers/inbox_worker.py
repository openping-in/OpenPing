"""Background work: PENDING media downloads, cleanup, and a nudge for replies still waiting in
Redis. Replies themselves are sent by the number's RabbitMQ consumer (see inbox/sender.py)."""
import asyncio
from datetime import timedelta
import logging

from instagram_sdk import Instagram, InstagramError
from sqlalchemy import or_
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import engine
from app.core.settings import settings
from app.core import inbox_pending as pending
from app.core import queue as send_queue
from app.models.channels import INSTAGRAM, ChannelAccount, InstagramConnection
from app.repositories.channels import ChannelRepository
from app.repositories.inbox import InboxRepository
from app.services.inbox import active_scope, changed, settle_sent
from app.core.whatsapp_connection import connected_numbers
from app.models.templates import utcnow
from app.core import whatsapp_client as whatsapp

logger = logging.getLogger(__name__)


async def nudge_replies():
    """Replies whose RabbitMQ job was lost (broker down when sent) still go out: publish again."""
    if not settings.inbox_replies_enabled:
        return
    async with AsyncSession(engine) as session:
        numbers = await connected_numbers(session) \
            | (await ChannelRepository(session).connected_ids(INSTAGRAM) if settings.instagram_enabled else set())
    for number in numbers:
        if await pending.waiting(number):
            await send_queue.publish_replies(number)


async def download_due():
    """Claim one due incoming download. The claim pushes due_at out five minutes, so a worker
    that dies mid-download leaves it for another to pick up."""
    from app.utils.inbox_media import retrieve
    async with AsyncSession(engine, expire_on_commit=False) as session:
        repo = InboxRepository(session)
        asset = await repo.claim_due_download()
        if not asset:
            return False
        asset.attempts += 1
        asset.due_at = utcnow() + timedelta(minutes=5)
        repo.add(asset)
        await repo.commit()
    try:
        values, retry = await retrieve(asset), False
    except asyncio.CancelledError:
        raise
    except Exception as error:
        permanent = isinstance(error, ValueError) or (isinstance(error, whatsapp.MetaApiError) and not error.retryable)
        retry = not permanent and asset.attempts < 10
        logger.warning("Download of asset %s failed (%s), retry=%s", asset.id, type(error).__name__, retry)
        values = {"due_at": utcnow() + timedelta(seconds=min(300, 2 ** asset.attempts))} if retry else {"state": "FAILED"}
    async with AsyncSession(engine) as session:
        repo = InboxRepository(session)
        asset = await repo.lock_asset(asset.id)
        if asset.state != "PENDING":
            return True
        for name, value in values.items():
            setattr(asset, name, value)
        repo.add(asset)
        if asset.message_id and not retry:
            message = await repo.get_message(asset.message_id)
            await changed(session, await repo.lock_conversation(message.conversation_id))
        await repo.commit()
    return True


async def acknowledge_read(cid):
    """Blue ticks for the newest message the team has read. Best effort: a failure is only logged."""
    try:
        async with AsyncSession(engine) as session:
            repo = InboxRepository(session)
            c = await repo.get_conversation(cid)
            if not c or c.phone_number_id is None:
                return
            waba, number, connection = await active_scope(session, phone_number_id=c.phone_number_id)
            if (c.waba_id, c.phone_number_id) != (waba, number):
                return
            message = await repo.latest_read_inbound(c.id, c.read_seq)
            if message and message.created_at > utcnow() - timedelta(days=30):
                await whatsapp.mark_message_read(message.provider_message_id, phone_number_id=c.phone_number_id, access_token=connection.access_token)
    except Exception as error:
        logger.warning("Read acknowledgement for conversation %s failed (%s)", cid, type(error).__name__)


# ponytail: past the longest a flow send can take (3 attempts of up to 5 minutes, see
# SESSION_SEND_OPTIONS); raise it if those limits grow.
ABANDONED_AFTER = timedelta(minutes=30)


async def settle_abandoned_flows():
    """Flow messages whose send never reported back (the worker died, the attempt timed out, or the
    run was stopped between retries) show UNKNOWN instead of a pending clock forever."""
    for mid in await pending.flows_queued_before(utcnow() - ABANDONED_AFTER):
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await settle_sent(session, mid, "UNKNOWN", error="The send never finished; WhatsApp may or may not have it.")


async def cleanup():
    """Bounded cleanup; tombstones and unresolved receipts survive expiry."""
    from app.utils.inbox_media import LocalObjects
    async with AsyncSession(engine) as session:
        repo = InboxRepository(session)
        await repo.expire_messages(200)
        for asset in await repo.assets_to_expire(100):
            LocalObjects().path(asset.object_key).unlink(missing_ok=True)
            asset.state = "EXPIRED"
            repo.add(asset)
        await repo.commit()
        # Object upload precedes metadata commit; reclaim interrupted uploads too.
        from itertools import islice
        from datetime import datetime, timezone
        objects = LocalObjects()
        for path in islice(objects.root.iterdir(), 500):
            if not path.is_file() or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc) > utcnow() - timedelta(days=1):
                continue
            asset = await repo.get_asset(path.name)
            if asset is None:
                path.unlink(missing_ok=True)


# Meta's tokens last 60 days, and one can be renewed once it is a day old.
RENEW_BEFORE = timedelta(days=30)


async def refresh_instagram_tokens():
    """Renew Instagram tokens well before they expire. One Meta no longer accepts needs its owner."""
    now = utcnow()
    async with AsyncSession(engine) as session:
        due = (await session.exec(select(InstagramConnection.account_id).where(
            or_(InstagramConnection.token_expires_at.is_(None), InstagramConnection.token_expires_at < now + RENEW_BEFORE),
            InstagramConnection.updated_at < now - timedelta(days=1)))).all()
    for account_id in due:
        async with AsyncSession(engine) as session:
            connection = (await session.exec(select(InstagramConnection).where(InstagramConnection.account_id == account_id)
                                             .with_for_update(skip_locked=True))).first()
            if connection is None or connection.updated_at >= now - timedelta(days=1):
                continue
            try:
                renewed = await Instagram(connection.access_token).refresh_token()
                connection.access_token = renewed["access_token"]
                connection.token_expires_at = now + timedelta(seconds=int(renewed.get("expires_in") or 0) or 60 * 86400)
            except InstagramError as error:
                logger.warning("Instagram token of account %s not renewed: %s", account_id, error.message)
                if error.token_expired or (connection.token_expires_at and connection.token_expires_at <= now):
                    account = await session.get(ChannelAccount, account_id)
                    account.status = "reconnect"
                    session.add(account)
            connection.updated_at = now  # tried today, whatever came of it
            session.add(connection)
            await session.commit()


async def loop(work, enabled=lambda: True):
    while True:
        if not enabled():
            await asyncio.sleep(1)
            continue
        try:
            worked = await work()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Inbox scheduler unavailable")
            worked = False
        await asyncio.sleep(0.05 if worked else 0.5)


async def maintenance():
    while True:
        try:
            await cleanup()
            await nudge_replies()
            await settle_abandoned_flows()
            if settings.instagram_enabled:
                await refresh_instagram_tokens()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Inbox cleanup failed")
        await asyncio.sleep(60)


async def run_forever():
    async with asyncio.TaskGroup() as tasks:
        for _ in range(2):
            tasks.create_task(loop(download_due, lambda: settings.inbox_media_enabled))
        tasks.create_task(maintenance())
