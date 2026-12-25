"""POST and GET /send: tokens, blanks, files, double sends and status. Real isolated PostgreSQL,
ClickHouse and Redis; Meta and RabbitMQ blocked, so nothing is sent.

DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_inbox \
  .venv/bin/python -m tests.inbox.test_send
"""
import asyncio
import json
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import clickhouse
from app.core import inbox_pending as pending
from app.core import queue as send_queue
from app.core import whatsapp_client as whatsapp
from app.core.audience import _redis
from app.core.db import engine, init_db
from app.core.settings import settings
from app.models.contacts import OptOut
from app.models.inbox import MessageKey
from app.models.templates import Template
from app.models.whatsapp import WhatsAppConnection
from app.repositories import inbox_storage as storage
from app.services.inbox import stable
from app.workers import inbox_sender as sender
from tests.auth.accounts import login_cookie
from tests.broadcasts.test_broadcasts_api import drop_clickhouse, seed, use_clickhouse

DATABASE = "openping_tests_inbox"


def ok(name, condition, seen=""):
    print(("ok   " if condition else "FAIL ") + name, flush=True)
    assert condition, f"{name}: {seen}"


async def run():
    if make_url(settings.database_url).database != DATABASE:
        raise RuntimeError(f"Use the isolated {DATABASE} database")
    from app import main
    settings.jwt_secret_key = "send-tests-secret-with-at-least-32-bytes"
    settings.meta_waba_id, settings.meta_phone_number_id = "send-waba", "send-number"
    from app.core import whatsapp_connection as connections
    connections._configured.meta_credentials_source = "database"
    await init_db()
    async with engine.begin() as conn:
        tables = ", ".join(f'"{t.name}"' for t in SQLModel.metadata.sorted_tables)
        await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    await use_clickhouse(DATABASE)

    async def forget():
        for pattern in (f"{DATABASE}:inbox:*", f"{DATABASE}:send:*"):
            for key in await _redis().keys(pattern):
                await _redis().delete(key)

    await forget()
    actor, _, _ = await seed()
    async with AsyncSession(engine, expire_on_commit=False) as session:
        def template(name, components):
            return Template(owner_id=actor, channel="whatsapp", name=name, category="UTILITY", language="en_US", components=components,
                            status="APPROVED", meta_template_id=name, waba_id="send-waba")
        booking = template("booking", {"body": {"text": "Hi {{1}}, booked for {{2}}"}})
        report = template("report", {"header": {"format": "DOCUMENT", "example": "https://meta.test/sample.pdf"}, "body": {"text": "Your report"}})
        banner = template("banner", {"header": {"format": "IMAGE", "example": "https://meta.test/banner.jpg"}, "body": {"text": "Sale"}})
        session.add_all([booking, report, banner, WhatsAppConnection(waba_id="send-waba", phone_number_id="send-number", access_token="test",
                         app_secret="test", webhook_verify_token="test", connected_by=actor)])
        await session.commit()

    async def count(table):
        async with engine.connect() as conn:
            return await conn.scalar(text(f"SELECT count(*) FROM {table}"))

    async def dispatched(message_id):
        rows = await clickhouse.execute("SELECT any(payload) AS payload FROM inbox_content WHERE message_id = {m:String} FORMAT JSONEachRow",
                                        params={"m": message_id})
        return json.loads(json.loads(rows)["payload"])["dispatch"]

    try:
        with patch.object(whatsapp.WhatsApp, "request", new_callable=AsyncMock, side_effect=AssertionError("Unexpected Meta call")), \
             patch.object(send_queue, "publish_replies", new_callable=AsyncMock, return_value=True):
            transport = httpx.ASGITransport(app=main.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://t") as browser, \
                       httpx.AsyncClient(transport=transport, base_url="http://t") as client:
                browser.cookies.set(settings.jwt_cookie_name, await login_cookie(actor))

                async def token(*scopes):
                    return (await browser.post("/auth/tokens", json={"name": "t", "scopes": list(scopes)})).json()["token"]

                only, wide = await token("send"), await token("send", "contacts:read")
                head = {"Authorization": f"Bearer {only}"}
                good = {"to": "+91 98000 11111", "template_id": booking.id, "variables": {"body": {"1": "Priya", "2": "Monday"}}}
                link = {"token": only, "to": "+91 98000 22222", "template_id": booking.id, "body.1": "Priya", "body.2": "1,650.00"}

                r = await client.post("/send", json=good, headers=head)
                first = r.json()
                ok("POST queues a message to a new number", r.status_code == 202 and first["state"] == "QUEUED" and not first["duplicate"], r.text)
                sent = await dispatched(first["message_id"])
                ok("to the right phone, with the blanks filled", sent["to"] == "919800011111"
                   and [p["text"] for p in sent["template"]["components"][0]["parameters"]] == ["Priya", "Monday"], sent)
                again = (await client.post("/send", json=good, headers=head)).json()
                ok("POST without a reference may repeat", again["message_id"] != first["message_id"], again)

                refs = await asyncio.gather(*(client.post("/send", json={**good, "reference": "order-1"}, headers=head) for _ in range(5)))
                ids = {r.json()["message_id"] for r in refs if r.status_code == 202}
                ok("five at once with one reference send once", len(ids) == 1 and {r.status_code for r in refs} <= {202, 409}, [r.text for r in refs])
                late = (await client.post("/send", json={**good, "reference": "order-1"}, headers=head)).json()
                ok("a repeated reference returns the first message", late["duplicate"] and late["message_id"] in ids, late)

                before = await count("inbox_message_keys")
                r = await client.get("/send", params=link)
                ok("GET sends with the token in the link", r.status_code == 202 and r.headers["cache-control"] == "no-store", r.text)
                sent = await dispatched(r.json()["message_id"])
                ok("GET fills blanks, commas included", [p["text"] for p in sent["template"]["components"][0]["parameters"]] == ["Priya", "1,650.00"], sent)
                reload = (await client.get("/send", params=link)).json()
                ok("reloading the link doesn't send again", reload["duplicate"] and reload["message_id"] == r.json()["message_id"]
                   and await count("inbox_message_keys") == before + 1, reload)
                r = await client.get(f"/send?token={only}&to=+6591234567&template_id={booking.id}&body.1=a&body.2=b")
                ok("a bare + in a link keeps its country code", (await dispatched(r.json()["message_id"]))["to"] == "6591234567", r.text)

                ok("a wider token is refused in a link", (await client.get("/send", params={**link, "token": wide})).status_code == 403)
                ok("but works in the header", (await client.post("/send", json=good, headers={"Authorization": f"Bearer {wide}"})).status_code == 202)
                ok("a wrong token is 401", (await client.get("/send", params={**link, "token": "op_pat_x"})).status_code == 401)
                ok("no token is 401", (await client.post("/send", json=good)).status_code == 401)
                ok("a signed-in browser can't send from a link", (await browser.get("/send", params={k: v for k, v in link.items() if k != "token"})).status_code == 403)
                ok("a link token opens nothing else", (await client.get("/contacts", params={"token": only})).status_code == 401
                   and (await client.get("/contacts", headers=head)).status_code == 403)

                people, chats = await count("contacts"), await count("inbox_conversations")
                new = {**good, "to": "+91 98000 33333"}
                for name, change in (("a missing blank", {"variables": {"body": {"1": "Priya"}}}), ("a bad phone", {"to": "123"}),
                                     ("a missing file", {"template_id": report.id, "variables": {}}), ("an unknown field", {"phone": "1"}),
                                     ("a file link that isn't https", {"template_id": report.id, "variables": {"header": {"link": "http://x.test/a.pdf"}}})):
                    r = await client.post("/send", json={**new, **change}, headers=head)
                    ok(f"{name} is 422", r.status_code == 422, r.text)
                for name, values, words in (("a file for a template without one", {"header": {"link": "https://x.test/a.pdf"}}, "This template has no place for a file"),
                                            ("a blank the template doesn't have", {"body": {"3": "x"}}, "This template has no place for: body.3")):
                    both = {"body": {**good["variables"]["body"], **values.get("body", {})}, "header": values.get("header", {})}
                    flat = {f"{part}.{key}": value for part, all_ in both.items() for key, value in all_.items()}
                    for how, r in (("POST", await client.post("/send", json={**new, "variables": both}, headers=head)),
                                   ("GET", await client.get("/send", params={**link, "to": new["to"], **flat}))):
                        ok(f"{how}: {name} is 422 and says why", r.status_code == 422 and r.json()["detail"].startswith(words), r.text)
                for to in ("9800033333", "919800033333", "PHONE_NUMBER"):
                    for r in (await client.post("/send", json={**new, "to": to}, headers=head), await client.get("/send", params={**link, "to": to})):
                        ok(f"{to} without a country code is refused in one sentence", r.status_code == 422
                           and r.json()["detail"] == "Add the country code to the phone number, like +91 98765 43210, or use a token that has one", r.text)
                india = (await browser.post("/auth/tokens", json={"name": "t", "scopes": ["send"], "country_code": "+91"})).json()["token"]
                for to, code, want in (("98000 44441", None, "919800044441"), ("098000 44442", None, "919800044442"), ("919800044443", None, "919800044443"),
                                       ("+919800044444", None, "919800044444"), ("9198765432", None, "919198765432"), ("+6591234567", None, "6591234567"),
                                       ("91234568", "65", "6591234568")):
                    r = await client.post("/send", json={**new, "to": to, **({"country_code": code} if code else {})}, headers={"Authorization": f"Bearer {india}"})
                    ok(f"a +91 token sends {to} to {want}", r.status_code == 202 and (await dispatched(r.json()["message_id"]))["to"] == want, r.text)
                r = await client.get("/send", params={**link, "token": india, "to": "9800044445"})
                ok("and from a link", (await dispatched(r.json()["message_id"]))["to"] == "919800044445", r.text)
                r = await browser.post("/send", json={**new, "to": "9800044446", "country_code": "91"})
                ok("the page's test names its own code", (await dispatched(r.json()["message_id"]))["to"] == "919800044446", r.text)
                people, chats = await count("contacts"), await count("inbox_conversations")
                for to in ("77353", "447911123456", "PHONE_NUMBER"):
                    r = await client.post("/send", json={**new, "to": to}, headers={"Authorization": f"Bearer {india}"})
                    ok(f"a +91 token refuses {to}", r.status_code == 422 and "+91 phone number" in r.json()["detail"], r.text)
                ok("too long is refused", (await client.post("/send", json={**new, "to": "+1234567890123456"}, headers=head)).status_code == 422)
                ok("an unknown template is 404", (await client.post("/send", json={**new, "template_id": actor}, headers=head)).status_code == 404)
                ok("a bad link is 422", (await client.get("/send", params={**link, "to": "123"})).status_code == 422)
                ok("a refused send leaves no contact or chat", (people, chats) == (await count("contacts"), await count("inbox_conversations")))

                for wrong in ({"text": "hi"}, {"headers": {"link": "https://x.test/a.pdf"}}):
                    r = await client.post("/send", json={**new, "variables": {**good["variables"], **wrong}}, headers=head)
                    ok(f"a misspelled part ({next(iter(wrong))}) is 422 and named", r.status_code == 422
                       and r.json()["detail"] == f"This template has no place for: {next(iter(wrong))}", r.text)
                r = await client.get("/send", params={**link, "to": "+919800055555", "header.link": "", "body.3": " "})
                ok("an empty extra value is left out", r.status_code == 202, r.text)
                pdf = {"token": only, "to": "+919800033333", "template_id": report.id, "header.link": "https://x.test/a.pdf", "header.filename": "Report.pdf"}
                r = await client.get("/send", params=pdf)
                sent = await dispatched(r.json()["message_id"])
                ok("a PDF link goes to Meta as it is", sent["template"]["components"][0]["parameters"][0]["document"]
                   == {"link": "https://x.test/a.pdf", "filename": "Report.pdf"}, sent)

                with patch.object(sender, "with_sample_media", new_callable=AsyncMock, return_value={"header": {"media_id": "77"}}):
                    r = await client.post("/send", json={"to": "+919800033333", "template_id": banner.id}, headers=head)
                ok("a picture template without a link sends its own picture", r.status_code == 202
                   and (await dispatched(r.json()["message_id"]))["template"]["components"][0]["parameters"][0]["image"] == {"id": "77"}, r.text)
                ok("a signed-in person can send without a token, for the page's test", (await browser.post("/send", json=good)).status_code == 202)

                with patch.object(pending, "add", side_effect=pending.RedisError("down")):
                    r = await client.post("/send", json={**good, "reference": "order-2"}, headers=head)
                retry = await client.post("/send", json={**good, "reference": "order-2"}, headers=head)
                ok("a send that couldn't be queued can be tried again", r.status_code == 503 and retry.json()["duplicate"] is False, (r.text, retry.text))

                mid = first["message_id"]
                r = await client.get(f"/send/{mid}", params={"token": only})
                ok("status starts QUEUED", r.json() == {"message_id": mid, "state": "QUEUED", "error": None}, r.text)
                async with AsyncSession(engine) as session:
                    key = await session.get(MessageKey, mid)
                await storage.event(key, stable("t", mid), {"status": "delivered"})
                ok("then DELIVERED", (await client.get(f"/send/{mid}", headers=head)).json()["state"] == "DELIVERED")
                failed = again["message_id"]
                async with AsyncSession(engine) as session:
                    key = await session.get(MessageKey, failed)
                await storage.event(key, stable("t", failed), {"status": "failed", "errors": [{"code": 1, "title": "No such number"}]})
                r = (await client.get(f"/send/{failed}", headers=head)).json()
                ok("a failure says why", r["state"] == "FAILED" and r["error"] == "No such number", r)
                ok("an unknown message is 404", (await client.get(f"/send/{actor}", headers=head)).status_code == 404)

                async with AsyncSession(engine) as session:
                    session.add(OptOut(waba_id="send-waba", phone="919800011111", source="manual", suppressed=True))
                    await session.commit()
                ok("someone who opted out is 409", (await client.post("/send", json=good, headers=head)).status_code == 409)
        print("\nall send checks passed")
    finally:
        await forget()
        await drop_clickhouse(DATABASE)
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
