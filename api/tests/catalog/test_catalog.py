"""The catalog service against a stand-in for Meta. Offline: python -m tests.catalog.test_catalog"""

import asyncio
import io
import tempfile
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException, UploadFile
from PIL import Image
from pydantic import ValidationError

from app.core import whatsapp_client as whatsapp
from app.core import whatsapp_connection as connections
from app.core.settings import settings
from app.models.whatsapp import WhatsAppConnection
from app.schemas.catalog import ProductBody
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


async def messages():
    cap = {"retailer_id": "cap", "name": "Cap", "price": "₹99.00"}
    meta = Meta(products={"data": [cap, SHOE]})
    one, shown = await with_meta(meta, catalog.message(None, ["shoe-1"], "  For you "))
    assert one == {"type": "product", "body": {"text": "For you"}, "action": {"catalog_id": "77", "product_retailer_id": "shoe-1"}}
    assert shown == {"text": "For you", "products": [{"name": "Shoe", "price": "₹499.00"}]}
    many, shown = await with_meta(meta, catalog.message(None, ["shoe-1", "cap", "cap"], ""))
    assert many["type"] == "product_list" and many["header"]["text"] == "Shop" and many["body"]["text"], many
    assert many["action"]["sections"][0]["product_items"] == [{"product_retailer_id": "shoe-1"}, {"product_retailer_id": "cap"}]
    assert "gone" in await refused(meta, catalog.message(None, ["cap", "gone"], ""), 422)

    # A template's products are checked, and get the account's own catalog.
    asked = {"body": {"1": "Hi"}, "products": {"ids": ["cap"]}}
    assert await with_meta(meta, catalog.fill_products(None, {"type": "MPM"}, asked)) == {
        **asked, "products": {"catalog_id": "77", "ids": ["cap"], "shown": [{"name": "Cap", "price": "₹99.00"}]}}
    assert "gone" in await refused(meta, catalog.fill_products(None, {"type": "SPM"}, {"products": {"ids": ["gone"]}}), 422)
    calls = len(meta.calls)
    assert await with_meta(meta, catalog.fill_products(None, {"type": "STANDARD"}, {"body": {}})) == {"body": {}} and len(meta.calls) == calls


def product(**changes):
    return ProductBody(**{"name": " Shoe ", "description": "Red", "price": "1499.50", "currency": "INR",
                          "image_link": "https://x.test/s.jpg", "link": "https://x.test/shoe", **changes})


async def writing():
    meta = Meta(items_batch={"handles": ["h1"], "validation_status": []})
    assert await with_meta(meta, catalog.save(None, [product(), product(id="a/1", price="1E+3", brand="Bata")])) == {"handle": "h1", "problems": []}
    body = meta.calls[-1][2]["json"]
    new, old = (r["data"] for r in body["requests"])
    assert body["item_type"] == "PRODUCT_ITEM" and {r["method"] for r in body["requests"]} == {"UPDATE"}
    assert new["id"] and new["title"] == "Shoe" and new["price"] == "1499.50 INR" and new["image"] == [{"url": "https://x.test/s.jpg"}], new
    assert new["brand"] == "Shop", "Meta requires a brand, so the catalog's name stands in"
    assert (old["id"], old["price"], old["brand"]) == ("a/1", "1000 INR", "Bata"), old

    await with_meta(meta, catalog.delete(None, "a/1"))
    assert meta.calls[-1][2]["json"]["requests"] == [{"method": "DELETE", "data": {"id": "a/1"}}]

    turned_down = Meta(items_batch={"handles": [], "validation_status": [{"retailer_id": "a", "errors": [{"message": "Bad link"}]}]})
    assert await refused(turned_down, catalog.save(None, [product()]), 422) == "Bad link"

    def status(**batch):
        return Meta(check_batch_request_status={"data": [{"handle": "h1", **batch}]})
    assert await with_meta(status(status="in_progress"), catalog.progress(None, "h1")) == {"done": False, "problems": []}
    done = await with_meta(status(status="finished", errors=[{"line": 1, "message": "No image"}], errors_total_count=1), catalog.progress(None, "h1"))
    assert done == {"done": True, "problems": ["No image"]}

    for wrong in ({"price": "0"}, {"price": "free"}, {"currency": "rupees"}, {"link": "javascript:alert(1)"}, {"name": "  "}):
        try:
            product(**wrong)
        except ValidationError:
            continue
        raise AssertionError(f"accepted {wrong}")


