"""Inbox replies: staged into the number's Redis waiting list, sent by the number's RabbitMQ consumer
at most once each. Its state (queued, sending, Meta's outcome and statuses) is on its message row."""
import logging
from datetime import timedelta

import httpx
from fastapi import HTTPException
from instagram_sdk import Instagram, InstagramError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.repositories.contacts import ContactRepository
from app.services.contacts import ContactService
from app.core.db import engine
from app.core.settings import settings
from app.core import inbox_pending as pending
from app.schemas.inbox import FILES
from app.utils import allowance, inbox_status, public_files
from app.utils.inbox_status import storable
from app.core import queue as send_queue
from app.core.coordinator import sender_turn
from app.utils.pacing import pace
from app.utils.message_payload import MissingValue, build_components
from app.services.messages import MessageService
from app.models.channels import INSTAGRAM, WHATSAPP, InstagramConnection
from app.models.inbox import Message
from app.repositories.channels import ChannelRepository
from app.repositories.inbox import InboxRepository
from app.services.inbox import active_scope, changed, scoped_conversation, show, stable, template_snapshot
from app.models.templates import utcnow
from app.repositories.templates import TemplateRepository
from app.services.templates import TemplateService, with_sample_media
from app.core import whatsapp_client as whatsapp
from app import channels

logger = logging.getLogger(__name__)
# Meta downloads the message's files, up to 25 MB, before it answers.
SEND_TIMEOUT = 90.0


class Retry(Exception):
    """Not sent, and not the reply's fault (a dependency was down): try again later."""


async def validate(session, conversation, body):
    kind = body["type"]
    repo = InboxRepository(session)
    contacts = ContactService(ContactRepository(session))
    if conversation.channel == INSTAGRAM:
        return await validate_instagram(session, conversation, body)
    if kind not in channels.rules(WHATSAPP).sends or body.get("quick_replies") or body.get("asset_ids"):
        raise HTTPException(409, "This kind of message can't be sent on WhatsApp")
    waba, number, connection = await active_scope(session, phone_number_id=conversation.phone_number_id)
    configured = bool(connection and connection.access_token)
    if conversation.phone_number_id != number or conversation.waba_id != waba or not configured:
        raise HTTPException(409, "The original sender connection is unavailable")
    if not conversation.phone:
        raise HTTPException(409, "Replying to this phone-less identity is not yet supported")
    if await contacts.is_suppressed(conversation.waba_id, conversation.phone):
        raise HTTPException(409, "This destination is suppressed. A customer inquiry does not remove an opt-out.")
    if kind != "template" and (conversation.last_inbound_at is None or conversation.last_inbound_at <= utcnow() - timedelta(hours=24)):
        raise HTTPException(409, "The 24-hour reply window is closed. Choose an approved template.")
    if kind == "template":
        template = await TemplateService(TemplateRepository(session)).get(body.get("template_id"), fresh=True)
        if not template or template.waba_id != conversation.waba_id or template.status != "APPROVED":
            raise HTTPException(409, "Template is unavailable or no longer approved")
        if template.category == "MARKETING" and await contacts.marketing_stopped(conversation.waba_id, conversation.phone):
            raise HTTPException(409, "This person stopped marketing messages from you in WhatsApp. Choose a utility template.")
    if body.get("reply_to"):
        quote = await repo.get_message(body["reply_to"])
        if not quote or quote.conversation_id != conversation.id or quote.seq is None or quote.expired or not quote.provider_message_id:
            raise HTTPException(422, "Quoted message is unavailable in this conversation")
    if kind in {"image", "audio", "video", "document", "sticker"}:
        if not settings.inbox_media_enabled:
            raise HTTPException(409, "Attachment sending is not enabled")
        await usable_asset(repo, conversation, body.get("asset_id"), kind)
    if kind == "reaction":
        if not settings.inbox_reactions_enabled:
            raise HTTPException(409, "Reactions await verification for the pinned API version")
        quote = await repo.get_message(body.get("reply_to"))
        if not quote or quote.provider_at is None or quote.provider_at <= utcnow() - timedelta(days=30):
            raise HTTPException(422, "Reaction target is unavailable or older than 30 days")


async def usable_asset(repo, conversation, asset_id, kind):
    asset = await repo.get_asset(asset_id)
    if not asset or asset.account_id != conversation.account_id or asset.kind != kind or asset.state != "READY":
        raise HTTPException(422, "Attachment is not ready for this sender")
    if asset.message_id:
        owner = await repo.get_message(asset.message_id)
        if owner and owner.conversation_id != conversation.id:
            raise HTTPException(422, "Attachment belongs to another conversation")


