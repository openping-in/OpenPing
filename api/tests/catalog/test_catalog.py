"""The catalog service against a stand-in for Meta. Offline: python -m tests.catalog.test_catalog"""

import asyncio
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from app.core import whatsapp_client as whatsapp
from app.core import whatsapp_connection as connections
from app.models.whatsapp import WhatsAppConnection
from app.services import catalog

ACCOUNT = WhatsAppConnection(access_token="t", waba_id="w", phone_number_id="n", app_secret="s", webhook_verify_token="v")
SHOE = {"retailer_id": "shoe-1", "name": "Shoe", "price": "₹499.00", "currency": "INR", "image_url": "https://x.test/s.jpg"}


class Meta:
    """Answers Graph calls by (method, path) and records them."""

    def __init__(self, **replies):
        self.linked = [{"id": "77", "name": "Shop", "product_count": 1}]
        self.replies, self.calls = replies, []

    async def __call__(self, method, path, **options):
        self.calls.append((method, path, options))
        if path == "w/product_catalogs":
            if method == "POST":
                self.linked = [{"id": options["json"]["catalog_id"], "name": "New"}]
            return {"data": self.linked}
        reply = self.replies[path.split("/")[-1]]
        if isinstance(reply, Exception):
            raise reply
        return reply


async def with_meta(meta, call):
    connections._current.set(ACCOUNT)
    with patch.object(whatsapp.WhatsApp, "request", new=AsyncMock(side_effect=meta.__call__)), \
         patch.object(catalog, "active_scope", new=AsyncMock()):
        return await call


async def refused(meta, call, status):
    try:
        await with_meta(meta, call)
    except HTTPException as error:
        assert error.status_code == status, error
        return error.detail
    raise AssertionError("accepted")


async def reading():
    meta = Meta(products={"data": [SHOE], "paging": {"cursors": {"after": "c2"}, "next": "https://more"}})
    page = await with_meta(meta, catalog.products(None, q="sho"))
    assert page["next_cursor"] == "c2" and page["products"][0]["id"] == "shoe-1", page
    assert page["products"][0]["image_link"] == SHOE["image_url"] and page["products"][0]["brand"] == ""
    assert meta.calls[-1][1] == "77/products" and "i_contains" in meta.calls[-1][2]["params"]["filter"]
    # Meta sends a cursor on the last page too; only `next` says there is more.
    last = await with_meta(Meta(products={"data": [], "paging": {"cursors": {"after": "c2"}}}), catalog.products(None))
    assert last == {"products": [], "next_cursor": None}

    empty = Meta()
    empty.linked = []
    assert await with_meta(empty, catalog.get(None)) is None
    assert "Connect a catalog" in await refused(empty, catalog.products(None), 409)
    assert (await with_meta(empty, catalog.connect(None, "88888")))["id"] == "88888"

    denied = whatsapp.MetaApiError(403, {"error": {"code": 200, "message": "Permissions error"}})
    assert "catalog_management" in await refused(Meta(products=denied), catalog.products(None), 403)


async def main():
    await reading()
    print("catalog: all checks passed")


if __name__ == "__main__":
    asyncio.run(main())
