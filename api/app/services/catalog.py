"""The WhatsApp account's product catalog. Meta holds it and OpenPing keeps no copy, so products
changed in Commerce Manager show here straight away."""

from contextlib import contextmanager

from fastapi import HTTPException
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import whatsapp_client as whatsapp
from app.core.whatsapp_connection import active_scope, configured

PRODUCT_FIELDS = "retailer_id,name,description,price,currency,image_url,url,availability,condition,brand,review_status"


@contextmanager
def _meta_errors():
    try:
        yield
    except whatsapp.MetaApiError as error:
        if error.code == 10 or 200 <= (error.code or 0) < 300:
            raise HTTPException(403, "Meta refused this. Your WhatsApp access token needs the catalog_management "
                                     "permission, and access to the catalog in Business settings.") from error
        raise HTTPException(400 if error.code else 502, error.message) from error


async def _account(session: AsyncSession) -> whatsapp.WhatsApp:
    await active_scope(session)
    if not configured():
        raise HTTPException(409, "Connect WhatsApp first")
    return whatsapp.connect()


async def _linked(meta: whatsapp.WhatsApp) -> dict | None:
    # Meta allows one catalog per WhatsApp account.
    found = (await meta.get_product_catalogs(fields="id,name,product_count")).get("data") or []
    return found[0] if found else None


async def _open(session: AsyncSession) -> tuple[whatsapp.WhatsApp, dict]:
    """The client and its linked catalog. The catalog's ID never comes from the browser: one access
    token can reach catalogs of other WhatsApp accounts."""
    meta = await _account(session)
    catalog = await _linked(meta)
    if catalog is None:
        raise HTTPException(409, "Connect a catalog first")
    return meta, catalog


async def get(session: AsyncSession) -> dict | None:
    with _meta_errors():
        return await _linked(await _account(session))


async def connect(session: AsyncSession, catalog_id: str) -> dict | None:
    with _meta_errors():
        meta = await _account(session)
        await meta.connect_product_catalog(catalog_id)
        return await _linked(meta)


async def products(session: AsyncSession, *, q: str = "", ids: list[str] | None = None,
                   after: str | None = None, limit: int = 50) -> dict:
    where = {"retailer_id": {"is_any": ids}} if ids else {"name": {"i_contains": q}} if q else None
    with _meta_errors():
        meta, catalog = await _open(session)
        page = await meta.list_catalog_products(catalog["id"], fields=PRODUCT_FIELDS, limit=limit, after=after, filter=where)
    paging = page.get("paging") or {}
    return {"products": [_product(item) for item in page.get("data") or []],
            "next_cursor": (paging.get("cursors") or {}).get("after") if paging.get("next") else None}


def _product(item: dict) -> dict:
    return {"id": item.get("retailer_id") or "", "name": item.get("name") or "", "description": item.get("description") or "",
            "price": item.get("price") or "", "currency": item.get("currency") or "", "image_link": item.get("image_url") or "",
            "link": item.get("url") or "", "availability": item.get("availability") or "", "condition": item.get("condition") or "",
            "brand": item.get("brand") or "", "review_status": item.get("review_status") or ""}
