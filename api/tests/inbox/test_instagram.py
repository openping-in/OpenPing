"""Instagram DMs end to end, with Meta faked at the HTTP call. DATABASE_URL must name a fresh
openping_tests_* database. Run: .venv/bin/python -m tests.inbox.test_instagram"""

import asyncio
import base64
import hashlib
import hmac
import json
import tempfile
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import httpx
from instagram_sdk import Instagram, InstagramError
from sqlalchemy import text
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import inbox_pending as pending
from app.core.db import engine, init_db
from app.core.settings import settings
from app.main import app
from app.models.channels import ChannelAccount, InstagramConnection
from app.models.contacts import Contact
from app.models.ids import new_id
from app.models.inbox import MediaAsset, Message
from app.models.templates import utcnow
from app.plugins import hooks
from app.utils import inbox_media
from app.workers import inbox_sender as sender
from app.workers import inbox_worker as jobs
from app.workers import webhook_worker as ingress
from tests import workspace
from tests.auth.accounts import create, login_cookie

IG, IG2, BUYER = "17841400000000001", "17841400000000002", "9001"
SECRET = "the-app-secret"
checks = 0


def check(label, ok):
    global checks
    assert ok, label
    checks += 1
    print("ok  " + label, flush=True)


def webhook(*events, account=IG):
    return {"object": "instagram", "entry": [{"id": account, "time": 1, "messaging": list(events)}]}


def said(mid, text=None, *, sender_id=BUYER, to=IG, at=None, **more):
    return {"sender": {"id": sender_id}, "recipient": {"id": to}, "timestamp": int((at or utcnow()).timestamp() * 1000) - 1000,
            "message": {"mid": mid, **({"text": text} if text is not None else {}), **more}}


