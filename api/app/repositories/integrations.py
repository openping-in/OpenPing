from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.integrations import IntegrationConnection


class IntegrationRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def list(self) -> list[IntegrationConnection]:
        return list((await self.session.exec(select(IntegrationConnection).order_by(IntegrationConnection.id))).all())

    async def get(self, connection_id: str) -> IntegrationConnection | None:
        return await self.session.get(IntegrationConnection, connection_id)

    async def account_in_use(self, account_id: str) -> bool:
        query = select(IntegrationConnection.id).where(IntegrationConnection.account_id == account_id).limit(1)
        return (await self.session.exec(query)).first() is not None

    async def add(self, connection: IntegrationConnection) -> None:
        self.session.add(connection)
        await self.session.commit()

    async def delete(self, connection: IntegrationConnection) -> None:
        await self.session.delete(connection)
        await self.session.commit()
