import json
import re
import calendar
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid5

import httpx
from fastapi import HTTPException
from instagram_sdk import Instagram, InstagramError
from jwt import InvalidTokenError
from sqlalchemy.orm.attributes import set_committed_value
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import clickhouse
from app.core import inbox_pending as pending
from app.core.db import engine
from app.core.security import decode_access_token
from app.repositories.contacts import ContactRepository
from app.services.contacts import ContactService
from app.core.settings import settings
from app.models.channels import INSTAGRAM, WHATSAPP, ContactChannel, InstagramConnection
from app.models.inbox import Conversation, MediaAsset, Message
from app.repositories import reports
from app.repositories.channels import ChannelRepository
from app.utils import inbox_status
from app.utils.inbox_status import storable
from app.repositories.inbox import InboxRepository
from app.repositories.sessions import SessionRepository
from app.repositories.users import UserRepository
from app.models.templates import utcnow
from app.core.whatsapp_connection import active_scope, configured, uses_environment


async def inbox_session():
    from app.core.db import engine
    from sqlmodel.ext.asyncio.session import AsyncSession
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session

MEDIA_TYPES = {"image", "audio", "video", "document", "sticker"}


def stable(*parts):
    return str(uuid5(NAMESPACE_URL, json.dumps(parts)))


def retention_cutoff(now=None):
    now = now or utcnow()
    months = now.year * 12 + now.month - 1 - 13
    year, month0 = divmod(months, 12)
    return now.replace(year=year, month=month0 + 1, day=min(now.day, calendar.monthrange(year, month0 + 1)[1]))


