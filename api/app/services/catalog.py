"""The WhatsApp account's product catalog. Meta holds it and OpenPing keeps no copy, so products
changed in Commerce Manager show here straight away."""

import asyncio
import re
from collections.abc import AsyncIterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import ValidationError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import whatsapp_client as whatsapp
from app.core.settings import settings
from app.core.whatsapp_connection import active_scope, configured
from app.schemas.catalog import ProductBody
from app.utils import upload_reader
from app.utils.image_convert import UPLOAD_LIMIT, to_whatsapp_image
from app.utils.inbox_media import LocalObjects
from app.utils.message_payload import required_variables

PRODUCT_FIELDS = "retailer_id,name,description,price,currency,image_url,url,availability,condition,brand,review_status"
# Meta takes up to 5,000 in one batch.
MAX_IMPORT = 5000
# Meta's own column names, so a file exported from Commerce Manager works as it is.
COLUMNS = {"id": "id", "title": "name", "name": "name", "description": "description", "price": "price", "currency": "currency",
           "image_link": "image_link", "link": "link", "availability": "availability", "condition": "condition", "brand": "brand"}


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


async def _picked(session: AsyncSession, ids: list[str]) -> tuple[dict, dict[str, dict]]:
    """The linked catalog, and these products by ID; refused if one isn't in it."""
    with _meta_errors():
        meta, catalog = await _open(session)
        page = await meta.list_catalog_products(catalog["id"], fields="retailer_id,name,price", limit=100,
                                                filter={"retailer_id": {"is_any": ids}}) if ids else {}
    found = {item.get("retailer_id"): item for item in page.get("data") or []}
    if missing := [i for i in ids if i not in found]:
        raise HTTPException(422, f"No longer in your catalog: {', '.join(missing[:5])}")
    return catalog, found


def _shown(ids: list[str], found: dict[str, dict]) -> list[dict]:
    return [{"name": found[i].get("name") or i, "price": found[i].get("price") or ""} for i in ids]


async def fill_products(session: AsyncSession, stored: dict | None, variables: dict | None) -> dict:
    """A template's variables with the catalog its products are in, once they are known to be there,
    and what the inbox shows for them."""
    variables = variables or {}
    if not required_variables(stored)["products"]:
        return variables
    ids = (variables.get("products") or {}).get("ids") or []
    catalog, found = await _picked(session, ids)
    return {**variables, "products": {"catalog_id": catalog["id"], "ids": ids, "shown": _shown(ids, found)}}


async def message(session: AsyncSession, ids: list[str], text: str) -> tuple[dict, dict]:
    """(WhatsApp's `interactive` for these products, what the thread shows)."""
    ids = list(dict.fromkeys(ids))
    catalog, found = await _picked(session, ids)
    text = text.strip() or f"Take a look at {'this product' if len(ids) == 1 else 'these products'}"
    interactive = {"type": "product", "body": {"text": text}, "action": {"catalog_id": catalog["id"], "product_retailer_id": ids[0]}}
    if len(ids) > 1:
        interactive = {"type": "product_list", "header": {"type": "text", "text": catalog["name"][:60]}, "body": {"text": text},
                       "action": {"catalog_id": catalog["id"], "sections": [
                           {"title": "Products", "product_items": [{"product_retailer_id": i} for i in ids]}]}}
    return interactive, {"text": text, "products": _shown(ids, found)}


def _product(item: dict) -> dict:
    return {"id": item.get("retailer_id") or "", "name": item.get("name") or "", "description": item.get("description") or "",
            "price": item.get("price") or "", "currency": item.get("currency") or "", "image_link": item.get("image_url") or "",
            "link": item.get("url") or "", "availability": item.get("availability") or "", "condition": item.get("condition") or "",
            "brand": item.get("brand") or "", "review_status": item.get("review_status") or ""}


async def save(session: AsyncSession, bodies: list[ProductBody]) -> dict:
    """Add products, or replace the ones whose ID is already in the catalog."""
    with _meta_errors():
        meta, catalog = await _open(session)
        return await _submit(meta, catalog, [{"method": "UPDATE", "data": _item(body, catalog["name"])} for body in bodies])


async def delete(session: AsyncSession, product_id: str) -> dict:
    with _meta_errors():
        meta, catalog = await _open(session)
        return await _submit(meta, catalog, [{"method": "DELETE", "data": {"id": product_id}}])


async def import_file(session: AsyncSession, chunks: AsyncIterator[bytes], file_name: str) -> dict:
    """Add or change every product in a CSV or Excel file. With a wrong row nothing is imported, so
    the fixed file can simply be sent again."""
    try:
        bodies = await read_file(chunks, file_name)
    except upload_reader.FileError as error:
        raise HTTPException(422, str(error)) from error
    return {**await save(session, bodies), "count": len(bodies)}


