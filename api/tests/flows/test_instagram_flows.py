"""Flows on Instagram end to end: webhooks in, a real Temporal server and worker, with Meta faked at the
HTTP call. DATABASE_URL must name a fresh openping_tests_* database; downloads Temporal's dev server on
first run. Run: uv run python -m tests.flows.test_instagram_flows"""

import asyncio
import base64
import hashlib
import json
import tempfile
from datetime import timedelta
from unittest.mock import AsyncMock, patch
from urllib.parse import unquote

import httpx
from instagram_sdk import Instagram, InstagramError
from sqlalchemy import text
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from temporalio.exceptions import ApplicationError
from temporalio.testing import ActivityEnvironment, WorkflowEnvironment
from temporalio.worker import Worker

from app.core.db import engine, init_db
from app.core.settings import settings
from app.main import app
from app.models.channels import ChannelAccount, ContactChannel
from app.models.contacts import Contact, ContactLink
from app.models.ids import new_id
from app.models.inbox import Conversation
from app.models.templates import utcnow
from app.plugins import hooks
from app.services import contact_links, instagram_flows
from app.temporal.activities.flow_waits import clear_wait, last_inbound, register_wait
from app.temporal.activities.instagram_steps import ACTIVITIES, InstagramStepInput, follows_us, hand_to_team, may_go_on, reply_to_comment, send_instagram_step
from app.temporal.client import FLOW_TASK_QUEUE
from app.temporal.workflows.flow_workflow import FlowWorkflow
from app.workers import inbox_sender as sender
from app.workers import webhook_worker as ingress
from tests import workspace
from tests.auth.accounts import create, login_cookie

IG = "17841400000000001"
checks = 0


def check(label, ok):
    global checks
    assert ok, label
    checks += 1
    print("ok  " + label, flush=True)


def node(node_id, type_, **properties):
    return {"id": node_id, "type": type_, "position": {"x": 0, "y": 0}, "properties": properties}


def graph(*nodes, edges):
    return {"nodes": nodes, "edges": [{"id": f"e{i}", "source": a, "source_port": port, "target": b} for i, (a, port, b) in enumerate(edges)]}


def webhook(*events, comments=()):
    return {"object": "instagram", "entry": [{"id": IG, "time": 1, "messaging": list(events),
                                              "changes": [{"field": "comments", "value": c} for c in comments]}]}


def event(who, **what):
    return {"sender": {"id": who}, "recipient": {"id": IG}, "timestamp": int(utcnow().timestamp() * 1000), **what}


def said(mid, words, who, **more):
    return event(who, message={"mid": mid, "text": words, **more})


def comment(comment_id, words, who, media="post-1", **more):
    return {"id": comment_id, "text": words, "from": {"id": who, "username": f"user{who}"}, "media": {"id": media}, **more}