def provider_time(value, received_at):
    try:
        when = datetime.fromtimestamp(int(value), timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    # Future or invalid timestamps are retained in content, never permissions.
    return when if datetime(2000, 1, 1, tzinfo=timezone.utc) <= when <= received_at else None


def _actor(account):
    """Who a contact made by an inbound message is recorded under."""
    return settings.inbox_contact_actor_id if account.channel == WHATSAPP and uses_environment() else account.connected_by


async def contact_for(session, account, phone, profile_name, create=True):
    """The number's contact, made if missing unless create=False."""
    contact = await ContactService(ContactRepository(session)).get_or_create_by_phone(
        account.org_id, phone, profile_name or phone, _actor(account) if create else None)
    return contact.id if contact else None


async def conversation_for(session, account, address, profile_name="", *, create_contact=True):
    """This account's chat with a customer's address on its channel, made on their first message."""
    if not address or len(address) > 256:
        raise ValueError("Missing or invalid sender identity")
    address = storable(address)
    repo, channels = InboxRepository(session), ChannelRepository(session)
    # Two of the organization's accounts can meet the same person at once.
    await repo.lock("identity", account.org_id, account.channel, address)
    # Instagram's IDs for people mean nothing outside the account they wrote to.
    scope = None if account.channel == WHATSAPP else account.id
    theirs = await channels.find_address(account.org_id, account.channel, address, scope)
    known = theirs is not None
    theirs = theirs or ContactChannel(org_id=account.org_id, channel=account.channel, address=address, account_id=scope)
    if not known and theirs.phone is None and account.whatsapp:
        # A chat from before addresses were kept, whose ID was made from the hidden sender ID.
        old = await repo.get_conversation(stable("conversation", account.whatsapp.waba_id, account.external_id, "opaque", address))
        if old is not None and old.account_id == account.id:
            old.contact_channel.address = address
            repo.add(old.contact_channel)
            return old
    if theirs.phone and theirs.contact_id is None:
        theirs.contact_id = await contact_for(session, account, theirs.phone, profile_name, create_contact)
    repo.add(theirs)
    await repo.flush()
    conversation = await repo.between(account.id, theirs.id)
    if conversation is None:
        conversation = Conversation(account_id=account.id, contact_channel_id=theirs.id, profile_name=storable(profile_name)[:256])
        conversation.account, conversation.contact_channel = account, theirs
        repo.add(conversation)
        await repo.flush()
    elif not conversation.profile_name and profile_name:
        conversation.profile_name = storable(profile_name)[:256]
        repo.add(conversation)
    return conversation


async def visible_accounts(session):
    return await ChannelRepository(session).visible()


async def scoped_conversation(session, cid, *, for_update=False):
    accounts = [a.id for a in await visible_accounts(session)]
    conversation = await InboxRepository(session).find_visible(cid, accounts, for_update=for_update)
    if not conversation:
        raise HTTPException(404, "Conversation not found")
    return conversation


async def changed(session, conversation):
    repo = InboxRepository(session)
    await repo.flush()
    set_committed_value(conversation, "revision", await repo.bump_revision(conversation.id))
    await repo.notify(conversation.account_id)


# How long flows stay out of an Instagram chat after someone on the team writes in it.
TEAM_PAUSE = timedelta(minutes=30)


def stop_flows(conversation, pause=TEAM_PAUSE):
    """Someone on the team has this chat now: its running flows end, and none start for a while. The
    caller commits."""
    now = utcnow()
    conversation.flows_stopped_at = now
    conversation.flows_paused_until = max(conversation.flows_paused_until or now, now + pause)


async def show(session, message, *, incoming_at=None):
    """Put a message at the end of its thread."""
    repo = InboxRepository(session)
    conversation = await repo.lock_conversation(message.conversation_id, reload=True)
    conversation.next_seq += 1
    message.seq = conversation.next_seq
    conversation.last_message_id = message.id
    conversation.last_activity_at = utcnow()
    if message.direction == "IN":
        conversation.unread_count += 1
        if incoming_at and (conversation.last_inbound_at is None or incoming_at > conversation.last_inbound_at):
            conversation.last_inbound_at = incoming_at
    repo.add(message)
    await changed(session, conversation)


async def receive(session, account, *, address, provider_message_id, content, received_at, provider_at=None,
                  profile_name="", opens_window=True, media=None):
    """Store one inbound message, whatever its channel; the same one twice changes nothing.
    `media` is the MediaAsset fields of a file it carries."""
    repo = InboxRepository(session)
    await repo.lock("message", account.id, provider_message_id)
    message = await repo.find_message(account.id, provider_message_id)
    if message:
        return message
    conversation = await conversation_for(session, account, address, profile_name)
    message = Message(id=stable("inbound", account.id, provider_message_id), conversation_id=conversation.id, account_id=account.id,
                      provider_message_id=provider_message_id, direction="IN", created_at=received_at, provider_at=provider_at)
    # Do not resurrect expired data from an old replay.
    if message.created_at < retention_cutoff():
        message.expired = True
        repo.add(message)
        return message
    content = storable(content)
    if media:
        content["asset_id"] = asset_id = stable("asset", message.id)
        repo.add(MediaAsset(id=asset_id, account_id=account.id, message_id=message.id, object_key=asset_id, **storable(media)))
    message.content = content
    repo.add(message)
    await repo.flush()
    await show(session, message, incoming_at=provider_at if opens_window else None)
    return message


async def react(session, conversation, target_id, reaction, at):
    """Show a customer's reaction on the message it is for; the latest one wins."""
    repo = InboxRepository(session)
    found = await repo.find_message(conversation.account_id, target_id, conversation_id=conversation.id)
    target = found and await repo.get_message(found.id, for_update=True)
    if target and not target.expired and (target.reaction_at is None or at >= target.reaction_at):
        target.reaction, target.reaction_at = storable(reaction), at
        repo.add(target)
        await changed(session, conversation)


async def inbound(session, waba, number, value, message, received_at):
    """One WhatsApp message from a webhook."""
    kind = message.get("type", "unknown")
    if kind in MEDIA_TYPES | {"text", "button", "interactive", "location", "reaction", "system", "order"} and not isinstance(message.get(kind), dict):
        raise ValueError("Malformed message content")
    wamid = message.get("id")
    identity = message.get("from")
    if not isinstance(wamid, str) or not wamid or not isinstance(identity, str) or not identity:
        raise ValueError("Inbound message lacks id/from")
    if kind == "unsupported" and (message.get("unsupported") or {}).get("type") == "poll_update":
        # Every tap on a poll comes as a message without the choice: noise, so not kept.
        return None
    # Opaque identifiers stay byte-for-byte; only a complete phone is a phone.
    address = identity.lstrip("+") if re.fullmatch(r"\+?[0-9]{7,15}", identity) else identity
    profile = next((c.get("profile", {}).get("name", "") for c in (value.get("contacts") if isinstance(value.get("contacts"), list) else [])
                    if isinstance(c, dict) and c.get("wa_id") == identity and isinstance(c.get("profile"), dict)), "")
    media = None
    if kind in MEDIA_TYPES and message[kind].get("id"):
        meta = message[kind]
        media = {"waba_id": waba, "phone_number_id": number, "provider_id": str(meta["id"]), "mime": str(meta.get("mime_type", "")),
                 "kind": kind, "filename": str(meta.get("filename", "attachment"))[:256],
                 "checksum": str(meta["sha256"]) if meta.get("sha256") else None}
    account = await ChannelRepository(session).whatsapp(waba, number)
    repo = InboxRepository(session)
    await repo.lock("message", account.id, wamid)
    seen = await repo.find_message(account.id, wamid)
    if seen:
        return seen
    stored = await receive(
        session, account, address=address, provider_message_id=wamid, content={"type": kind, "raw": message, "text": summary(message)},
        received_at=received_at, provider_at=provider_time(message.get("timestamp"), received_at), profile_name=str(profile),
        opens_window=kind not in {"system", "reaction", "unknown", "unsupported"}, media=media)
    if kind == "reaction" and not stored.expired:
        await react(session, await repo.get_conversation(stored.conversation_id), message["reaction"].get("message_id"),
                    {"kind": "reaction", "emoji": message["reaction"].get("emoji", ""), "sender": identity}, received_at)
    return stored


def summary(message):
    kind = message.get("type", "unknown")
    body = message.get(kind)
    if kind == "text" and isinstance(body, dict):
        return str(body.get("body", ""))
    if kind == "button" and isinstance(body, dict):
        return str(body.get("text", "Button response"))
    if kind == "interactive" and isinstance(body, dict):
        reply = body.get("button_reply") or body.get("list_reply") or body.get("nfm_reply") or {}
        return str(reply.get("title") or reply.get("body") or "Interactive response") if isinstance(reply, dict) else "Interactive response"
    if kind in MEDIA_TYPES and isinstance(body, dict):
        return str(body.get("caption") or body.get("filename") or kind.capitalize())
    if kind == "reaction" and isinstance(body, dict):
        return str(body.get("emoji") or "Reaction removed")
    if kind == "location" and isinstance(body, dict):
        return str(body.get("name") or f"Location: {body.get('latitude')}, {body.get('longitude')}")
    if kind == "contacts" and isinstance(body, list) and body and isinstance(body[0], dict):
        name = body[0].get("name")
        name = name.get("formatted_name") if isinstance(name, dict) else None
        return f"Contact: {name}" if name else "Contact card"
    if kind == "unsupported":
        # Meta sends no content for these (polls, for one), only the type, on newer API versions.
        inner = body.get("type") if isinstance(body, dict) else None
        label = {"poll_creation": "Poll"}.get(inner) or "Message"
        return f"{label} (can't be shown here)"
    return {"contacts": "Contact card", "order": "Order", "system": "System update"}.get(kind, f"Unsupported message ({kind})")


def template_snapshot(stored: dict | None, components: list[dict], name: str) -> dict:
    """A sent template as the thread shows it: body as its text; header, footer and buttons beside."""
    from app.utils.message_payload import render_parts
    header, body, footer = render_parts(stored, components)
    buttons = [b["text"] for b in (stored or {}).get("buttons") or [] if b.get("text")]
    return {"type": "template", "text": body or name, "parts": {"header": header, "footer": footer, "buttons": buttons}}


def sent_snapshot(kind: str, content, stored_template: dict | None = None) -> dict:
    """What the thread shows for a message sent outside the inbox (an automation step)."""
    if kind == "template":
        return {**template_snapshot(stored_template, content.get("components") or [], content.get("name", "")),
                "raw": {"type": kind, kind: content}}
    snapshot = {"type": kind, "text": summary({"type": kind, kind: content}), "raw": {"type": kind, kind: content}}
    if kind == "interactive":
        header, action = content.get("header") or {}, content.get("action") or {}
        snapshot["text"] = (content.get("body") or {}).get("text", "")
        snapshot["parts"] = {
            "header": header.get("text", "") if header.get("type") == "text" else f"[{header['type']}]" if header else "",
            "footer": (content.get("footer") or {}).get("text", ""),
            "buttons": [b["reply"]["title"] for b in action.get("buttons", []) if "reply" in b]
                or [label for label in (action.get("button"), (action.get("parameters") or {}).get("display_text")) if label],
        }
    elif kind in MEDIA_TYPES:
        snapshot["text"] = content.get("caption", "")
    elif kind == "location":
        # Flow steps hold coordinates as text; the thread's map needs numbers, as Meta sends them.
        snapshot["raw"]["location"] = {**content, "latitude": float(content["latitude"]), "longitude": float(content["longitude"])}
    return snapshot


async def queue_sent(session, number, phone, mid, kind, content, *, name="", create_contact=True):
    """Put a message sent outside the inbox (an automation step, a template test) in the contact's
    thread before it goes to Meta. Returns the callback data to send with it, so even its first status
    finds it; None if the thread can't show it. Calling it again for the same mid reuses the message.
    With create_contact=False an unknown number gets a thread but isn't saved as a contact."""
    waba, active, _ = await active_scope(session, phone_number_id=number)
    phone = phone.lstrip("+")
    if number != active or not re.fullmatch(r"[0-9]{7,15}", phone):
        return None
    repo = InboxRepository(session)
    message = await repo.get_message(mid)
    if message is None:
        stored = None
        if kind == "template":
            from app.repositories.templates import TemplateRepository
            stored = next((t.components for t in await TemplateRepository(session).approved(waba)
                           if t.name == content.get("name") and t.language == (content.get("language") or {}).get("code")), None)
        snapshot = sent_snapshot(kind, content, stored)
        if sent_media(kind, content)[0] and snapshot.get("parts"):
            snapshot["parts"]["header"] = ""  # the picture shows instead of "[image]"
        account = await ChannelRepository(session).whatsapp(waba, number)
        conversation = await conversation_for(session, account, phone, name, create_contact=create_contact)
        message = Message(id=mid, conversation_id=conversation.id, account_id=account.id, direction="OUT",
                          status="QUEUED", status_event={"status": "QUEUED"})
        message.content = storable(snapshot)
        repo.add(message)
        await repo.flush()
        await show(session, message)
        # Before the commit, so a queued message is always one the abandoned-send sweep can settle.
        await pending.flow_sending(mid, message.created_at)
        await repo.commit()
    return f"inbox:v1:{message.conversation_id}:{message.id}"


async def settle_sent(session, mid, status, *, wamid=None, kind=None, content=None, error=None, response=None):
    """Record how a queue_sent message's send ended: ACCEPTED with its Meta ID, FAILED or UNKNOWN."""
    repo = InboxRepository(session)
    message = await repo.get_message(mid)
    if message is None or message.expired:
        await pending.flow_done(mid)
        return
    conversation = await repo.lock_conversation(message.conversation_id)
    message = await repo.get_message(mid, for_update=True)
    inbox_status.advance(message, storable({"status": status, **({"response": response} if response else {}),
                                            **({"error": error} if error else {})}))
    if wamid:
        message.provider_message_id = wamid  # an early status may already have set it, to the same ID
    repo.add(message)
    media_kind, media = sent_media(kind, content) if kind else (None, None)
    asset_id = stable("asset", mid)
    if media_kind and not await repo.get_asset(asset_id):
        # Fetched back from Meta by the download worker, like a received file.
        repo.add(MediaAsset(id=asset_id, account_id=message.account_id, waba_id=conversation.waba_id,
                            phone_number_id=conversation.phone_number_id, message_id=message.id,
                            provider_id=str(media["id"]), object_key=asset_id, mime="", kind=media_kind,
                            filename=str(media.get("filename", "attachment"))[:256]))
    await changed(session, conversation)
    await repo.commit()
    await pending.flow_done(mid)


def sent_media(kind, content) -> tuple[str | None, dict | None]:
    """(kind, media object) of a sent message's file sent by Meta media ID: the message itself, or
    a header. Files sent by link have no ID to fetch, so they show as their caption only."""
    if kind == "interactive":
        kind, content = (content.get("header") or {}).get("type"), content.get("header") or {}
    elif kind == "template":
        header = next((c for c in content.get("components") or [] if c.get("type") == "header"), {})
        parameter = (header.get("parameters") or [{}])[0]
        kind, content = parameter.get("type"), parameter
    else:
        content = {kind: content}
    media = content.get(kind) if kind in MEDIA_TYPES else None
    return (kind, media) if isinstance(media, dict) and media.get("id") else (None, None)


def media_json(a):
    return {"id": a.id, "state": a.state, "kind": a.kind, "mime": a.mime, "filename": a.filename, "size": a.size}


async def hydrate(session, c, messages, actor=None):
    repo = InboxRepository(session)
    resent = await repo.resent([m.id for m in messages if m.direction == "OUT"])
    refs = {ref for m in messages if m.payload for ref in (m.payload.get("asset_id"), *m.payload.get("asset_ids", [])) if ref}
    assets = await repo.assets_for(c.account_id, [m.id for m in messages], refs) if messages else []
    media = {a.message_id: media_json(a) for a in assets}
    by_id = {a.id: media_json(a) for a in assets}
    result = []
    for message in messages:
        content, event, state = message.content, message.status_event, message.status
        if state == "FAILED" and (why := inbox_status.reason(event, c.channel)):
            event = {**event, "error": why}
        raw = (content or {}).get("raw") or {}
        quote_id = (raw.get("context") or {}).get("id") or (raw.get("reply_to") or {}).get("mid")
        result.append({"id": message.id, "seq": message.seq, "direction": message.direction,
            "wamid": message.provider_message_id, "provider_message_id": message.provider_message_id,
            "created_at": message.created_at, "provider_at": message.provider_at,
            "content": content or {"type": "expired", "text": "Message content has expired or is unavailable"},
            "state": state, "event": event, "resent": message.id in resent,
            "resendable": bool(content and content.get("request")) and message.id not in resent
                and (state == "UNKNOWN" or state == "FAILED" and inbox_status.resendable(event)),
            "reaction": message.reaction, "media": None if message.type == "deleted" or (content or {}).get("asset_ids")
                else by_id.get((content or {}).get("asset_id")) or media.get(message.id),
            # Several pictures in one message, or its cards' pictures.
            "files": [by_id[ref] for ref in (content or {}).get("asset_ids", []) if ref in by_id],
            "quote": await _quote(repo, c, quote_id, actor) if quote_id else None})
    return result


async def _quote(repo, c, quote_id, actor):
    quote = {"wamid": quote_id, "text": "Original message is unavailable"}
    original = await repo.find_message(c.account_id, quote_id, conversation_id=c.id, shown=True)
    if original:
        if original.content:
            quote["text"] = original.text
    elif actor and c.phone_number_id:
        # A quoted broadcast: its send recorded the Meta ID and the text actually sent.
        try:
            sent = await clickhouse.execute(
                "SELECT broadcast_id, anyIf(text, text IS NOT NULL) AS text FROM message_events "
                "WHERE message_id = {m:String} AND phone_number_id = {p:String} AND broadcast_id != '' "
                "GROUP BY broadcast_id LIMIT 1 FORMAT JSONEachRow", params={"m": quote_id, "p": c.phone_number_id})
        except (httpx.HTTPError, RuntimeError):
            sent = ""  # The thread still loads; the quote keeps the generic label.
        found = json.loads(sent) if sent.strip() else None
        broadcast = found and await repo.broadcast(found["broadcast_id"])
        if broadcast and broadcast.owner_id == actor and broadcast.waba_id == c.waba_id:
            quote["text"] = f"Broadcast {broadcast.name}: {found['text']}" if found["text"] \
                else f"Reply to broadcast: {broadcast.name}. Original sent text is unavailable."
    return quote


# ponytail: the newest broadcasts on this number, then the newest messages in them; widen both if
# threads need deeper broadcast history.
_BROADCAST_SCAN, _BROADCAST_MESSAGES = 200, 50
_BROADCAST_SENT = f"""
    SELECT broadcast_id, argMaxIf(text, event_ts, isNotNull(text)) AS sent_text,
           minIf(event_ts, isNotNull(text)) AS sent_at, max({clickhouse.STATE}) AS state
    FROM message_events
    WHERE broadcast_id IN {{ids:Array(String)}} AND contact_id IN {{contacts:Array(String)}}
    GROUP BY broadcast_id HAVING countIf(isNotNull(text)) > 0
    ORDER BY sent_at DESC LIMIT {_BROADCAST_MESSAGES}
    FORMAT JSONEachRow
"""


async def broadcast_messages(session, c, actor) -> list[dict]:
    """Broadcast templates sent to this conversation's contact, with the exact text sent. Only
    sends since the text was recorded have it. Like quoted replies, a campaign's name is shown to
    its owner only."""
    if c.contact_id is None or c.phone_number_id is None:
        return []
    repo = InboxRepository(session)
    campaigns = {b_id: rest for b_id, *rest in await repo.recent_broadcasts(c.waba_id, c.phone_number_id, _BROADCAST_SCAN)}
    if not campaigns:
        return []
    try:
        rows = await clickhouse.execute(_BROADCAST_SENT, params={"ids": reports._ids(campaigns), "contacts": reports._ids(
            await ContactRepository(session).merged_ids(c.contact_id))})
    except (httpx.HTTPError, RuntimeError) as error:
        raise HTTPException(503, "Message history is temporarily unavailable") from error
    from app.utils.message_payload import MEDIA_FORMATS
    result, added = [], False
    for row in map(json.loads, rows.splitlines()):
        owner, name, media_id, filename, header_format, sample = campaigns[row["broadcast_id"]]
        state = clickhouse.STATES[row["state"]]
        text, media = row["sent_text"], None
        kind, media_id = MEDIA_FORMATS.get(header_format or ""), (media_id or "").strip()
        if kind and media_id:
            # One copy per campaign, fetched back from Meta by the download worker like a received file.
            asset_id = stable("asset", "broadcast", row["broadcast_id"])
            asset = await repo.get_asset(asset_id)
            if asset is None:
                asset = MediaAsset(id=asset_id, account_id=c.account_id, waba_id=c.waba_id, phone_number_id=c.phone_number_id, provider_id=media_id,
                                   object_key=asset_id, mime="", kind=kind,
                                   filename=(filename or "attachment")[:256])
                await repo.add_asset_once(asset)
                added = True
            media = media_json(asset)
        elif kind and (sample or "").startswith("https://"):
            # Sent with the template's own sample file, which Meta hosts at a public link.
            media = {"kind": kind, "url": sample, "filename": filename or kind, "state": "READY"}
        if media:
            text = text.removeprefix(f"[{kind}]").lstrip("\n")
        result.append({
            "broadcast_id": row["broadcast_id"],
            "name": name if owner == actor else None,
            "text": text,
            "media": media,
            "sent_at": row["sent_at"].replace(" ", "T") + "Z",
            "state": "UNKNOWN" if state == "IN_FLIGHT" else state,
        })
    if added:
        await repo.commit()
    return result


async def conversations_page(session, account_ids, q, unread, after, limit):
    """limit + 1 rows when there's another page."""
    return await InboxRepository(session).conversations_page(account_ids, q, unread, after, limit)


async def previews(session, message_ids):
    return await InboxRepository(session).previews(message_ids)


async def start_conversation(session, contact_id):
    contact = await ContactService(ContactRepository(session)).get(contact_id)
    if not contact:
        raise HTTPException(404, "Contact not found")
    if not contact.phone_digits:
        # Nobody can be written to first without a number: only a chat they started can be opened.
        started = await InboxRepository(session).latest_with(contact.id, [a.id for a in await visible_accounts(session)])
        if started is None:
            raise HTTPException(409, "This contact has no phone number")
        return started
    waba, number, connection = await active_scope(session)
    if not configured(sending=True):
        raise HTTPException(409, "Connect WhatsApp first")
    account = await ChannelRepository(session).whatsapp(waba, number)
    c = await conversation_for(session, account, contact.phone_digits, contact.name)
    await changed(session, c)
    repo = InboxRepository(session)
    await repo.commit()
    return await repo.get_conversation(c.id)


async def messages_page(session, cid, before_seq, limit):
    """(conversation, messages newest first, limit + 1 when there are older ones)."""
    c = await scoped_conversation(session, cid)
    return c, await InboxRepository(session).messages_page(cid, before_seq, limit)


async def own_posts(session, cid, after=None) -> dict:
    """The posts of this chat's Instagram account, newest first, to share one in it."""
    return await posts_of(session, (await scoped_conversation(session, cid)).account, after)


async def posts_of(session, account, after=None) -> dict:
    connection = await session.get(InstagramConnection, account.id) if account.channel == INSTAGRAM else None
    if connection is None or not settings.instagram_enabled:
        raise HTTPException(409, "This account has no Instagram posts to choose from")
    try:
        found = await Instagram(connection.access_token, account_id=account.external_id).request(
            "GET", f"{account.external_id}/media", timeout=15,
            params={"fields": "id,caption,media_url,thumbnail_url,permalink,timestamp", "limit": 24, **({"after": after} if after else {})})
    except InstagramError as error:
        raise HTTPException(502, error.message) from error
    paging = found.get("paging") or {}
    return {"posts": [{"id": p["id"], "caption": p.get("caption") or "", "image": p.get("thumbnail_url") or p.get("media_url"),
                       "url": p.get("permalink"), "at": p.get("timestamp")} for p in found.get("data") or []],
            "after": (paging.get("cursors") or {}).get("after") if paging.get("next") else None}


async def resume_flows(session, cid):
    c = await scoped_conversation(session, cid, for_update=True)
    c.flows_paused_until = None
    await changed(session, c)
    await InboxRepository(session).commit()
    return c


async def mark_read(session, cid, through_seq):
    """(conversation, whether read_seq moved)."""
    c = await scoped_conversation(session, cid, for_update=True)
    through = min(through_seq, c.next_seq)
    if through <= c.read_seq:
        return c, False
    repo = InboxRepository(session)
    c.read_seq = through
    c.unread_count = await repo.count_unread_after(cid, through)
    await changed(session, c)
    await repo.commit()
    return c, True


async def save_asset(session, asset):
    repo = InboxRepository(session)
    repo.add(asset)
    await repo.commit()


async def get_asset(session, asset_id):
    return await InboxRepository(session).get_asset(asset_id)


async def visible_asset(session, asset):
    """Whether the caller may see this file: it belongs to one of their accounts."""
    return bool(asset) and asset.account_id in {a.id for a in await visible_accounts(session)}


async def retry_download(session, asset_id):
    repo = InboxRepository(session)
    asset = await repo.lock_asset(asset_id)
    if not await visible_asset(session, asset):
        raise HTTPException(404, "Attachment not found")
    if asset.state != "FAILED" or not (asset.provider_id or asset.provider_url):
        raise HTTPException(409, "Only failed incoming downloads can be retried")
    asset.state, asset.attempts, asset.due_at = "PENDING", 0, utcnow()
    repo.add(asset)
    if asset.message_id:
        message = await repo.get_message(asset.message_id)
        await changed(session, await repo.lock_conversation(message.conversation_id))
    await repo.commit()


async def authorized_scope(token):
    """(the working WABA, the accounts this session may see), for live updates."""
    user_id, session_id = decode_access_token(token)
    async with AsyncSession(engine) as session:
        if not await UserRepository(session).get(user_id):
            raise InvalidTokenError("Account no longer exists")
        if not await SessionRepository(session).get(session_id, user_id):
            raise InvalidTokenError("Signed out")
        waba, _, _ = await active_scope(session)
        return waba, frozenset(a.id for a in await visible_accounts(session))
