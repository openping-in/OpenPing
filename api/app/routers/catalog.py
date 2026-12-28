from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import get_session
from app.models.ids import Id
from app.schemas.catalog import ConnectCatalog, ProductBody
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


@router.post("/products", status_code=202)
async def save_product(body: ProductBody, session: AsyncSession = Depends(get_session)):
    """Add a product, or change the one with this ID. Meta applies it a little later: see /catalog/progress."""
    return await service.save(session, [body])


# The file is the raw request body, as for contacts.
@router.post("/products/import", status_code=202)
async def import_products(request: Request, file_name: str = Query(min_length=1, max_length=255),
                          session: AsyncSession = Depends(get_session)):
    return await service.import_file(session, request.stream(), file_name)


# The ID is a query value, not part of the path: a shop's own IDs may hold slashes.
@router.delete("/products", status_code=202)
async def delete_product(id: str = Query(min_length=1, max_length=100), session: AsyncSession = Depends(get_session)):
    return await service.delete(session, id)


@router.get("/progress")
async def catalog_progress(handle: str = Query(min_length=1, max_length=1024), session: AsyncSession = Depends(get_session)):
    return await service.progress(session, handle)


@router.post("/images", status_code=201)
async def upload_catalog_image(request: Request, file: UploadFile = File()):
    return await service.save_image(file, str(request.base_url))


@router.get("/images/{image_id}")
async def catalog_image(image_id: Id):
    """Open to everyone: Meta fetches product photos from here."""
    return service.image(image_id)