async def run():
    if "openping_tests_" not in settings.database_url:
        raise RuntimeError("Use a fresh openping_tests_* database")
    settings.inbox_media_dir = tempfile.mkdtemp(prefix="openping-instagram-flows-")
    settings.instagram_enabled, settings.public_api_url = True, "https://api.example.test"
    await init_db()
    [actor] = await create("shop@example.test")
    await workspace.own(engine, actor)
    calls, answers, sent_ids = [], {}, iter(range(10_000))

    async def fake(self, method, path, **options):
        calls.append((method, path, options))
        answer = answers.get(path)
        if callable(answer):
            answer = await answer(options)
        if isinstance(answer, Exception):
            raise answer
        if answer is None and path.endswith("/messages"):
            body = options["json"]["recipient"]
            return {"recipient_id": body.get("id", "x"), "message_id": f"out-{next(sent_ids)}"}
        return answer if answer is not None else {"name": f"Person {path}", "username": f"user{path}"}

    answers.update({"me": {"user_id": IG, "username": "shop"}, "me/subscribed_apps": {"success": True}, f"{IG}/subscribed_apps": {"success": True}})

    async def deliver(payload):
        raw = json.dumps(payload).encode()
        return await ingress.process_batch([{"id": new_id(), "received_at": utcnow().isoformat(), "account": account["id"],
                                             "digest": hashlib.sha256(raw).hexdigest(), "body": base64.b64encode(raw).decode()}])

    def out():
        """What people were sent: (comment or person, message), and public replies."""
        return [(next(iter(o["json"]["recipient"].values())), o["json"]["message"]) if p.endswith("/messages") else (p.removesuffix("/replies"), o["params"]["message"])
                for m, p, o in calls if m == "POST" and p.endswith(("/messages", "/replies"))]

    async def until(count, seconds=10):
        """Waits for that many sends, then a little longer for one too many."""
        for _ in range(seconds * 20):
            if len(out()) >= count:
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.4)
        return out()

    transport = httpx.ASGITransport(app=app)
    cookies = {settings.jwt_cookie_name: await login_cookie(actor)}
    async with await WorkflowEnvironment.start_local() as env, \
            Worker(env.client, task_queue=FLOW_TASK_QUEUE, workflows=[FlowWorkflow],
                   activities=[register_wait, clear_wait, last_inbound, *ACTIVITIES]), \
            httpx.AsyncClient(transport=transport, base_url="https://api.example.test", cookies=cookies) as client:

        async def temporal():
            return env.client

        async def idle(flow_id=""):
            """No run (of this flow) is left going, so nothing more is sent."""
            for _ in range(100):
                if not [w async for w in env.client.list_workflows("ExecutionStatus = 'Running'") if w.id.startswith(f"flow-{flow_id}")]:
                    return
                await asyncio.sleep(0.1)
            raise AssertionError("a run is still going")

        async def live(name, definition, **more):
            made = await client.post("/flows", json={"name": name, "channel": "instagram", "graph": definition, **more})
            assert made.is_success, made.text
            on = await client.patch(f"/flows/{made.json()['id']}", json={"status": "live"})
            assert on.status_code == 200, on.text
            return made.json()["id"]

        async def off(flow_id):
            assert (await client.patch(f"/flows/{flow_id}", json={"status": "draft"})).status_code == 200

        async def chat(person):
            async with AsyncSession(engine) as session:
                return (await session.exec(select(Conversation).join(ContactChannel, ContactChannel.id == Conversation.contact_channel_id)
                                           .where(ContactChannel.address == person))).first()

        with patch.object(Instagram, "request", fake), patch.object(instagram_flows, "get_client", temporal), \
                patch.object(sender.send_queue, "publish_replies", AsyncMock()), patch.object(hooks, "before_send", AsyncMock()):
            account = (await client.post("/instagram/accounts", json={"access_token": "t", "app_secret": "s"})).json()

            # -- building
            listed = (await client.get("/flows/meta/accounts")).json()
            check("the builder lists the account", [(a["channel"], a["name"]) for a in listed] == [("instagram", "shop")])
            answers[f"{IG}/media"] = answers["me/media"] = {"data": [{"id": "post-1", "caption": "Kurta", "media_type": "IMAGE", "media_url": "https://cdn.test/1.jpg",
                                                                       "permalink": "https://instagram.com/p/1"}]}
            posts = await client.get(f"/flows/meta/instagram-posts?account_id={account['id']}")
            check("and its posts", posts.status_code == 200 and posts.json()["posts"][0]["id"] == "post-1")
            check("but no one else's", (await client.get(f"/flows/meta/instagram-posts?account_id={new_id()}")).status_code == 404)
            comment_flow = graph(
                node("t", "ig_comment_trigger", match="keywords", keywords=["price"], where="chosen", posts=[{"id": "post-1"}]),
                node("pub", "ig_comment_reply", texts=["Sent you a DM!"]),
                node("dm", "ig_private_reply", text="Hi! Which size? About: {{trigger.text}}", save_as="size"),
                node("quick", "ig_quick_replies", text="{{vars.size}} it is. Chat on WhatsApp?",
                     replies=[{"key": "y", "title": "Yes"}, {"key": "n", "title": "No"}]),
                node("wa", "ig_whatsapp", text="Tap below", phone="+91 98000 00000", message="PRICE"),
                node("bye", "ig_text", text="No problem"),
                node("sorry", "ig_comment_reply", texts=["Please DM us"]),
                edges=[("t", "out", "pub"), ("pub", "out", "dm"), ("dm", "answered", "quick"), ("dm", "error", "sorry"),
                       ("quick", "y", "wa"), ("quick", "n", "bye"), ("quick", "other", "bye")])
            wrong = graph(node("t", "ig_comment_trigger"), node("m", "ig_text", text="x"), edges=[("t", "out", "m")])
            draft = (await client.post("/flows", json={"name": "early", "channel": "instagram", "graph": wrong})).json()
            check("a flow Instagram wouldn't allow can be saved, not switched on", draft["problems"]
                  and (await client.patch(f"/flows/{draft['id']}", json={"status": "live"})).status_code in (400, 409, 422))
            check("a flow can't name someone else's account", (await client.post("/flows", json={
                "name": "x", "channel": "instagram", "graph": wrong, "account_id": new_id()})).status_code == 422)
            mine = await live("Comments", comment_flow, account_id=account["id"])

            # -- a comment, through to WhatsApp
            calls.clear()
            await deliver(webhook(comments=[comment("c1", "Price please?", "501")]))
            first = await until(2)
            check("a comment gets a public reply and a DM", first == [
                ("c1", "Sent you a DM!"), ("c1", {"text": "Hi! Which size? About: Price please?"})])
            thread = await chat("501")
            shown = (await client.get(f"/inbox/conversations/{thread.id}/messages")).json()["messages"]
            check("the DM is in the inbox, before they ever wrote", len(shown) == 1 and shown[0]["state"] == "SENT" and thread.last_inbound_at is None)
            await deliver(webhook(comments=[comment("c1", "Price please?", "501")]))
            check("the same comment delivered again does nothing", len(await until(3, 1)) == 2)
            await deliver(webhook(comments=[comment("c2", "price", "501", media="post-2"), comment("c3", "lovely", "501"),
                                            comment("c4", "price", IG), comment("c5", "price", "501", parent_id="c1")]))
            check("nor do another post, no keyword, our own comment, or a reply under a comment", len(await until(3, 1)) == 2)
            await deliver(webhook(said("in-1", "Large", "501")))
            quick = (await until(3))[-1]
            check("their answer goes on to the next step, saved", quick[0] == "501" and quick[1]["text"] == "Large it is. Chat on WhatsApp?")
            await deliver(webhook(said("in-2", "Yes", "501", quick_reply={"payload": quick[1]["quick_replies"][0]["payload"]})))
            button = (await until(4))[-1][1]["attachment"]["payload"]["buttons"][0]
            words = unquote(button["url"].split("text=")[1])
            check("the tap follows its button, to WhatsApp with a message ready", button["type"] == "web_url"
                  and button["url"].startswith("https://wa.me/919800000000?text=") and words.startswith("PRICE #"))
            await idle()

            # -- who sends that message on WhatsApp is the same person
            async with AsyncSession(engine, expire_on_commit=False) as session:
                org = (await session.get(ChannelAccount, account["id"])).org_id
                buyer = Contact(org_id=org, name="Asha Rao", phone={"country_code": "91", "number": "9811111111"}, created_by=actor)
                stranger = Contact(org_id=org, name="Ravi", phone={"country_code": "91", "number": "9822222222"}, created_by=actor)
                session.add_all([buyer, stranger])
                await session.commit()
                other = await contact_links.claim(session, new_id(), "919811111111", words)
                check("another workspace can't use the code", other == words)
                check("the flow reads the message without its code", await contact_links.claim(session, org, "919811111111", words) == "PRICE")
                check("their two contacts are now one", (await chat("501")).contact_id == buyer.id)
                await session.refresh(buyer)
                check("which has both names", (buyer.name, buyer.instagram_username) == ("Asha Rao", "user501"))
                await contact_links.claim(session, org, "919822222222", words)
                check("a forwarded message joins no one else", (await chat("501")).contact_id == buyer.id)
                check("an unknown code is left alone", await contact_links.claim(session, org, "919822222222", "order #ABCDEFGH") == "order #ABCDEFGH")
                old = await session.get(ContactLink, words.split("#")[1])
                old.used_at, old.expires_at = None, utcnow() - timedelta(minutes=1)
                session.add(old)
                await session.commit()
                await contact_links.claim(session, org, "919822222222", words)
                check("nor does an old one", (await chat("501")).contact_id == buyer.id)

            # -- a DM Meta refuses
            calls.clear()

            async def refuse(options):
                if "comment_id" in options["json"]["recipient"]:
                    return InstagramError(400, {"error": {"message": "Comment is too old", "code": 100}})
                return {"message_id": "x"}
            answers[f"{IG}/messages"] = answers["me/messages"] = refuse
            await deliver(webhook(comments=[comment("c6", "price", "502")]))
            check("a refused DM takes the error path, tried once", [w for _, w in await until(3)] == [
                "Sent you a DM!", {"text": "Hi! Which size? About: price"}, "Please DM us"])
            answers.pop(f"{IG}/messages"), answers.pop("me/messages")
            await idle()

            async def lost(options):
                raise InstagramError(502, {"error": {"message": "timeout"}}, retryable=False, maybe_sent=True)
            answers[f"{IG}/messages"] = answers["me/messages"] = lost
            calls.clear()
            await deliver(webhook(comments=[comment("c7", "price", "503")]))
            check("a DM that may have arrived isn't sent again", len(await until(4, 2)) == 3)
            answers.pop(f"{IG}/messages"), answers.pop("me/messages")
            await idle()
            await off(mine)

            # -- DMs: follow check, default reply, hand to the team
            handover = await live("Handover", graph(
                node("t", "keyword_trigger", keywords=["discount"]), node("f", "ig_follow_check"), node("yes", "ig_text", text="Code: FOLLOW10"),
                node("no", "ig_text", text="Follow us first"), node("team", "ig_handoff", pause="1h"),
                edges=[("t", "out", "f"), ("f", "yes", "yes"), ("f", "no", "no"), ("yes", "out", "team")]))
            default = await live("Default", graph(node("t", "ig_default_trigger"), node("m", "ig_text", text="We'll be right back, {{contact.name}}"),
                                                  edges=[("t", "out", "m")]))
            calls.clear()
            await deliver(webhook(said("d1", "discount?", "601")))
            check("someone who doesn't follow us is told to", await until(1) == [("601", {"text": "Follow us first"})])
            await deliver(webhook(said("d2", "hello", "601"), said("d3", "anyone?", "601")))
            check("what no flow takes gets the default reply, once a day", (await until(2, 3))[1:] == [("601", {"text": "We'll be right back, Person 601"})])
            answers["602"] = {"name": "Mira", "username": "mira", "is_user_follow_business": True}
            calls.clear()
            await deliver(webhook(said("d4", "discount", "602")))
            check("a follower gets the code", await until(1) == [("602", {"text": "Code: FOLLOW10"})])
            await idle()
            await deliver(webhook(said("d5", "discount", "602")))
            held = await chat("602")
            check("then the team has the chat: flows stay out", len(await until(2, 1)) == 1 and held.flows_paused_until > utcnow() + timedelta(minutes=55))
            row = next(c for c in (await client.get("/inbox/conversations")).json()["conversations"] if c["id"] == held.id)
            check("the inbox says so", row["flows_paused_until"])
            back = await client.post(f"/inbox/conversations/{held.id}/resume-flows")
            await deliver(webhook(said("d6", "discount", "602")))
            check("and can let them back in", back.json()["flows_paused_until"] is None and len(await until(2)) == 2)
            await idle()

            # -- the team steps in while a flow waits
            await off(handover)
            await off(default)
            ask = await live("Ask", graph(node("t", "keyword_trigger", keywords=["order"]), node("q", "ig_question", text="Order number?"),
                                          node("a", "ig_text", text="Thanks"), node("z", "ig_text", text="Still there?"),
                                          edges=[("t", "out", "q"), ("q", "answered", "a"), ("q", "timeout", "z")]))
            calls.clear()
            await deliver(webhook(said("o1", "order", "701"), said("o2", "order", "702")))
            await until(2)
            mine_chat = await chat("701")
            replied = await client.post(f"/inbox/conversations/{mine_chat.id}/messages", json={"type": "text", "text": "Hi, I'm Neha"})
            check("a teammate can reply", replied.status_code in (200, 201, 202))
            async with AsyncSession(engine, expire_on_commit=False) as session:
                queued = (await session.execute(text("SELECT id FROM messages WHERE conversation_id = :c AND direction = 'OUT' AND status = 'QUEUED'"),
                                                {"c": mine_chat.id})).scalars().all()
            stopped = await chat("701")
            await deliver(webhook(event(IG, recipient={"id": "702"}, message={"mid": "app-1", "text": "Typed in the app", "is_echo": True})))
            app_side = await chat("702")
            check("a reply from the inbox or from the Instagram app takes the chat over",
                  bool(queued) and stopped.flows_stopped_at is not None and app_side.flows_stopped_at is not None)
            calls.clear()
            await deliver(webhook(said("o3", "12345", "701"), said("o4", "12345", "702")))
            check("the waiting flow doesn't answer over them", await until(1, 1) == [])
            late = InstagramStepInput(account["id"], "701", "ig_text", {"text": "Still there?"}, started_at=(stopped.flows_stopped_at - timedelta(minutes=1)).isoformat())
            late.comment_id, late.properties = "c0", {"text": "Still there?", "texts": ["Still there?"], "pause": "7d"}
            for step in (send_instagram_step, reply_to_comment, follows_us, hand_to_team, may_go_on):
                try:
                    await ActivityEnvironment().run(step, late)
                    raise AssertionError(f"{step.__name__} ran after the team took over")
                except ApplicationError as error:
                    check(f"nor does it once it stops waiting ({step.__name__})", error.type == "Stopped" and out() == []
                          and (await chat("701")).flows_paused_until == stopped.flows_paused_until)
            await deliver(webhook(said("o5", "order", "703")))
            await until(1)
            flow_chat = await chat("703")
            copy = next(m for m in (await client.get(f"/inbox/conversations/{flow_chat.id}/messages")).json()["messages"] if m["direction"] == "OUT")
            await deliver(webhook(event(IG, recipient={"id": "703"}, message={"mid": copy["provider_message_id"], "text": "Order number?", "is_echo": True})))
            check("a flow's own message coming back isn't a takeover", (await chat("703")).flows_stopped_at is None)
            await deliver(webhook(said("o6", "777", "703")))
            check("so it goes on", (await until(2))[-1] == ("703", {"text": "Thanks"}))
            await off(ask)

            # -- a comment while the team has the chat, and several from one person
            again = await live("Again", graph(node("t", "ig_comment_trigger"), node("dm", "ig_private_reply", text="Reply YES"),
                                              node("a", "ig_text", text="Details"), edges=[("t", "out", "dm"), ("dm", "answered", "a")]))
            nothing = await live("Nothing", graph(node("t", "ig_default_trigger", every="message"), node("m", "ig_text", text="Default"), edges=[("t", "out", "m")]))
            check("the team still has this chat", (await chat("701")).flows_paused_until > utcnow())
            calls.clear()
            for n in range(3):
                await deliver(webhook(comments=[comment(f"r{n}", "price", "701")]))
                await until(n + 1)
            await deliver(webhook(said("y1", "YES", "701")))
            check("their answer to a comment's DM goes on, though the team has the chat", (await until(4))[3:] == [("701", {"text": "Details"})])
            await idle(again)
            await deliver(webhook(said("y2", "thanks", "701")))
            check("and only once: the other two comments' flows are over", len(await until(5, 1)) == 4)

            calls.clear()
            await deliver(webhook(comments=[comment("ad1", "price", "704")]))
            await until(1)
            await deliver(webhook(said("ad2", "YES", "704", referral={"source": "ADS", "ad_id": "9"})))
            check("an answer that comes with an ad no flow takes is still an answer", (await until(2))[1:] == [("704", {"text": "Details"})])
            await idle(again)

            real = instagram_flows.matching

            async def broken(flows, event):
                if event["from"] == "705":
                    raise RuntimeError("broken flow")
                return await real(flows, event)
            calls.clear()
            with patch.object(instagram_flows, "matching", broken):
                await deliver(webhook(said("b1", "hi", "705"), said("b2", "hi", "706")))
                check("one event's failure doesn't stop the others", await until(1) == [("706", {"text": "Default"})])
            await off(again)
            await off(nothing)

            # -- links, ads and stories
            await live("Link", graph(node("t", "ig_ref_trigger", refs=["diwali"]), node("m", "ig_text", text="Here's the sale"), edges=[("t", "out", "m")]))
            await live("Mention", graph(node("t", "ig_story_mention_trigger"), node("m", "ig_text", text="Thanks for the mention"), edges=[("t", "out", "m")]))
            async with AsyncSession(engine) as session:
                await session.execute(text("UPDATE conversations SET last_inbound_at = now() - interval '3 days' WHERE id = :i"), {"i": flow_chat.id})
                await session.commit()
            calls.clear()
            await deliver(webhook(event("703", referral={"ref": "diwali", "source": "SHORTLINK", "type": "OPEN_THREAD"})))
            check("opening our link starts its flow, and the 24 hours again", await until(1) == [("703", {"text": "Here's the sale"})])
            answers["802"] = InstagramError(403, {"error": {"message": "No consent yet"}})
            await deliver(webhook(event("802", referral={"ref": "diwali", "source": "SHORTLINKS", "type": "OPEN_THREAD"})))
            check("also for someone from before the account was connected", (await until(2))[-1] == ("802", {"text": "Here's the sale"}))
            answers["802"] = {"name": "Zoya", "username": "zoya"}
            await deliver(webhook(said("z1", "hi", "802")))
            check("whose name shows once they write", (await chat("802")).profile_name == "Zoya")
            settings.instagram_enabled = False
            try:
                await ActivityEnvironment().run(hand_to_team, InstagramStepInput(account["id"], "802", "ig_handoff", {"pause": "7d"}))
                raise AssertionError("handed over while flows are off")
            except ApplicationError as error:
                check("a run left waiting ends once flows are off", error.type == "Stopped" and (await chat("802")).flows_paused_until is None)
            settings.instagram_enabled = True
            calls.clear()
            await deliver(webhook(event("801", message={"mid": "s1", "attachments": [{"type": "story_mention", "payload": {"url": "https://x.test/s"}}]})))
            check("a story mention is thanked", (await until(1))[-1] == ("801", {"text": "Thanks for the mention"}))

            # -- the questions and menu in a chat
            calls.clear()
            saved = await client.put(f"/instagram/accounts/{account['id']}/starters", json={
                "questions": ["What are your prices?"], "menu": [{"title": "Shop", "url": "https://shop.example.com"}, {"title": "Talk to us"}]})
            sent = [o["json"] for m, p, o in calls if p == "me/messenger_profile" and m == "POST"]
            check("starter questions and the menu are saved at Meta", saved.status_code == 200 and sent == [
                {"platform": "instagram", "ice_breakers": [{"call_to_actions": [{"question": "What are your prices?", "payload": "What are your prices?"}]}]},
                {"platform": "instagram", "persistent_menu": [{"locale": "default", "call_to_actions": [
                    {"type": "web_url", "title": "Shop", "url": "https://shop.example.com"}, {"type": "postback", "title": "Talk to us", "payload": "Talk to us"}]}]}])
            answers["me/messenger_profile"] = {"data": [sent[0]]}
            read = (await client.get(f"/instagram/accounts/{account['id']}/starters")).json()
            check("and read back", read["questions"] == ["What are your prices?"])
            check("five questions are too many", (await client.put(f"/instagram/accounts/{account['id']}/starters",
                                                                  json={"questions": list("abcde")})).status_code == 422)

            # -- Instagram switched off for this install
            settings.instagram_enabled = False
            calls.clear()
            await start_off(account, env)
            check("switched off, nothing starts", out() == [])
            settings.instagram_enabled = True
    print(f"{checks} Instagram flow checks passed")


async def start_off(account, env):
    event_ = {"kind": "referral", "id": "ref-x", "from": "703", "text": "", "payload": None, "timestamp": None, "referral": {"ref": "diwali"}}
    async with AsyncSession(engine, expire_on_commit=False) as session:
        await instagram_flows.start_instagram_flows(session, [(account["id"], event_)])
    await asyncio.sleep(0.5)


if __name__ == "__main__":
    asyncio.run(run())