async def read_file(chunks: AsyncIterator[bytes], file_name: str) -> list[ProductBody]:
    header, bodies, seen, problems = None, [], set(), []
    async for row in upload_reader.rows(chunks, file_name):
        if header is None:
            header = [COLUMNS.get(re.sub(r"\W+", "_", cell.lower())) for cell in row]
            if missing := {"id", "name", "description", "price", "image_link", "link"} - set(header):
                raise upload_reader.FileError(f"The file has no column for: {', '.join(sorted(missing))}")
            continue
        cells = {name: cell for name, cell in zip(header, row) if name and cell}
        label = f"Product {cells['id']}" if "id" in cells else f"The product after {bodies[-1].id if bodies else 'the header'}"
        try:
            body = _from_cells(cells)
            if body.id in seen:
                raise ValueError("this ID is in the file twice")
        except ValidationError as error:
            first = error.errors()[0]
            problems.append(f"{label}: {first['loc'][0]}: {first['msg']}")
        except ValueError as error:
            problems.append(f"{label}: {error}")
        else:
            seen.add(body.id)
            bodies.append(body)
        if len(problems) == 5:
            break
        if len(bodies) > MAX_IMPORT:
            raise upload_reader.FileError(f"A file can hold up to {MAX_IMPORT:,} products. Split it into smaller ones.")
    if problems:
        raise upload_reader.FileError(f"Nothing was imported. Fix the file and try again. {'; '.join(problems)}")
    if not bodies:
        raise upload_reader.FileError("The file has no products")
    return bodies


def _from_cells(cells: dict) -> ProductBody:
    if "id" not in cells:
        raise ValueError("it has no ID")
    # "1,499.00 INR", or the number alone beside a currency column.
    number, _, currency = cells.pop("price", "").replace(",", "").partition(" ")
    if currency := currency.strip() or cells.get("currency", ""):
        cells["currency"] = currency.upper()
    else:
        raise ValueError("write the price with its currency, like 499 INR")
    for name in ("availability", "condition"):
        if name in cells:
            cells[name] = cells[name].lower().replace("_", " ")
    return ProductBody(**cells, price=number)


def _item(body: ProductBody, shop: str) -> dict:
    return {"id": body.id or uuid4().hex, "title": body.name, "description": body.description,
            "price": f"{body.price:f} {body.currency}", "image": [{"url": str(body.image_link)}], "link": str(body.link),
            "availability": body.availability, "condition": body.condition, "brand": body.brand or shop}  # Meta requires a brand


async def _submit(meta: whatsapp.WhatsApp, catalog: dict, requests: list[dict]) -> dict:
    """Meta checks the batch now and applies it a little later; `handle` asks progress() how it went."""
    answer = await meta.request("POST", f"{catalog['id']}/items_batch", timeout=60,
                                json={"item_type": "PRODUCT_ITEM", "allow_upsert": True, "requests": requests})
    problems = [f"{row.get('retailer_id')}: {error.get('message')}" if len(requests) > 1 else str(error.get("message"))
                for row in answer.get("validation_status") or [] for error in row.get("errors") or []]
    handles = answer.get("handles") or []
    if not handles:
        raise HTTPException(422, "; ".join(problems[:5]) or "Meta did not accept this")
    return {"handle": handles[0], "problems": problems[:20]}


async def progress(session: AsyncSession, handle: str) -> dict:
    with _meta_errors():
        meta, catalog = await _open(session)
        answer = await meta.request("GET", f"{catalog['id']}/check_batch_request_status",
                                    params={"handle": handle, "load_ids_of_invalid_requests": "true"})
    batch = (answer.get("data") or [{}])[0]
    problems = [str(error.get("message")) for error in batch.get("errors") or []]
    if not problems and batch.get("errors_total_count"):
        problems = [f"Meta refused {batch['errors_total_count']}: {', '.join(map(str, batch.get('ids_of_invalid_requests') or []))}"]
    return {"done": batch.get("status") == "finished", "problems": problems[:20]}


class CatalogImages(LocalObjects):
    """Product photos. Meta fetches them by link, so unlike other uploads anyone with the link may
    open one. ponytail: kept for good, as Meta fetches a photo again; clean up if disk use matters."""

    def __init__(self):
        # Inside the flow files' directory, which every install already keeps on a volume.
        self.root = Path(settings.flow_media_dir).resolve() / "catalog"
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)


async def save_image(file: UploadFile, base_url: str) -> dict:
    base = (settings.public_api_url or base_url).rstrip("/")
    if re.match(r"https?://(localhost|127\.|0\.0\.0\.0|\[::1\])", base):
        raise HTTPException(409, "Meta can't fetch photos from this server, as it has no public address. "
                                 "Set PUBLIC_API_URL, or paste an image link instead.")
    data = await file.read(UPLOAD_LIMIT + 1)
    if len(data) > UPLOAD_LIMIT:
        raise HTTPException(413, "Photos can be up to 25 MB")
    images, key = CatalogImages(), str(uuid4())
    original = images.root / f"{key}.upload"
    kept = original
    try:
        original.write_bytes(data)
        kept, *_ = await asyncio.to_thread(to_whatsapp_image, original, file.filename or "photo")
        images.commit(kept, key)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    finally:
        original.unlink(missing_ok=True)
        kept.unlink(missing_ok=True)
    return {"image_link": f"{base}/catalog/images/{key}"}


def image(image_id: str) -> FileResponse:
    path = CatalogImages().path(image_id)
    if not path.is_file():
        raise HTTPException(404, "Photo not found")
    with path.open("rb") as file:
        mime = "image/png" if file.read(4) == b"\x89PNG" else "image/jpeg"
    return FileResponse(path, media_type=mime, headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox",
                                                        "Cache-Control": "public, max-age=31536000, immutable"})