def several(body) -> list[str]:
    """The files of a message that can hold more than one: its pictures, or its cards'."""
    return list(dict.fromkeys([*(body.get("asset_ids") or []), *(c["asset_id"] for c in body.get("cards") or [] if c.get("asset_id"))]))


async def validate_instagram(session, conversation, body):
    can, kind = channels.rules(INSTAGRAM), body["type"]
    if not settings.instagram_enabled or conversation.account.status != "active" \
            or await session.get(InstagramConnection, conversation.account_id) is None:
        raise HTTPException(409, "Reconnect this Instagram account to reply")
    if kind not in can.sends:
        raise HTTPException(409, "This kind of message can't be sent on Instagram")
    if conversation.last_inbound_at is None or conversation.last_inbound_at <= utcnow() - can.reply_window:
        raise HTTPException(409, "The 24-hour reply window is closed. They need to message you again first.")
    if kind == "text" and len(body["text"].encode()) > can.text_limit:
        raise HTTPException(422, f"Instagram messages can be up to {can.text_limit} bytes")
    if kind in FILES and body.get("text"):
        raise HTTPException(422, "Instagram files have no caption. Send the text as its own message.")
    repo = InboxRepository(session)
    assets = [(body["asset_id"], kind)] if body.get("asset_id") else [(ref, "image") for ref in several(body)]
    if assets and (off := channels.files_off(INSTAGRAM)):
        raise HTTPException(409, off)
    for asset_id, asset_kind in assets:
        await usable_asset(repo, conversation, asset_id, asset_kind)
    if body.get("reply_to"):
        target = await repo.get_message(body["reply_to"])
        if not target or target.conversation_id != conversation.id or target.expired or not target.provider_message_id:
            raise HTTPException(422, "That message is unavailable in this conversation")


async def build_instagram(session, conversation, body):
    payload = {"recipient": {"id": conversation.contact_channel.address}}
    target = await InboxRepository(session).get_message(body["reply_to"]) if body.get("reply_to") else None
    if body["type"] == "reaction":
        # An empty emoji takes the reaction back.
        payload["sender_action"] = "react" if body.get("emoji") else "unreact"
        payload["payload"] = {"message_id": target.provider_message_id, **({"reaction": body["emoji"]} if body.get("emoji") else {})}
    else:
        payload["message"] = instagram_message(body)
        if target:
            payload["reply_to"] = {"mid": target.provider_message_id}
    return payload


def instagram_message(body) -> dict:
    """Files are named by {"asset_id"}; `with_links` turns those into links when it is sent."""
    kind = body["type"]
    if kind == "text":
        replies = [{"content_type": "text", "title": title, "payload": title} for title in body.get("quick_replies") or []]
        return {"text": body["text"], **({"quick_replies": replies} if replies else {})}
    if kind == "image":
        images = [{"type": "image", "payload": {"asset_id": ref}} for ref in body.get("asset_ids") or [body["asset_id"]]]
        return {"attachments": images if len(images) > 1 else images[0]}
    if kind == "heart":
        return {"attachment": {"type": "like_heart"}}
    if kind == "post":
        return {"attachment": {"type": "MEDIA_SHARE", "payload": {"id": body["post"]["id"]}}}
    if kind == "buttons":
        template = {"template_type": "button", "text": body["text"], "buttons": [_button(b) for b in body["buttons"]]}
    elif kind == "carousel":
        template = {"template_type": "generic", "elements": [{
            "title": card["title"],
            **({"subtitle": card["subtitle"]} if card.get("subtitle") else {}),
            **({"image_url": {"asset_id": card["asset_id"]}} if card.get("asset_id") else {}),
            **({"default_action": {"type": "web_url", "url": card["url"]}} if card.get("url") else {}),
            **({"buttons": [_button(b) for b in card["buttons"]]} if card.get("buttons") else {}),
        } for card in body["cards"]]}
    else:
        return {"attachment": {"type": "file" if kind == "document" else kind, "payload": {"asset_id": body["asset_id"]}}}
    return {"attachment": {"type": "template", "payload": template}}


def _button(button) -> dict:
    # A tap comes back as a postback, whose title the thread shows.
    return {"title": button["title"], **({"type": "web_url", "url": button["url"]} if button.get("url")
                                         else {"type": "postback", "payload": button["title"]})}