async def importing():
    def read(text, name="p.csv"):
        async def chunks():
            yield text.encode()
        return catalog.read_file(chunks(), name)

    async def wrong(text):
        try:
            await read(text)
        except catalog.upload_reader.FileError as error:
            return str(error)
        raise AssertionError(f"accepted {text}")

    head = "id,title,description,availability,condition,price,link,image_link,brand,gtin\n"
    row = 'a,Shoe,Red,in_stock,New,"1,499.00 INR",https://x.test/a,https://x.test/a.jpg,Bata,1\n'
    [shoe] = await read(head + row)
    assert (shoe.id, shoe.name, f"{shoe.price} {shoe.currency}", shoe.availability, shoe.condition) == ("a", "Shoe", "1499.00 INR", "in stock", "new"), shoe
    [cap] = await read("ID,Name,Description,Price,Currency,Image link,Link\nb,Cap,Blue,99,inr,https://x.test/b.jpg,https://x.test/b\n")
    assert (cap.currency, cap.availability) == ("INR", "in stock"), cap

    assert "image_link, link" in await wrong("id,name,description,price\na,b,c,1 INR\n")
    assert "Product a: this ID is in the file twice" in await wrong(head + row + row)
    assert "Product a: price" in await wrong(head + row.replace("1,499.00", "free"))
    assert "499 INR" in await wrong(head + row.replace(" INR", ""))
    assert "after a: it has no ID" in await wrong(head + row + row[1:])
    assert "no products" in await wrong(head)
    with patch.object(catalog, "MAX_IMPORT", 1):
        assert "up to 1 products" in await wrong(head + row + "b" + row[1:])

    async def file():
        yield (head + row).encode()
    sent = await with_meta(Meta(items_batch={"handles": ["h"]}), catalog.import_file(None, file(), "p.csv"))
    assert sent == {"handle": "h", "problems": [], "count": 1}


async def photos():
    def photo(data):
        return UploadFile(io.BytesIO(data), filename="shoe.webp")
    webp = io.BytesIO()
    Image.new("RGB", (600, 600), "red").save(webp, "WEBP")
    with tempfile.TemporaryDirectory() as folder, patch.object(settings, "flow_media_dir", folder), \
         patch.object(settings, "public_api_url", "https://shop.test/api"):
        saved = (await catalog.save_image(photo(webp.getvalue()), "http://ignored"))["image_link"]
        assert saved.startswith("https://shop.test/api/catalog/images/"), saved
        assert len(list(catalog.CatalogImages().root.iterdir())) == 1, "no temporary files stay behind"

        from app.main import app
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as anyone:
            got = await anyone.get(saved.removeprefix("https://shop.test/api"))
            assert got.status_code == 200 and got.headers["content-type"] == "image/jpeg", got.text
            assert (await anyone.get("/catalog/images/00000000-0000-0000-0000-000000000000")).status_code == 404
            assert (await anyone.get("/catalog/images/..%2f..%2fetc")).status_code in (404, 422)
            for method, path in (("GET", "/catalog"), ("GET", "/catalog/products"), ("POST", "/catalog/images"), ("DELETE", "/catalog/images/x")):
                assert (await anyone.request(method, path)).status_code == 401, path

        for data, base, status in ((b"not an image", "https://shop.test", 422), (webp.getvalue(), "http://localhost:8000/", 409)):
            with patch.object(settings, "public_api_url", ""):
                try:
                    await catalog.save_image(photo(data), base)
                except HTTPException as error:
                    assert error.status_code == status, error
                else:
                    raise AssertionError("accepted")


async def main():
    await reading()
    await messages()
    await writing()
    await importing()
    await photos()
    print("catalog: all checks passed")


if __name__ == "__main__":
    asyncio.run(main())
