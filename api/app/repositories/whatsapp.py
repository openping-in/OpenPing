from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.whatsapp import WhatsAppConnection


class WhatsAppConnectionRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get(self, *, waba_id: str | None = None, phone_number_id: str | None = None) -> WhatsAppConnection | None:
        """The first connection, or the first with this number and/or WABA."""
        query = select(WhatsAppConnection).order_by(WhatsAppConnection.id)
        if waba_id:
            query = query.where(WhatsAppConnection.waba_id == waba_id)
        if phone_number_id:
            query = query.where(WhatsAppConnection.phone_number_id == phone_number_id)
        return (await self.session.exec(query)).first()

    async def numbers(self) -> list[str]:
        return list((await self.session.exec(select(WhatsAppConnection.phone_number_id))).all())

    async def save(self, connection: WhatsAppConnection) -> WhatsAppConnection:
        self.session.add(connection)
        await self.session.commit()
        await self.session.refresh(connection)
        return connection

    async def delete(self, connection: WhatsAppConnection) -> None:
        await self.session.delete(connection)
        await self.session.commit()