async def with_links(session, value):
    """The request with each file's temporary public link. Made at sending, as links expire."""
    if isinstance(value, list):
        return [await with_links(session, item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if key == "asset_id":
            asset = await InboxRepository(session).get_asset(item)
            result["url"] = public_files.link(asset.id, asset.filename)
        elif key == "image_url":
            asset = await InboxRepository(session).get_asset(item["asset_id"])
            result[key] = public_files.link(asset.id, asset.filename, public_files.CARD_FOR)
        else:
            result[key] = await with_links(session, item)
    return result


def instagram_snapshot(body) -> dict:
    """What the thread shows. The text is also the chat list's preview and what a quote of it says."""
    kind, text = body["type"], body.get("text", "")
    if kind == "text" and body.get("quick_replies"):
        return {"type": kind, "text": text, "parts": {"buttons": body["quick_replies"]}}
    if kind == "buttons":
        return {"type": kind, "text": text, "parts": {"buttons": [b["title"] for b in body["buttons"]]}}
    if kind == "carousel":
        return {"type": kind, "text": " · ".join(card["title"] for card in body["cards"]), "cards": body["cards"]}
    if kind == "post":
        return {"type": kind, "text": body["post"]["caption"] or "Shared a post", "link": body["post"]["url"]}
    if kind == "reaction":
        text = f"Reacted {body['emoji']}" if body.get("emoji") else "Removed a reaction"
    elif kind == "heart":
        text = "❤️"
    elif kind in FILES:
        text = f"{len(body['asset_ids'])} images" if len(body.get("asset_ids") or []) > 1 else kind.capitalize()
    return {"type": kind, "text": text}


async def build_dispatch(session, conversation, body):
    if conversation.channel == INSTAGRAM:
        return await build_instagram(session, conversation, body)
    kind = body["type"]
    payload = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": conversation.phone, "type": kind}
    if body.get("reply_to"):
        quote = await InboxRepository(session).get_message(body["reply_to"])
        if kind == "reaction":
            payload["reaction"] = {"message_id": quote.provider_message_id, "emoji": body.get("emoji", "")}
        else:
            payload["context"] = {"message_id": quote.provider_message_id}
    if kind == "text":
        payload["text"] = {"body": body["text"], "preview_url": False}
    elif kind == "template":
        template = await TemplateService(TemplateRepository(session)).get(body["template_id"])
        contact = await ContactService(ContactRepository(session)).get(conversation.contact_id) if conversation.contact_id else None
        try:
            components = build_components(template.components, body.get("variables") or {}, contact, {})
        except (MissingValue, AttributeError) as error:
            raise HTTPException(422, str(error)) from error
        payload["template"] = {"name": template.name, "language": {"code": template.language}, "components": components}
    elif kind != "reaction":
        # The provider ID is resolved at dispatch from the stable asset reference.
        payload[kind] = {"asset_id": body["asset_id"]}
        if body.get("text") and kind in {"image", "video", "document"}:
            payload[kind]["caption"] = body["text"]
    return payload


async def stage(session, cid, actor, body):
    """Store the reply and add it to the number's waiting list."""
    if not settings.inbox_replies_enabled:
        raise HTTPException(409, "Replies are not enabled for this deployment")
    repo = InboxRepository(session)
    conversation = await scoped_conversation(session, cid)
    await validate(session, conversation, body)
    if body["type"] == "template":
        template = await TemplateService(TemplateRepository(session)).get(body["template_id"])
        try:
            # Resolved once here, so the stored request rebuilds to the same dispatch later.
            body = {**body, "variables": await with_sample_media(template, body.get("variables"), conversation.phone_number_id)}
        except MissingValue as error:
            raise HTTPException(422, str(error)) from error
    dispatch = await build_dispatch(session, conversation, body)  # reject bad template values before storing
    if body.get("resend_of"):
        # Held to commit, so two tabs can't both resend the same reply.
        await repo.lock_conversation(cid)
        if await repo.resent([body["resend_of"]]):
            raise HTTPException(409, "This reply was already sent again")
        previous = await repo.get_message(body["resend_of"])
        state = previous.status if previous and previous.conversation_id == cid else None
        if state == "FAILED" and not inbox_status.resendable(previous.status_event):
            raise HTTPException(409, "This reply would fail again. Check the reason under it.")
        if state != "FAILED" and (state != "UNKNOWN" or not body.get("confirm_duplicate_risk")):
            raise HTTPException(409, "An unknown resend requires explicit duplicate-risk confirmation")
    message = Message(conversation_id=cid, account_id=conversation.account_id, direction="OUT",
                      status="QUEUED", status_event={"status": "QUEUED"}, resend_of=body.get("resend_of"))
    shown = {"type": body["type"], "text": body.get("text", "")}
    if body["type"] == "template":
        template = await TemplateService(TemplateRepository(session)).get(body["template_id"])
        shown = template_snapshot(template.components, dispatch["template"].get("components", []), template.name)
    elif conversation.channel == INSTAGRAM:
        shown = instagram_snapshot(body)
    assets = several(body)
    message.content = storable({**shown, "sent_by": actor, "request": body, "dispatch": dispatch,
                                "reply_to": body.get("reply_to"), "asset_id": body.get("asset_id"), **({"asset_ids": assets} if assets else {})})
    repo.add(message)
    await repo.flush()
    await show(session, message)
    for asset_id in [body["asset_id"]] if body.get("asset_id") else assets:
        asset = await repo.get_asset(asset_id)
        if asset.message_id is None:
            asset.message_id = message.id
        # Reusing an attachment retains it for the new message's own horizon.
        asset.created_at = max(asset.created_at, message.created_at)
        repo.add(asset)
    # What takes turns sending: a WhatsApp number (shared with broadcasts), or an Instagram account.
    number = conversation.phone_number_id or conversation.account_id
    await repo.commit()
    try:
        await pending.add(number, message.id)
    except pending.RedisError as error:
        await fail(session, message.id, "The reply could not be queued. Send it again.")
        raise RuntimeError("Reply waiting list unavailable") from error
    await send_queue.publish_replies(number)
    return message


async def set_status(session, mid, event, *, provider_message_id=None):
    """Record a step of a reply's sending and tell open inboxes. Commits."""
    repo = InboxRepository(session)
    # Conversation first, then the message: the order `show` takes them in.
    message = await repo.get_message(mid)
    conversation = await repo.lock_conversation(message.conversation_id)
    message = await repo.get_message(mid, for_update=True)
    if provider_message_id:
        route(message, provider_message_id)
    inbox_status.advance(message, storable(event))
    repo.add(message)
    await changed(session, conversation)
    await repo.commit()


async def fail(session, mid, reason):
    """Record a reply that will never be sent, with the reason the thread shows."""
    await set_status(session, mid, {"status": "FAILED", "error": reason})


def route(message, wamid):
    """Bind the reply to its Meta ID; the unique key per account stops two messages sharing one."""
    if message.provider_message_id and message.provider_message_id != wamid:
        raise ValueError("Provider identifier conflicts with a different message")
    message.provider_message_id = wamid


async def apply_status(session, waba, number, item, received_at):
    """A WhatsApp delivery status. False when it isn't an inbox reply's."""
    callback = str(item.get("biz_opaque_callback_data", ""))
    repo = InboxRepository(session)
    account = await ChannelRepository(session).find(WHATSAPP, number)
    message = None
    if callback.startswith("inbox:v1:"):
        parts = callback.split(":")
        # Replies sent before attempts were dropped carry a fifth, ignored part.
        if len(parts) not in {4, 5}:
            raise ValueError("Invalid inbox callback")
        cid, mid = parts[2], parts[3]
        message = await repo.get_message(mid)
        if not message:
            raise ValueError("Unknown inbox callback")
        if message.conversation_id != cid or account is None or message.account_id != account.id:
            raise ValueError("Foreign inbox callback")
    elif account is not None:
        # No callback data: match the reply by the Meta ID its acceptance stored.
        message = await repo.find_message(account.id, str(item.get("id", "")), direction="OUT")
    if not message or message.direction != "OUT":
        return False
    if message.expired:
        return True
    wamid = item.get("id")
    if not isinstance(wamid, str) or not wamid:
        raise ValueError("Status lacks provider identifier")
    conversation = await repo.lock_conversation(message.conversation_id)
    if item.get("recipient_id") and str(item["recipient_id"]) != conversation.phone:
        raise ValueError("Status recipient does not match its conversation")
    message = await repo.get_message(message.id, for_update=True)
    route(message, wamid)
    applied = inbox_status.advance(message, storable(item))
    repo.add(message)
    if applied:
        await changed(session, conversation)
    return True


async def send_replies(number):
    """A RabbitMQ reply job: send the number's waiting replies under its sender turn. A busy turn
    leaves them waiting; broadcast slices send waiting replies first."""
    async with sender_turn(number) as held:
        if held:
            await drain(number)


async def drain(number):
    """Caller holds the number's sender turn. Sends waiting replies, oldest first; returns how many."""
    if not settings.inbox_replies_enabled:
        return 0
    # Only the turn's holder sends, so a reply already marked sending was interrupted mid-call.
    for mid in await pending.interrupted(number):
        await settle_interrupted(mid)
        await pending.done(number, mid)
    sent = 0
    async with httpx.AsyncClient(timeout=30) as client:
        while mid := await pending.take(number):
            try:
                await send(mid, client=client)
            except Retry as error:
                logger.warning("Reply %s not sent yet (%s); it stays waiting", mid, error.__cause__ or error)
                await pending.put_back(number, mid)
                break
            except Exception:
                # After the Meta call: the outcome wasn't recorded. The next drain marks it UNKNOWN.
                logger.exception("Recording reply %s failed", mid)
                break
            await pending.done(number, mid)
            sent += 1
    return sent


async def settle_interrupted(mid):
    async with AsyncSession(engine, expire_on_commit=False) as session:
        message = await InboxRepository(session).get_message(mid)
        if message and not message.expired:
            await set_status(session, mid, {"status": "UNKNOWN", "error": "Interrupted send; Meta may have received it.", "at": utcnow().isoformat()})


async def send(mid, *, client=None):
    """One reply, one Meta call at most. Raises Retry if it wasn't sent and can be tried again."""
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            repo = InboxRepository(session)
            message = await repo.get_message(mid)
            if message is None or message.expired:
                return
            conversation = await repo.get_conversation(message.conversation_id)
            if conversation.channel == INSTAGRAM:
                prepared = await prepare_instagram(session, message, conversation)
                ours, instagram_id = message.id, conversation.account.external_id
            else:
                prepared, instagram_id = None, None
            number, waba = conversation.phone_number_id, conversation.waba_id
            contact_id, phone = conversation.contact_id, conversation.phone
            if instagram_id is None:
                prepared = await prepare(session, message, conversation, client)
    except Exception as error:
        # Nothing reached Meta yet.
        raise Retry() from error
    if prepared is None:
        return
    if instagram_id is not None:
        await send_instagram(ours, instagram_id, *prepared, client=client)
        return
    payload, token, business_initiated = prepared
    sent_at = utcnow()
    state, response, reason, wamid = "UNKNOWN", {}, None, None
    try:
        response = await MessageService().send(payload, phone_number_id=number, client=client, access_token=token)
        messages = response.get("messages")
        wamid = messages[0].get("id") if isinstance(messages, list) and messages and isinstance(messages[0], dict) else None
        state = "ACCEPTED" if isinstance(wamid, str) and wamid else "UNKNOWN"
    except whatsapp.MetaApiError as error:
        response, reason = {"error": error.payload, "http_status": error.status_code}, error.message
        state = "FAILED" if 400 <= error.status_code < 500 and error.status_code != 408 and error.code is not None else "UNKNOWN"
    except Exception as error:
        response = {"error": type(error).__name__}
    async with AsyncSession(engine, expire_on_commit=False) as session:
        # A top-level error is what the thread shows under a failed reply.
        await set_status(session, mid, {"status": state, "response": response, **({"error": reason} if reason else {})},
                         provider_message_id=wamid if state == "ACCEPTED" else None)
    if state == "ACCEPTED" and business_initiated:
        from app.core import clickhouse
        await clickhouse.insert("inbox_template_usage", [{"message_id": mid, "waba_id": waba, "phone_number_id": number,
            "contact_id": contact_id, "destination": phone, "created_at": sent_at}])


async def prepare_instagram(session, message, conversation):
    """Recheck the reply; (payload, token), or None if it failed (recorded) instead."""
    content, mid = message.content, message.id
    if not content:
        await fail(session, mid, "The reply's content is unavailable")
        return None
    try:
        await validate(session, conversation, content["request"])
    except HTTPException as error:
        await fail(session, mid, error.detail)
        return None
    token = (await session.get(InstagramConnection, conversation.account_id)).access_token
    payload = await with_links(session, content["dispatch"])
    await set_status(session, mid, {"status": "IN_FLIGHT"})
    return payload, token


async def send_instagram(mid, account_id, payload, token, *, client=None):
    event, sent_id = {"status": "UNKNOWN"}, None
    try:
        response = await Instagram(token, account_id=account_id, client=client, timeout=SEND_TIMEOUT).send_message(payload)
        sent_id = response.get("message_id")
        # Instagram reports no delivery, only reads: what it accepted is sent.
        event = {"status": "SENT", "response": response}
    except InstagramError as error:
        event = {"status": "FAILED" if error.refused else "UNKNOWN", "error": error.message, "response": {"error": error.payload}}
    if event["status"] == "UNKNOWN":
        event["at"] = utcnow().isoformat()  # how long its copy is waited for: see InboxRepository.sending
    async with AsyncSession(engine, expire_on_commit=False) as session:
        # A reaction gets no message ID of its own.
        sent_id = sent_id if "message" in payload else None
        if sent_id or event["status"] == "FAILED":
            sent_id = await claim(session, mid, sent_id)
        await set_status(session, mid, event, provider_message_id=sent_id)


async def claim(session, mid, sent_id):
    """Give the reply the ID Meta answered with (None: refused); returns the one to record. The caller commits.
    A copy that came first may have given it another's: one sent from the Instagram app meanwhile."""
    repo = InboxRepository(session)
    conversation = await repo.lock_conversation((await repo.get_message(mid)).conversation_id)
    message = await repo.get_message(mid, for_update=True)
    theirs = message.provider_message_id
    twin = await repo.find_message(message.account_id, sent_id) if sent_id else None
    if theirs is None:
        # Ours came back first, but couldn't be told from one sent from the app.
        return None if twin else sent_id
    if theirs == sent_id:
        return sent_id
    message.provider_message_id = None
    repo.add(message)
    await repo.flush()
    if twin:
        # Ours was shown as the app's: that row is the app's from now on.
        twin.provider_message_id = theirs
        repo.add(twin)
    else:
        kind = message.type if message.type in FILES else "text"
        app = Message(id=stable("echo", message.account_id, theirs, 0), conversation_id=conversation.id, account_id=message.account_id,
                      provider_message_id=theirs, direction="OUT")
        app.content = {"type": kind, "text": "" if kind in FILES else "Sent from Instagram", "sent_from": "instagram"}
        inbox_status.advance(app, {"status": "SENT", "id": theirs})
        repo.add(app)
        await repo.flush()
        await show(session, app)
    await repo.flush()
    return sent_id


async def prepare(session, message, conversation, client):
    """Recheck the reply and build its Meta request; None if it failed (recorded) instead."""
    content, mid, number = message.content, message.id, conversation.phone_number_id
    if not content:
        await fail(session, mid, "The reply's content is unavailable")
        return None
    try:
        await validate(session, conversation, content["request"])
        if content["type"] == "template":
            # Do not silently send an edited template in place of the staged snapshot.
            current = await build_dispatch(session, conversation, content["request"])
            if current != content["dispatch"]:
                raise HTTPException(409, "Template changed after this reply was queued")
    except HTTPException as error:
        await fail(session, mid, error.detail)
        return None
    business_initiated = content["type"] == "template" and (conversation.last_inbound_at is None or conversation.last_inbound_at <= utcnow() - timedelta(hours=24))
    if business_initiated:
        room = await allowance.check(number, 1)
        if room.status in {"wait", "over"}:
            await fail(session, mid, "The number's daily limit for business-initiated messages is reached. Send it again later.")
            return None
    repo = InboxRepository(session)
    _, _, connection = await active_scope(session, phone_number_id=number)
    token = connection.access_token if connection else ""
    payload = dict(content["dispatch"])
    if content.get("asset_id"):
        from app.utils.inbox_media import provider_upload
        asset = await repo.get_asset(content["asset_id"])
        try:
            provider_id = await provider_upload(asset, client=client, access_token=token)
        except (ValueError, whatsapp.MetaApiError) as error:
            if isinstance(error, whatsapp.MetaApiError) and error.retryable:
                raise
            await fail(session, mid, "The attachment could not be prepared for sending")
            return None
        payload[content["type"]] = {k: v for k, v in payload[content["type"]].items() if k != "asset_id"}
        payload[content["type"]]["id"] = provider_id
    speed = await pace(number)
    await speed.limiter.acquire()
    # Pacing waits can outlive admission permission.
    await repo.refresh(conversation)
    try:
        await validate(session, conversation, content["request"])
    except HTTPException as error:
        await fail(session, mid, error.detail)
        return None
    await set_status(session, mid, {"status": "IN_FLIGHT"})
    payload["biz_opaque_callback_data"] = f"inbox:v1:{conversation.id}:{mid}"
    return payload, token, business_initiated