def sign(raw, secret=SECRET):
    return {"x-hub-signature-256": "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()}


async def run():
    if "openping_tests_" not in settings.database_url:
        raise RuntimeError("Use a fresh openping_tests_* database")
    settings.inbox_media_dir = tempfile.mkdtemp(prefix="openping-instagram-tests-")
    settings.instagram_enabled = True
    settings.inbox_replies_enabled = True
    settings.public_api_url = "https://api.example.test"
    await init_db()
    [actor] = await create("shop@example.test")
    await workspace.own(engine, actor)

    calls, answers = [], {}

    async def fake(self, method, path, **options):
        calls.append((method, path, self.access_token, options))
        name = path.rsplit("/", 1)[-1]
        answer = answers.get(name, answers.get("*"))
        if callable(answer):
            answer = await answer(options)
        if isinstance(answer, Exception):
            raise answer
        return answer

    answers.update({"me": {"user_id": IG, "username": "shop"}, "subscribed_apps": {"success": True},
                    BUYER: {"name": "Asha", "username": "asha.k"}, "*": {}})
    queued = []

    async def queue(envelope):
        queued.append(envelope)

    async def deliver(payload, account_id):
        raw = json.dumps(payload).encode()
        return await ingress.process_batch([{"id": new_id(), "received_at": utcnow().isoformat(), "account": account_id,
                                             "digest": hashlib.sha256(raw).hexdigest(), "body": base64.b64encode(raw).decode()}])

    wallet = AsyncMock()
    transport = httpx.ASGITransport(app=app)
    cookies = {settings.jwt_cookie_name: await login_cookie(actor)}
    with patch.object(Instagram, "request", fake), patch.object(ingress, "_send", queue), \
            patch.object(sender.send_queue, "publish_replies", AsyncMock()), patch.object(hooks, "before_send", wallet):
        async with httpx.AsyncClient(transport=transport, base_url="https://api.example.test", cookies=cookies) as client:
            # -- switched off
            settings.instagram_enabled = False
            check("switched off: nothing to connect", (await client.get("/instagram/accounts")).json() == {"available": False, "accounts": []})
            check("switched off: connecting is refused",
                  (await client.post("/instagram/accounts", json={"access_token": "t", "app_secret": "s"})).status_code == 404)
            settings.instagram_enabled = True

            # -- connecting
            answers["me"] = InstagramError(400, {"error": {"message": "Bad token", "code": 190}})
            refused = await client.post("/instagram/accounts", json={"access_token": "bad", "app_secret": SECRET})
            check("a token Meta refuses isn't saved", refused.status_code == 400 and refused.json()["detail"] == "Bad token"
                  and not (await client.get("/instagram/accounts")).json()["accounts"])
            answers["me"] = {"user_id": IG, "username": "shop"}
            tried = []

            async def picky(options):
                tried.append(options["params"]["subscribed_fields"])
                return InstagramError(400, {"error": {"message": "Unknown field"}}) if "message_echoes" in tried[-1] else {"success": True}

            answers["subscribed_apps"] = picky
            connected = await client.post("/instagram/accounts", json={"access_token": "token-1", "app_secret": SECRET})
            account = connected.json()
            check("an account connects", connected.status_code == 201 and account["username"] == "shop" and account["external_id"] == IG)
            check("a webhook field Meta doesn't know is left out", len(tried) == 2 and "message_reactions" in tried[1])
            check("it shows what to paste into Meta, never the secrets",
                  account["webhook_url"] == "https://api.example.test/webhooks/instagram" and account["webhook_verify_token"]
                  and "token-1" not in connected.text and SECRET not in connected.text)
            answers["subscribed_apps"] = {"success": True}
            again = (await client.post("/instagram/accounts", json={"access_token": "token-2", "app_secret": SECRET})).json()
            check("connecting again replaces the token and keeps the webhook",
                  again["id"] == account["id"] and again["webhook_verify_token"] == account["webhook_verify_token"])
            async with AsyncSession(engine) as session:
                stored = (await session.exec(select(InstagramConnection))).one()
                check("the new token is used", stored.access_token == "token-2")
                row = (await session.execute(text("SELECT access_token, app_secret FROM instagram_connections"))).one()
                check("credentials are encrypted at rest", "token-2" not in row[0] and SECRET not in row[1])
                taken = ChannelAccount(org_id=new_id(), channel="instagram", external_id="999")
                session.add(taken)
                await session.commit()
            answers["me"] = {"user_id": "999", "username": "theirs"}
            check("another workspace's account can't be taken over",
                  (await client.post("/instagram/accounts", json={"access_token": "x", "app_secret": "y"})).status_code == 409)

            # -- Meta's webhook
            verify = {"hub.mode": "subscribe", "hub.verify_token": account["webhook_verify_token"], "hub.challenge": "42"}
            async with httpx.AsyncClient(transport=transport, base_url="https://api.example.test") as outside:
                ok = await outside.get("/webhooks/instagram", params=verify)
                check("Meta's check passes without a login", ok.status_code == 200 and ok.text == "42")
                check("a wrong verify token fails", (await outside.get("/webhooks/instagram", params={**verify, "hub.verify_token": "no"})).status_code == 403)
                raw = json.dumps(webhook(said("m1", "hi"))).encode()
                check("a wrong signature is refused",
                      (await outside.post("/webhooks/instagram", content=raw, headers=sign(raw, "other"))).status_code in (401, 403)
                      and (await outside.post("/webhooks/instagram", content=raw)).status_code in (401, 403) and not queued)
                unknown = json.dumps(webhook(said("m1", "hi"), account="5")).encode()
                check("an account nobody connected is refused",
                      (await outside.post("/webhooks/instagram", content=unknown, headers=sign(unknown))).status_code == 404)
                check("junk is refused", (await outside.post("/webhooks/instagram", content=b"[1]")).status_code == 400)
                check("a signed webhook is queued",
                      (await outside.post("/webhooks/instagram", content=raw, headers=sign(raw))).status_code == 200
                      and len(queued) == 1 and queued[0]["account"] == account["id"])

            # -- receiving
            await ingress.process_batch(queued)
            await ingress.process_batch([{**queued[0], "id": new_id()}])
            listed = (await client.get("/inbox/conversations")).json()["conversations"]
            chat = listed[0]
            check("a DM starts a chat, once", len(listed) == 1 and chat["unread_count"] == 1 and chat["preview"] == "hi"
                  and chat["channel"] == "instagram" and chat["phone"] is None and chat["profile_name"] == "Asha")
            check("it can be answered with text and reactions, not files or templates",
                  chat["can_reply"] and chat["replies_enabled"] and chat["reactions_enabled"]
                  and not chat["media_enabled"] and not chat["templates_enabled"] and chat["text_limit"] == 1000)
            async with AsyncSession(engine) as session:
                person = (await session.exec(select(Contact).where(Contact.id == chat["contact_id"]))).one()
                check("they become a contact without a phone number",
                      (person.name, person.instagram_username, person.phone, person.created_by) == ("Asha", "asha.k", None, actor))
            check("they are on the contacts page", "asha.k" in (await client.get("/contacts")).text)
            check("the channel filter finds them, or not", len((await client.get("/inbox/conversations?channel=instagram")).json()["conversations"]) == 1
                  and not (await client.get("/inbox/conversations?channel=whatsapp")).json()["conversations"])

            cid = chat["id"]
            check("Message on their contact opens the chat they started",
                  (await client.post("/inbox/conversations", json={"contact_id": chat["contact_id"]})).json()["id"] == cid)

            async def thread():
                return (await client.get(f"/inbox/conversations/{cid}/messages")).json()["messages"]

            profiles = sum(c[1] == BUYER for c in calls)
            link = "https://lookaside.fbsbx.com/file"
            await deliver(webhook(
                said("m2", "two pictures", attachments=[{"type": "image", "payload": {"url": link + "1"}}, {"type": "image", "payload": {"url": link + "2"}}]),
                said("m3", "nice", reply_to={"mid": "m1"}), said("m4", attachments=[{"type": "share", "payload": {"url": "https://instagram.com/p/1"}}]),
                said("m5", is_unsupported=True), said("m6", "x\x00y"), {"sender": None, "message": {"mid": "m7", "text": "broken"}}, "junk"), account["id"])
            rows = await thread()
            shown = {m["provider_message_id"]: m for m in rows}
            check("each attachment is shown, the text with the first", shown["m2"]["content"]["text"] == "two pictures"
                  and shown["m2"]["media"]["kind"] == shown["m2#1"]["media"]["kind"] == "image" and shown["m2#1"]["content"]["text"] == "")
            check("a quoted message is shown", shown["m3"]["quote"]["text"] == "hi")
            check("shared posts and unsupported messages have a label", "Shared a post" in shown["m4"]["content"]["text"]
                  and shown["m5"]["content"]["type"] == "unsupported")
            check("odd characters and broken events don't stop the rest", "m6" in shown and "m7" not in shown)
            check("a known person's profile isn't asked for again", sum(c[1] == BUYER for c in calls) == profiles)

            def reaction(action, **more):
                return {"sender": {"id": BUYER}, "recipient": {"id": IG}, "timestamp": int(utcnow().timestamp() * 1000),
                        "reaction": {"mid": "m1", "action": action, **more}}
            await deliver(webhook(reaction("react", reaction="love", emoji="❤️")), account["id"])
            check("their reaction shows on the message", (await thread())[0]["reaction"]["emoji"] == "❤️")
            await deliver(webhook(reaction("unreact")), account["id"])
            check("and goes when they take it back", (await thread())[0]["reaction"]["emoji"] == "")

            # -- files
            async def media(request):
                if request.url.host == "lookaside.fbsbx.com":
                    return httpx.Response(200, content=b"\xff\xd8\xff" + b"0" * 100)
                raise AssertionError(f"fetched {request.url}")

            async with httpx.AsyncClient(transport=httpx.MockTransport(media)) as files:
                fetch = inbox_media.retrieve_link
                with patch.object(inbox_media, "retrieve_link", lambda asset: fetch(asset, client=files)):
                    while await jobs.download_due():
                        pass
                    async with AsyncSession(engine, expire_on_commit=False) as session:
                        first = (await session.exec(select(MediaAsset).where(MediaAsset.id == shown["m2"]["media"]["id"]))).one()
                        check("a received picture is saved", first.state == "READY" and first.mime == "image/jpeg")
                    for bad in ("http://lookaside.fbsbx.com/a", "https://evil.test/a", "https://fbsbx.com.evil.test/a", "https://169.254.169.254/",
                                "https://lookaside.fbsbx.com:8443/a"):
                        first.provider_url = bad
                        try:
                            await fetch(first, client=files)
                            raise AssertionError(bad)
                        except ValueError:
                            pass
                    check("only Meta's own links are ever fetched", True)
                    first.provider_url = "https://lookaside.fbsbx.com/redirect"

                    async def away(request):
                        return httpx.Response(302, headers={"location": "https://evil.test/a"})
                    async with httpx.AsyncClient(transport=httpx.MockTransport(away)) as hop:
                        try:
                            await fetch(first, client=hop)
                            raise AssertionError("followed")
                        except ValueError:
                            check("nor one they redirect to elsewhere", True)
            check("the picture opens", (await client.get(f"/inbox/media/{first.id}")).status_code == 200)

            await deliver(webhook(said("m2", is_deleted=True)), account["id"])
            gone = {m["provider_message_id"]: m for m in await thread()}
            check("an unsent message loses its text and files", all(gone[m]["content"]["type"] == "deleted" and gone[m]["media"] is None for m in ("m2", "m2#1"))
                  and "two pictures" not in json.dumps(list(gone.values())))

            # -- replying
            answers["messages"] = {"recipient_id": BUYER, "message_id": "out1"}
            replied = await client.post(f"/inbox/conversations/{cid}/messages", json={"type": "text", "text": "Hello!", "reply_to": shown["m3"]["id"]})
            check("a reply waits under the Instagram account", replied.status_code in (200, 201, 202) and await pending.waiting(account["id"]))
            calls.clear()
            await sender.send_replies(account["id"])
            check("it is sent once, as Instagram wants it", [(c[0], c[1], c[2], c[3]["json"]) for c in calls] == [
                ("POST", f"{IG}/messages", "token-2", {"recipient": {"id": BUYER}, "message": {"text": "Hello!"}, "reply_to": {"mid": "m3"}})])
            mine = (await thread())[-1]
            check("and shows as sent", (mine["state"], mine["provider_message_id"], mine["direction"]) == ("SENT", "out1", "OUT"))
            await deliver(webhook(said("out1", "Hello!", sender_id=IG, to=BUYER, is_echo=True)), account["id"])
            check("Meta's copy of it adds nothing", len(await thread()) == len(rows) + 1)
            check("no money is taken for it", not wallet.called)
            await client.post(f"/inbox/conversations/{cid}/messages", json={"type": "reaction", "emoji": "👍", "reply_to": shown["m3"]["id"]})
            calls.clear()
            answers["messages"] = {"recipient_id": BUYER}
            await sender.send_replies(account["id"])
            check("a reaction is sent", calls[0][3]["json"] == {"recipient": {"id": BUYER}, "sender_action": "react",
                                                               "payload": {"message_id": "m3", "reaction": "👍"}})

            async def echo_first(options):
                await deliver(webhook(said("out2", "Fast", sender_id=IG, to=BUYER, is_echo=True)), account["id"])
                return {"message_id": "out2"}
            answers["messages"] = echo_first
            before = len(await thread())
            await client.post(f"/inbox/conversations/{cid}/messages", json={"type": "text", "text": "Fast"})
            await sender.send_replies(account["id"])
            check("a copy that beats Meta's answer is still the same message", len(await thread()) == before + 1
                  and (await thread())[-1]["state"] == "SENT" and (await thread())[-1]["provider_message_id"] == "out2")

            async def echo_changed(options):
                await deliver(webhook(said("out3", "Trimmed", sender_id=IG, to=BUYER, is_echo=True)), account["id"])
                return {"message_id": "out3"}
            answers["messages"] = echo_changed
            await client.post(f"/inbox/conversations/{cid}/messages", json={"type": "text", "text": "Trimmed "})
            await sender.send_replies(account["id"])
            check("one Meta changed the text of never sticks as sending", {m["state"] for m in await thread() if m["direction"] == "OUT"} == {"SENT"})
            await deliver(webhook(said("app1", "typed on my phone", sender_id=IG, to=BUYER, is_echo=True)), account["id"])
            typed = (await thread())[-1]
            check("a message typed in the Instagram app shows too", (typed["direction"], typed["content"]["text"]) == ("OUT", "typed on my phone"))
            await deliver(webhook({"sender": {"id": BUYER}, "recipient": {"id": IG}, "timestamp": 1, "read": {"mid": "out2"}}), account["id"])
            states = {m["provider_message_id"]: m["state"] for m in await thread()}
            check("reading one marks the earlier ones read, not later ones",
                  (states["out1"], states["out2"], states["app1"]) == ("READ", "READ", "SENT"))

            answers["messages"] = InstagramError(400, {"error": {"message": "Not allowed", "code": 10}})
            await client.post(f"/inbox/conversations/{cid}/messages", json={"type": "text", "text": "refused"})
            await sender.send_replies(account["id"])
            failed = (await thread())[-1]
            check("a refusal shows as failed, with Meta's reason", failed["state"] == "FAILED" and "Not allowed" in str(failed["event"]["error"]))
            answers["messages"] = InstagramError(502, {"error": {"message": "Could not reach Instagram"}}, retryable=False, maybe_sent=True)
            await client.post(f"/inbox/conversations/{cid}/messages", json={"type": "text", "text": "timeout"})
            calls.clear()
            await sender.send_replies(account["id"])
            await sender.send_replies(account["id"])
            check("no answer shows as unknown and isn't sent again", (await thread())[-1]["state"] == "UNKNOWN" and len(calls) == 1)

            async def post(body):
                return (await client.post(f"/inbox/conversations/{cid}/messages", json=body)).status_code
            check("text over 1000 bytes is refused", await post({"type": "text", "text": "न" * 334}) == 422)
            check("files can't be sent yet", (await client.post(f"/inbox/media?kind=image&conversation_id={cid}",
                                                                 files={"file": ("a.jpg", b"\xff\xd8\xff", "image/jpeg")})).status_code == 409)

            # -- two accounts of one Meta app
            answers["me"] = {"user_id": IG2, "username": "shop2"}
            second = (await client.post("/instagram/accounts", json={"access_token": "token-b", "app_secret": SECRET})).json()
            both = webhook(said("b1", "to the first"))
            both["entry"] += webhook(said("b2", "to the second", to=IG2), account=IG2)["entry"]
            await deliver(both, account["id"])
            inbox = (await client.get("/inbox/conversations")).json()["conversations"]
            check("one webhook for two accounts of one app reaches both", {c["account"]["id"] for c in inbox} == {account["id"], second["id"]})
            async with AsyncSession(engine) as session:
                other = await session.get(InstagramConnection, second["id"])
                other.app_secret = "another app"
                session.add(other)
                await session.commit()
            forged = webhook(said("f1", "forged", to=IG2), account=IG2)
            await deliver(forged, account["id"])
            async with AsyncSession(engine) as session:
                check("one app can't write into another app's account",
                      not (await session.exec(select(Message).where(Message.provider_message_id == "f1"))).first())

            # -- tokens
            async def age(account_id, **values):
                async with AsyncSession(engine) as session:
                    row = await session.get(InstagramConnection, account_id)
                    for k, v in values.items():
                        setattr(row, k, v)
                    session.add(row)
                    await session.commit()
            answers["refresh_access_token"] = {"access_token": "token-3", "expires_in": 5184000}
            calls.clear()
            await jobs.refresh_instagram_tokens()
            check("a token under a day old is left alone", not calls)
            await age(account["id"], updated_at=utcnow() - timedelta(days=2))
            await jobs.refresh_instagram_tokens()
            async with AsyncSession(engine) as session:
                fresh = await session.get(InstagramConnection, account["id"])
                check("then it is renewed", fresh.access_token == "token-3" and fresh.token_expires_at > utcnow() + timedelta(days=59))
            await age(second["id"], updated_at=utcnow() - timedelta(days=2))
            answers["refresh_access_token"] = InstagramError(400, {"error": {"message": "Expired", "code": 190}})
            await jobs.refresh_instagram_tokens()
            status = {a["id"]: a["status"] for a in (await client.get("/instagram/accounts")).json()["accounts"]}
            check("a dead token asks to be reconnected", status == {account["id"]: "active", second["id"]: "reconnect"})

            # -- the window, and disconnecting
            async with AsyncSession(engine) as session:
                await session.execute(text("UPDATE conversations SET last_inbound_at = now() - interval '25 hours'"))
                await session.commit()
            check("after 24 hours a reply is refused", await post({"type": "text", "text": "late"}) == 409)
            check("disconnecting works", (await client.delete(f"/instagram/accounts/{account['id']}")).status_code == 200
                  and (await client.delete(f"/instagram/accounts/{account['id']}")).status_code == 404)
            async with AsyncSession(engine) as session:
                check("and deletes the credentials", await session.get(InstagramConnection, account["id"]) is None)
            chats = {c["id"]: c for c in (await client.get("/inbox/conversations")).json()["conversations"]}
            check("its chats stay, read-only", cid in chats and not chats[cid]["replies_enabled"] and len(await thread()) > 5)
    print(f"{checks} Instagram checks passed")


if __name__ == "__main__":
    asyncio.run(run())
