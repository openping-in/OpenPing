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
from app.utils import inbox_media, public_files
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
            check("a webhook field Meta doesn't know is left out", len(tried) == 3 and "message_reactions" in tried[1])
            check("comments and links are asked for on top of the messages", tried[2] == f"{tried[1]},messaging_referral,comments" and account["comments"])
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
            check("it can be answered with what Instagram takes, not templates; files wait for the setting",
                  chat["can_reply"] and chat["replies_enabled"] and chat["reactions_enabled"] and {"heart", "post", "buttons", "carousel"} < set(chat["sends"])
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
            check("files wait for the setting", (await client.post(f"/inbox/media?kind=image&conversation_id={cid}",
                                                                 files={"file": ("a.jpg", b"\xff\xd8\xff", "image/jpeg")})).status_code == 409)

            # -- files, buttons, cards and posts
            async def upload(kind, name, data, mime="application/octet-stream"):
                return await client.post(f"/inbox/media?kind={kind}&conversation_id={cid}", files={"file": (name, data, mime)})
            jpeg = b"\xff\xd8\xff" + b"0" * 100
            settings.inbox_media_enabled = True
            settings.public_api_url = "http://localhost:8000"
            check("files need a public address", (await upload("image", "a.jpg", jpeg)).status_code == 409)
            settings.public_api_url = "https://api.example.test"
            check("a file Instagram doesn't take is refused, whatever it calls itself",
                  [(await upload(*x)).status_code for x in (("image", "a.jpg", b"RIFF0000WEBP", "image/jpeg"), ("audio", "a.mp3", b"ID3000"),
                                                            ("document", "a.doc", b"PK\x03\x04", "application/pdf"), ("sticker", "a.webp", b"RIFF"))] == [422] * 4)
            ids = {}
            for key, kind, name, data in (("a", "image", "a.jpg", jpeg), ("b", "image", "b.png", b"\x89PNG\r\n\x1a\n0"), ("c", "image", "c.jpg", jpeg),
                                          ("pdf", "document", "Prix été 1.pdf", b"%PDF-1.7"), ("mov", "video", "v.mov", b"0000ftypqt  "), ("m4a", "audio", "v.m4a", b"0000ftypM4A ")):
                ids[key] = (await upload(kind, name, data)).json()["id"]

            sent_ids = iter(range(100))

            async def accepted(options):
                return {"message_id": f"rich{next(sent_ids)}"}
            answers["messages"] = accepted

            async def sends(body):
                """What Meta is asked to send, and how the thread shows it."""
                calls.clear()
                response = await client.post(f"/inbox/conversations/{cid}/messages", json=body)
                assert response.status_code == 202, response.text
                await sender.send_replies(account["id"])
                last = (await thread())[-1]
                assert last["state"] == "SENT", last
                return calls[0][3]["json"], last

            asked, seen = await sends({"type": "document", "asset_id": ids["pdf"], "reply_to": shown["m3"]["id"]})
            attachment = asked["message"]["attachment"]
            url = attachment["payload"]["url"]
            check("a PDF is sent as a link, quoting a message", attachment["type"] == "file" and asked["reply_to"] == {"mid": "m3"}
                  and url.startswith("https://api.example.test/public/inbox-media/") and url.endswith("/Prix_t_1.pdf")
                  and public_files.link(ids["pdf"], "चालान.pdf").endswith("/file.pdf"))
            async with httpx.AsyncClient(transport=transport, base_url="https://api.example.test") as outside:
                got = await outside.get(url)
                check("Meta can open the link without signing in", got.status_code == 200 and got.content == b"%PDF-1.7"
                      and got.headers["content-type"] == "application/pdf" and (await outside.head(url)).status_code == 200)
                _, _, _, _, _, asset, expires, signature, name = url.split("/")
                base = "/public/inbox-media"
                bad = [f"{base}/{ids['a']}/{expires}/{signature}/{name}", f"{base}/{asset}/{int(expires) + 1}/{signature}/{name}",
                       f"{base}/{asset}/{expires}/{'0' * 64}/{name}", f"{base}/{asset}/{expires}/é/{name}"]
                check("a link opens only its own file, until it expires", [(await outside.get(x)).status_code for x in bad] == [404] * 4)
                with patch("app.utils.public_files.time.time", lambda: int(expires)):
                    check("and not after", (await outside.get(url)).status_code == 404)
                check("the signed-in link stays private", (await outside.get(f"/inbox/media/{asset}")).status_code == 401)
            check("the link isn't kept", "/public/" not in json.dumps(seen))
            for key, kind in (("mov", "video"), ("m4a", "audio")):
                asked, seen = await sends({"type": kind, "asset_id": ids[key]})
                check(f"{kind} is sent", asked["message"]["attachment"]["type"] == kind and seen["media"]["id"] == ids[key])
            asked, seen = await sends({"type": "image", "asset_id": ids["a"]})
            check("one picture is sent", asked["message"]["attachments"]["type"] == "image" and seen["media"]["id"] == ids["a"] and seen["files"] == [])
            asked, seen = await sends({"type": "image", "asset_ids": [ids["b"], ids["a"]]})
            check("several pictures go in one message", [x["type"] for x in asked["message"]["attachments"]] == ["image", "image"]
                  and [f["id"] for f in seen["files"]] == [ids["b"], ids["a"]] and seen["media"] is None)
            asked, seen = await sends({"type": "heart"})
            check("a heart is sent", asked["message"] == {"attachment": {"type": "like_heart"}} and seen["content"]["text"] == "❤️")
            asked, seen = await sends({"type": "text", "text": "Size?", "quick_replies": ["S", "M"]})
            check("quick replies are sent", asked["message"] == {"text": "Size?", "quick_replies": [
                {"content_type": "text", "title": x, "payload": x} for x in "SM"]} and seen["content"]["parts"]["buttons"] == ["S", "M"])
            asked, seen = await sends({"type": "buttons", "text": "Order?", "buttons": [{"title": "Shop", "url": "https://shop.test"}, {"title": "Call me"}]})
            check("buttons are sent", asked["message"]["attachment"] == {"type": "template", "payload": {"template_type": "button", "text": "Order?", "buttons": [
                {"title": "Shop", "type": "web_url", "url": "https://shop.test"}, {"title": "Call me", "type": "postback", "payload": "Call me"}]}})
            cards = [{"title": "Tee", "subtitle": "₹499", "asset_id": ids["c"], "url": "https://shop.test/tee", "buttons": [{"title": "Buy", "url": "https://shop.test/tee"}]},
                     {"title": "Cap", "buttons": [{"title": "More"}]}]
            asked, seen = await sends({"type": "carousel", "cards": cards})
            first, last = asked["message"]["attachment"]["payload"]["elements"]
            picture = first.pop("image_url")
            check("a carousel is sent", asked["message"]["attachment"]["payload"]["template_type"] == "generic" and f"/{ids['c']}/" in picture
                  and int(picture.split("/")[6]) > utcnow().timestamp() + 29 * 86400
                  and first == {"title": "Tee", "subtitle": "₹499", "default_action": {"type": "web_url", "url": "https://shop.test/tee"},
                                "buttons": [{"title": "Buy", "type": "web_url", "url": "https://shop.test/tee"}]}
                  and last == {"title": "Cap", "buttons": [{"title": "More", "type": "postback", "payload": "More"}]})
            check("and shown with its pictures", seen["content"]["cards"][0]["asset_id"] == seen["files"][0]["id"] == ids["c"] and seen["content"]["text"] == "Tee · Cap")

            answers["media"] = {"data": [{"id": "77", "caption": "New in", "media_url": "https://cdn.test/1", "permalink": "https://www.instagram.com/p/1/"}],
                                "paging": {"cursors": {"after": "next"}, "next": "https://graph"}}
            posts = (await client.get(f"/inbox/conversations/{cid}/posts")).json()
            check("the account's posts are listed", posts["posts"][0]["id"] == "77" and posts["after"] == "next")
            asked, seen = await sends({"type": "post", "post": {"id": "77", "url": posts["posts"][0]["url"], "caption": "New in"}})
            check("a post is shared", asked["message"] == {"attachment": {"type": "MEDIA_SHARE", "payload": {"id": "77"}}}
                  and seen["content"]["link"] == "https://www.instagram.com/p/1/")

            async def echo_file(options):
                await deliver(webhook(said("early", sender_id=IG, to=BUYER, is_echo=True, attachments=[{"type": "image", "payload": {"url": link}}])), account["id"])
                return {"message_id": "early"}
            answers["messages"] = echo_file
            before = len(await thread())
            _, seen = await sends({"type": "image", "asset_id": ids["a"]})
            check("a picture's copy that beats Meta's answer isn't shown twice", len(await thread()) == before + 1 and seen["provider_message_id"] == "early")
            def copy(mid, *kinds, **more):
                return webhook(said(mid, sender_id=IG, to=BUYER, is_echo=True, **({"attachments": [{"type": k, "payload": {"url": link}} for k in kinds]} if kinds else {}), **more))

            def copied_first(mid, *payloads):
                async def answer(options):
                    for payload in payloads:
                        await deliver(payload, account["id"])
                    return {"message_id": mid}
                return answer
            for n, (body, payload) in enumerate((
                    ({"type": "video", "asset_id": ids["mov"]}, lambda m: copy(m, "video")), ({"type": "document", "asset_id": ids["pdf"]}, lambda m: copy(m, "file")),
                    ({"type": "heart"}, lambda m: copy(m, "like_heart")), ({"type": "heart"}, lambda m: copy(m, text="❤")),
                    ({"type": "post", "post": {"id": "77"}}, lambda m: copy(m, "share")), ({"type": "carousel", "cards": cards}, lambda m: copy(m, "template", text="Tee")),
                    ({"type": "buttons", "text": "Pick", "buttons": [{"title": "A"}]}, lambda m: copy(m, text="Pick")),
                    ({"type": "carousel", "cards": cards}, lambda m: copy(m, is_unsupported=True)))):
                answers["messages"] = copied_first(f"first{n}", payload(f"first{n}"))
                before = len(await thread())
                _, seen = await sends(body)
                assert len(await thread()) == before + 1 and seen["provider_message_id"] == f"first{n}", body
            check("nor is any other type's", True)

            async def ids_after(body, answer):
                """What a send adds to the thread, by Meta's ID, when the app sends something meanwhile."""
                known = {m["id"] for m in await thread()}
                answers["messages"] = answer
                await client.post(f"/inbox/conversations/{cid}/messages", json=body)
                await client.post(f"/inbox/conversations/{cid}/messages", json={"type": "text", "text": "next"})
                await sender.send_replies(account["id"])
                return {m["provider_message_id"]: m for m in await thread() if m["id"] not in known and m["content"]["text"] != "next"}

            def once(answer, after):
                left = [answer]

                async def reply(options):
                    return await left.pop()(options) if left else {"message_id": after}
                return reply
            got = await ids_after({"type": "video", "asset_id": ids["mov"]}, once(copied_first("ours1", copy("app-a", "image")), "next1"))
            check("another type sent from the app meanwhile is its own message", got["ours1"]["media"]["id"] == ids["mov"] and got["app-a"]["media"] is None)
            got = await ids_after({"type": "image", "asset_id": ids["a"]}, once(copied_first("ours2", copy("app-b", "image")), "next2"))
            check("so is the same type, and the reply after it still goes", set(got) == {"ours2", "app-b"} and got["ours2"]["media"]["id"] == ids["a"]
                  and got["app-b"]["media"] is None and "next2" in {m["provider_message_id"] for m in await thread()})
            got = await ids_after({"type": "image", "asset_id": ids["a"]}, once(copied_first("ours3", copy("app-c", "image"), copy("ours3", "image")), "next3"))
            check("even when both copies come first", set(got) == {"ours3", "app-c"} and got["ours3"]["media"]["id"] == ids["a"] and got["app-c"]["media"] is None)

            async def refused_after(options):
                await deliver(copy("app-d", "image"), account["id"])
                raise InstagramError(400, {"error": {"message": "No", "code": 100}})
            got = await ids_after({"type": "image", "asset_id": ids["a"]}, once(refused_after, "next4"))
            check("a refused picture doesn't take the app's", got[None]["state"] == "FAILED" and got["app-d"]["state"] == "SENT")

            async def lost(options):
                raise InstagramError(502, {"error": {"message": "timeout"}}, retryable=False, maybe_sent=True)
            got = await ids_after({"type": "image", "asset_id": ids["a"]}, once(lost, "next5"))
            newer = await ids_after({"type": "image", "asset_id": ids["b"]}, once(copied_first("newer", copy("newer", "image")), "next6"))
            states = {m["id"]: m["state"] for m in await thread()}
            check("a copy goes to the picture being sent, not an older one with no answer", states[got[None]["id"]] == "UNKNOWN"
                  and set(newer) == {"newer"} and newer["newer"]["media"]["id"] == ids["b"])
            async with AsyncSession(engine) as session:
                # Staged long ago, sent just now: only the send counts.
                await session.execute(text("UPDATE messages SET created_at = now() - interval '1 hour' WHERE id = :i"), {"i": got[None]["id"]})
                await session.commit()
            await deliver(copy("late", "image"), account["id"])
            late = next(m for m in await thread() if m["id"] == got[None]["id"])
            check("a picture with no answer is sent once its copy comes", got[None]["state"] == "UNKNOWN" and (late["state"], late["provider_message_id"]) == ("SENT", "late"))

            old = await ids_after({"type": "image", "asset_id": ids["a"]}, once(lost, "next7"))
            async with AsyncSession(engine) as session:
                await session.execute(text("UPDATE messages SET status_event = jsonb_set(status_event, '{at}', to_jsonb(CAST(:at AS text))) WHERE id = :i"),
                                      {"i": old[None]["id"], "at": (utcnow() - timedelta(minutes=11)).isoformat()})
                await session.commit()
            await deliver(copy("app-e", "image"), account["id"])
            check("but not much later: that one is the app's", next(m for m in await thread() if m["id"] == old[None]["id"])["state"] == "UNKNOWN")
            await deliver(webhook({"sender": {"id": BUYER}, "recipient": {"id": IG}, "timestamp": int(utcnow().timestamp() * 1000) - 1000,
                                   "postback": {"mid": "tap", "title": "Call me", "payload": "Call me"}}), account["id"])
            check("a tapped button comes back as their message", (await thread())[-1]["content"]["text"] == "Call me")
            check("what Instagram wouldn't take is refused", [await post(x) for x in (
                {"type": "image", "asset_id": ids["a"], "text": "caption"}, {"type": "video", "asset_id": ids["a"]}, {"type": "carousel", "cards": [{"title": "Only"}]},
                {"type": "buttons", "text": "x", "buttons": [{"title": "x", "url": "javascript:alert(1)"}]}, {"type": "buttons", "text": "x"},
                {"type": "text", "text": "x", "quick_replies": ["a" * 21]}, {"type": "text", "text": "x", "buttons": [{"title": "x"}]},
                {"type": "image", "asset_ids": [ids["a"], ids["a"]]}, {"type": "image", "asset_id": new_id()})] == [422] * 9
                and await post({"type": "sticker", "asset_id": ids["a"]}) == 409)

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
