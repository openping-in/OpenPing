from fastapi import APIRouter, Depends, Query
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import get_session
from app.schemas.catalog import ConnectCatalog
from app.services import catalog as service

router = APIRouter(prefix="/catalog", tags=["catalog"])


@router.get("")
async def get_catalog(session: AsyncSession = Depends(get_session)):
    """The catalog linked to this WhatsApp account, or null."""
    return {"catalog": await service.get(session)}


@router.put("")
async def connect_catalog(body: ConnectCatalog, session: AsyncSession = Depends(get_session)):
    return {"catalog": await service.connect(session, body.catalog_id)}


@router.get("/products")
async def list_products(q: str = Query("", max_length=100), ids: list[str] | None = Query(None, max_length=100),
                        after: str | None = Query(None, max_length=1024), limit: int = Query(50, ge=1, le=100),
                        session: AsyncSession = Depends(get_session)):
    """A page of products by name, or the products with these IDs."""
    return await service.products(session, q=q.strip(), ids=ids, after=after, limit=limit)
