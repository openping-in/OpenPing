"""Our accounts and the customers' addresses, shared by every channel."""

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.channels import WHATSAPP, ChannelAccount, ContactChannel, WhatsAppAccount
from app.models.templates import utcnow
from app.models.whatsapp import WhatsAppConnection
from app.plugins import hooks


class ChannelRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def visible(self) -> list[ChannelAccount]:
        """The accounts the caller may see, disconnected ones included: their chats stay readable."""
        return list((await self.session.exec(select(ChannelAccount).where(ChannelAccount.org_id == hooks.current_org())
                                             .order_by(ChannelAccount.created_at, ChannelAccount.id))).all())

    async def get(self, account_id: str) -> ChannelAccount | None:
        return (await self.session.exec(select(ChannelAccount).where(ChannelAccount.id == account_id))).first()

    async def find(self, channel: str, external_id: str) -> ChannelAccount | None:
        return (await self.session.exec(select(ChannelAccount).where(
            ChannelAccount.channel == channel, ChannelAccount.external_id == external_id))).first()

    async def owner(self, channel: str, external_id: str) -> str | None:
        """The organization with this account, whoever asks: raw SQL, so no plugin's filter applies."""
        return (await self.session.execute(text(
            "SELECT org_id::text FROM channel_accounts WHERE channel = :c AND external_id = :e"), {"c": channel, "e": external_id})).scalar()

    async def ensure(self, channel: str, external_id: str, org_id: str, **values) -> ChannelAccount:
        """This account's row, made or updated with `values`. Uncommitted."""
        account_id = await self._save(channel, external_id, org_id, values)
        return await self._fresh(account_id)

    async def _save(self, channel: str, external_id: str, org_id: str, values: dict) -> str:
        made = {"channel": channel, "external_id": external_id, "org_id": org_id, **values, "updated_at": utcnow()}
        return str((await self.session.execute(insert(ChannelAccount).values(**made, created_at=utcnow()).on_conflict_do_update(
            index_elements=["channel", "external_id"], set_=made).returning(ChannelAccount.__table__.c.id))).scalar_one())

    async def _fresh(self, account_id: str) -> ChannelAccount:
        return (await self.session.exec(select(ChannelAccount).where(ChannelAccount.id == account_id)
                                        .execution_options(populate_existing=True))).one()

    async def whatsapp(self, waba_id: str, phone_number_id: str, **values) -> ChannelAccount:
        """A WhatsApp number's account, made on first use: an environment connection is never saved."""
        account = await self.find(WHATSAPP, phone_number_id)
        if account is None and not values:
            # Whoever connected the number is who its new contacts are recorded under.
            connection = (await self.session.exec(select(WhatsAppConnection).where(
                WhatsAppConnection.phone_number_id == phone_number_id))).first()
            if connection:
                values = {"connected_by": connection.connected_by, "name": connection.display_phone_number}
        if account is None or values or account.whatsapp is None or account.whatsapp.waba_id != waba_id:
            # Both rows before it is read: a plugin may let the caller see only some WABAs' accounts.
            account_id = await self._save(WHATSAPP, phone_number_id, await hooks.org_of_waba(self.session, waba_id), values)
            await self.session.execute(insert(WhatsAppAccount).values(account_id=account_id, waba_id=waba_id)
                                       .on_conflict_do_update(index_elements=["account_id"], set_={"waba_id": waba_id}))
            account = await self._fresh(account_id)
        return account

    async def wabas(self, org_id: str) -> list[str]:
        return list((await self.session.exec(select(WhatsAppAccount.waba_id).distinct().join(
            ChannelAccount, ChannelAccount.id == WhatsAppAccount.account_id).where(ChannelAccount.org_id == org_id))).all())

    async def connected_ids(self, channel: str) -> set[str]:
        return set((await self.session.exec(select(ChannelAccount.id).where(
            ChannelAccount.channel == channel, ChannelAccount.status == "active"))).all())

    async def disconnected(self, channel: str, external_ids: list[str]) -> None:
        await self.session.execute(text(
            "UPDATE channel_accounts SET status = 'disconnected', updated_at = now() "
            "WHERE channel = :channel AND external_id = ANY(:ids)"), {"channel": channel, "ids": external_ids})

    async def find_address(self, org_id: str, channel: str, address: str, account_id: str | None) -> ContactChannel | None:
        return (await self.session.exec(select(ContactChannel).where(
            ContactChannel.org_id == org_id, ContactChannel.channel == channel, ContactChannel.address == address,
            ContactChannel.account_id.is_not_distinct_from(account_id)))).first()
