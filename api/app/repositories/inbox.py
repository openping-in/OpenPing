import json
from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_, text, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.contacts import Contact
from app.core.db import lock
from app.models.channels import WHATSAPP, ChannelAccount, ContactChannel
from app.models.inbox import Conversation, MediaAsset, Message
from app.models.templates import utcnow


class InboxRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def commit(self) -> None:
        await self.session.commit()

    async def flush(self) -> None:
        await self.session.flush()

    async def refresh(self, row) -> None:
        await self.session.refresh(row)

    def add(self, row) -> None:
        self.session.add(row)

    async def lock(self, *parts) -> None:
        await lock(self.session, *parts)

    # Conversations

    async def get_conversation(self, cid: str) -> Conversation | None:
        return await self.session.get(Conversation, cid)

    async def lock_conversation(self, cid: str, *, reload: bool = False) -> Conversation:
        """Row-locked for this transaction; reload overwrites what this session already holds."""
        query = select(Conversation).where(Conversation.id == cid).with_for_update(of=Conversation)
        if reload:
            query = query.execution_options(populate_existing=True)
        return (await self.session.exec(query)).one()

    async def last_inbound_at(self, number: str, phone: str) -> datetime | None:
        """When this contact last wrote to this WhatsApp number, from its inbox conversation."""
        return (await self.session.execute(
            select(func.max(Conversation.last_inbound_at))
            .join(ChannelAccount, ChannelAccount.id == Conversation.account_id)
            .join(ContactChannel, ContactChannel.id == Conversation.contact_channel_id)
            .where(ChannelAccount.channel == WHATSAPP, ChannelAccount.external_id == number,
                   ContactChannel.address == phone))).scalar_one_or_none()

    async def between(self, account_id: str, contact_channel_id: str) -> Conversation | None:
        return (await self.session.exec(select(Conversation).where(
            Conversation.account_id == account_id, Conversation.contact_channel_id == contact_channel_id))).first()

    async def find_visible(self, cid: str, account_ids: list[str], *, for_update: bool = False) -> Conversation | None:
        query = select(Conversation).where(Conversation.id == cid, Conversation.account_id.in_(account_ids))
        if for_update:
            query = query.with_for_update(of=Conversation).execution_options(populate_existing=True)
        return (await self.session.exec(query)).first()

    async def conversations_page(
        self, account_ids: list[str], q: str, unread: bool, after: tuple[datetime, str] | None, limit: int,
    ) -> list[Conversation]:
        """Newest activity first; limit + 1 rows so the caller can tell if there's another page."""
        query = select(Conversation).where(Conversation.account_id.in_(account_ids))
        if q:
            escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            query = query.join(ContactChannel, ContactChannel.id == Conversation.contact_channel_id)\
                .outerjoin(Contact, Contact.id == ContactChannel.contact_id).where(or_(*(
                    column.ilike(f"%{escaped}%", escape="\\") for column in (
                        Conversation.profile_name, ContactChannel.address, Contact.name, Contact.instagram_username))))
        if unread:
            query = query.where(Conversation.unread_count > 0)
        if after:
            when, cid = after
            query = query.where(or_(Conversation.last_activity_at < when,
                                    and_(Conversation.last_activity_at == when, Conversation.id < cid)))
        return list((await self.session.exec(
            query.order_by(Conversation.last_activity_at.desc(), Conversation.id.desc()).limit(limit + 1))).all())

    async def bump_revision(self, cid: str) -> int:
        # UPDATE obtains/holds the row lock and increments the database value even
        # if this Session loaded the conversation before another worker committed.
        return (await self.session.execute(update(Conversation).where(Conversation.id == cid)
            .values(revision=Conversation.revision + 1).returning(Conversation.revision))).scalar_one()

    async def notify(self, account_id: str) -> None:
        # PostgreSQL delivers NOTIFY only after commit, including changes made by other API workers.
        await self.session.execute(text("SELECT pg_notify('openping_inbox', :scope)"),
                                   {"scope": json.dumps({"account": account_id})})

    # Messages

    async def get_message(self, mid: str, *, for_update: bool = False) -> Message | None:
        query = select(Message).where(Message.id == mid)
        if for_update:
            query = query.with_for_update().execution_options(populate_existing=True)
        return (await self.session.exec(query)).first()

    async def find_message(
        self, account_id: str, provider_message_id: str | None, *,
        direction: str | None = None, conversation_id: str | None = None, shown: bool = False,
    ) -> Message | None:
        query = select(Message).where(Message.account_id == account_id, Message.provider_message_id == provider_message_id)
        if direction is not None:
            query = query.where(Message.direction == direction)
        if conversation_id is not None:
            query = query.where(Message.conversation_id == conversation_id)
        if shown:
            query = query.where(Message.seq.is_not(None))
        return (await self.session.exec(query)).first()

    async def messages_page(self, cid: str, before_seq: int | None, limit: int) -> list[Message]:
        """Newest first; limit + 1 rows so the caller can tell if there's more."""
        query = select(Message).where(Message.conversation_id == cid, Message.seq.is_not(None))
        if before_seq is not None:
            query = query.where(Message.seq < before_seq)
        return list((await self.session.exec(query.order_by(Message.seq.desc()).limit(limit + 1))).all())

    async def resent(self, ids: list[str]) -> set[str]:
        """Which of these messages a later reply was sent again from."""
        return set((await self.session.exec(select(Message.resend_of).where(Message.resend_of.in_(ids)))).all()) if ids else set()

    async def previews(self, ids: list[str]) -> dict[str, str]:
        return dict((await self.session.execute(select(Message.id, func.left(Message.text, 200)).where(
            Message.id.in_(ids), Message.expired == False))).all()) if ids else {}  # noqa: E712

    async def count_unread_after(self, cid: str, through: int) -> int:
        return (await self.session.exec(select(func.count()).select_from(Message).where(
            Message.conversation_id == cid, Message.direction == "IN", Message.seq > through))).one()

    async def latest_read_inbound(self, cid: str, read_seq: int) -> Message | None:
        return (await self.session.exec(select(Message).where(Message.conversation_id == cid,
            Message.direction == "IN", Message.expired == False,  # noqa: E712
            Message.seq <= read_seq, Message.provider_message_id.is_not(None)).order_by(Message.seq.desc()).limit(1))).first()

    async def latest_with(self, contact_id: str, account_ids: list[str]) -> Conversation | None:
        return (await self.session.exec(select(Conversation).join(
            ContactChannel, ContactChannel.id == Conversation.contact_channel_id).where(
            ContactChannel.contact_id == contact_id, Conversation.account_id.in_(account_ids))
            .order_by(Conversation.last_activity_at.desc().nulls_last()).limit(1))).first()

    async def sending(self, cid: str, body: str, kinds: set[str]) -> Message | None:
        """The oldest reply Meta hasn't answered yet that a copy with this text, or of these types, is of."""
        # Two files look alike, so one whose send got no answer is only matched for a while.
        same = and_(Message.type.in_(kinds), or_(Message.status == "IN_FLIGHT", and_(
            Message.status == "UNKNOWN", Message.status_event["at"].astext > (utcnow() - timedelta(minutes=10)).isoformat())))
        if body:
            same = or_(same, and_(Message.type.in_(["text", "buttons"]), Message.text == body, Message.status.in_(["IN_FLIGHT", "UNKNOWN"])))
        return (await self.session.exec(select(Message).where(
            Message.conversation_id == cid, Message.direction == "OUT", Message.provider_message_id.is_(None), same)
            # The one being sent now, before an older one that got no answer.
            .order_by(Message.status != "IN_FLIGHT", Message.seq).limit(1).with_for_update())).first()

    async def parts(self, account_id: str, provider_message_id: str) -> list[Message]:
        """A message and the rows its further attachments were stored as (`<id>#1`…)."""
        return list((await self.session.exec(select(Message).where(Message.account_id == account_id, or_(
            Message.provider_message_id == provider_message_id,
            Message.provider_message_id.startswith(provider_message_id + "#", autoescape=True))).order_by(Message.seq))).all())

    async def mark_seen(self, cid: str, through: int, statuses: list[str]) -> int:
        return (await self.session.execute(update(Message).where(
            Message.conversation_id == cid, Message.direction == "OUT", Message.seq <= through, Message.status.in_(statuses))
            .values(status="READ", status_event={"status": "read"}))).rowcount

    async def expire_message_assets(self, mid: str) -> None:
        """The cleanup deletes the file: an asset past its time."""
        await self.session.execute(update(MediaAsset).where(MediaAsset.message_id == mid, MediaAsset.state != "EXPIRED")
                                   .values(created_at=utcnow() - timedelta(days=5000)))

    async def expire_messages(self, limit: int) -> None:
        """Blank what is past the 13 months content is kept; the row stays, so the thread keeps its place."""
        await self.session.execute(text(
            "UPDATE messages SET expired = true, text = '', payload = NULL, status_event = NULL, reaction = NULL WHERE id IN ("
            "SELECT id FROM messages WHERE NOT expired AND created_at < now() - interval '13 months' LIMIT :limit FOR UPDATE SKIP LOCKED)"),
            {"limit": limit})

    # Media assets

    async def get_asset(self, asset_id: str) -> MediaAsset | None:
        return await self.session.get(MediaAsset, asset_id)

    async def lock_asset(self, asset_id: str) -> MediaAsset | None:
        return (await self.session.exec(select(MediaAsset).where(MediaAsset.id == asset_id).with_for_update())).first()

    async def claim_due_download(self) -> MediaAsset | None:
        return (await self.session.exec(select(MediaAsset).where(MediaAsset.state == "PENDING", MediaAsset.due_at <= utcnow())
            .order_by(MediaAsset.due_at).limit(1).with_for_update(skip_locked=True))).first()

    async def assets_for(self, account_id: str, message_ids: list[str], asset_ids: set[str]) -> list[MediaAsset]:
        return list((await self.session.exec(select(MediaAsset).where(
            MediaAsset.account_id == account_id,
            or_(MediaAsset.message_id.in_(message_ids), MediaAsset.id.in_(asset_ids))))).all())

    async def assets_to_expire(self, limit: int) -> list[MediaAsset]:
        """Past the 13-month TTL, or uploaded a day ago and never attached to a message. A campaign's
        file has no message but came from Meta (a provider ID), so it keeps the 13 months."""
        return list((await self.session.exec(select(MediaAsset).where(MediaAsset.state != "EXPIRED", or_(
            MediaAsset.created_at < text("now() - interval '13 months'"),
            and_(MediaAsset.message_id.is_(None), MediaAsset.provider_id.is_(None), MediaAsset.created_at < utcnow() - timedelta(days=1)),
        )).limit(limit))).all())

    # Broadcasts, read by table so inbox never imports the broadcasts module above it.

    async def broadcast(self, broadcast_id: str):
        """(owner_id, name, waba_id), or None."""
        return (await self.session.execute(text(
            "SELECT owner_id::text, name, waba_id FROM broadcasts WHERE id = :id"), {"id": broadcast_id})).first()

    async def recent_broadcasts(self, waba: str, number: str, limit: int) -> list:
        """(id, owner_id, name, header media ID, header filename, template header format, its sample link), newest first."""
        return list((await self.session.execute(text(
            "SELECT b.id::text, b.owner_id::text, b.name, b.variables->'header'->>'media_id', b.variables->'header'->>'filename', t.components->'header'->>'format', "
            "COALESCE(t.components->'header'->>'sample_url', t.components->'header'->>'example') "
            "FROM broadcasts b LEFT JOIN templates t ON t.id = b.template_id "
            "WHERE b.waba_id = :waba AND b.phone_number_id = :number "
            "ORDER BY b.created_at DESC, b.id DESC LIMIT :limit"), {"waba": waba, "number": number, "limit": limit})).all())

    async def add_asset_once(self, asset: MediaAsset) -> None:
        """Insert it unless a row with its id exists; two readers may race to add the same one."""
        from sqlalchemy.dialects.postgresql import insert
        await self.session.execute(insert(MediaAsset).values(**asset.model_dump()).on_conflict_do_nothing(index_elements=["id"]))
