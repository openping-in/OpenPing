"""Instagram DMs: what a webhook brings, and what a reply sends."""

import logging
from contextlib import nullcontext
from datetime import datetime, timezone

from instagram_sdk import Instagram, InstagramError
from instagram_sdk.client import WEBHOOK_FIELDS
from sqlmodel import select

from app.core.settings import settings
from app.models.channels import INSTAGRAM, ChannelAccount, InstagramConnection
from app.models.contacts import Contact
from app.models.inbox import Message
from app.plugins import hooks
from app.repositories.channels import ChannelRepository
from app.repositories.inbox import InboxRepository
from app.services import inbox
from app.utils import inbox_status
from app.utils.inbox_status import storable

logger = logging.getLogger(__name__)

# Meta's attachment type -> ours. Anything else (a shared post, a reel) shows as a link or a label.
_FILES = {"image": "image", "video": "video", "audio": "audio", "file": "document"}
_LABELS = {"share": "Shared a post", "ig_post": "Shared a post", "ig_reel": "Shared a reel", "reel": "Shared a reel",
           "story_mention": "Mentioned you in their story", "like_heart": "❤️", "template": "Message with buttons"}

# The replies of ours that a copy with this attachment can be of. Meta doesn't document how it copies the
# ones without a file, so those may also come back as a message it can't describe.
_CARDS = {"buttons", "carousel"}
_COPIES = {**{theirs: {ours} for theirs, ours in _FILES.items()}, "like_heart": {"heart"}, "template": _CARDS,
           **dict.fromkeys(("share", "ig_post", "ig_reel", "reel", "media_share"), {"post"})}


# Shown for someone whose name Meta didn't give.
NO_NAME = "Instagram user"


def _copy_of(message: dict) -> set[str]:
    attachments = message.get("attachments")
    if isinstance(attachments, list) and attachments and isinstance(attachments[0], dict):
        return _COPIES.get(str(attachments[0].get("type")).lower(), _CARDS | {"post"})
    text = str(message.get("text") or "")
    return {"heart"} if text.strip("\ufe0f") == "❤" else set() if text else _CARDS | {"post", "heart"}


def _when(event: dict, received_at: datetime) -> datetime | None:
    try:
        at = datetime.fromtimestamp(int(event["timestamp"]) / 1000, timezone.utc)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    return at if datetime(2000, 1, 1, tzinfo=timezone.utc) <= at <= received_at else None


def events(payload) -> list[tuple[str, dict]]:
    """(our account's Instagram ID, event) pairs. Malformed parts are left out."""
    if not isinstance(payload, dict) or payload.get("object") != "instagram" or not isinstance(payload.get("entry"), list):
        return []
    out = []
    for entry in (e for e in payload["entry"] if isinstance(e, dict)):
        owner = str(entry.get("id", ""))
        out += [(owner, e) for e in (entry.get("messaging") if isinstance(entry.get("messaging"), list) else []) if isinstance(e, dict)]
        # Meta's docs show a comment in `changes`, and for Instagram Login on the entry itself.
        out += [(owner, {"comment": c["value"]}) for c in [*(entry.get("changes") if isinstance(entry.get("changes"), list) else []), entry]
                if isinstance(c, dict) and c.get("field") == "comments" and isinstance(c.get("value"), dict)]
    return out


async def subscribe(client: Instagram) -> bool:
    """Start the account's webhooks: its messages, then comments and links for flows, which its token may
    not allow. Whether comments arrive."""
    for core in WEBHOOK_FIELDS:
        try:
            await client.subscribe(core)
            break
        except InstagramError as error:
            if error.status_code not in (400, 403) or error.token_expired or core == WEBHOOK_FIELDS[-1]:
                raise
    # Each call names the whole list again, as Meta doesn't say whether it adds to the last one.
    for more in ("messaging_referral,comments", "messaging_referrals,comments", "comments", "messaging_referral"):
        try:
            await client.subscribe(f"{core},{more}")
            return "comments" in more
        except InstagramError as error:
            logger.warning("Instagram webhook fields %s not accepted: %s", more, error.message)
            if error.status_code not in (400, 403):
                break
    return False


def flow_event(account: ChannelAccount, event: dict) -> dict | None:
    """What an event offers flows, in one shape; None when it isn't something a person did for us."""
    comment = event.get("comment")
    if isinstance(comment, dict):
        who, media = comment.get("from") or {}, comment.get("media") or {}
        # Both names are in Meta's docs.
        comment_id, person = str(comment.get("id") or comment.get("comment_id") or ""), str(who.get("id") or "")
        username = str(who.get("username") or "")
        # Our own answers under a post come back as comments too.
        ours = person == account.external_id or username and username.casefold() == (account.name or "").casefold()
        if not comment_id or not person or ours:
            return None
        return {"kind": "comment", "id": comment_id, "from": person, "username": username, "text": str(comment.get("text") or ""),
                "posts": [str(media[k]) for k in ("id", "original_media_id") if media.get(k)], "reply": bool(comment.get("parent_id"))}
    person, at = str((event.get("sender") or {}).get("id") or ""), event.get("timestamp")
    if not person or person == account.external_id:
        return None
    out = {"from": person, "text": "", "payload": None, "timestamp": int(at) // 1000 if str(at or "").isdigit() else None, "referral": None}
    message, postback, referral = event.get("message"), event.get("postback"), event.get("referral")
    if isinstance(message, dict):
        if not message.get("mid") or message.get("is_echo") or message.get("is_deleted") or message.get("is_unsupported"):
            return None
        kinds = {str(a.get("type")) for a in message.get("attachments") or [] if isinstance(a, dict)}
        kind = "story_mention" if "story_mention" in kinds else "story_reply" if (message.get("reply_to") or {}).get("story") else "message"
        return {**out, "kind": kind, "id": str(message["mid"]), "text": str(message.get("text") or ""),
                "payload": (message.get("quick_reply") or {}).get("payload"), "referral": message.get("referral")}
    if isinstance(postback, dict):
        return {**out, "kind": "message", "id": _postback_id(person, event), "text": str(postback.get("title") or ""),
                "payload": postback.get("payload") or "tap", "referral": postback.get("referral")}
    if isinstance(referral, dict):
        return {**out, "kind": "referral", "id": f"ref-{person}-{at}", "referral": referral}
    return None


def _postback_id(person: str, event: dict) -> str:
    # Some of Meta's samples have no ID on it.
    return str(event["postback"].get("mid") or f"postback-{person}-{event.get('timestamp')}")


async def handle(session, account: ChannelAccount, event: dict, received_at: datetime) -> None:
    """Apply one event. Applying it again changes nothing."""
    sender, recipient = (str((event.get(side) or {}).get("id") or "") for side in ("sender", "recipient"))
    message = event.get("message")
    if isinstance(message, dict):
        mid = message.get("mid")
        if not isinstance(mid, str) or not mid or not sender or not recipient:
            raise ValueError("Message lacks an ID or a person")
        if message.get("is_deleted"):
            await _deleted(session, account, mid)
        elif message.get("is_echo") or sender == account.external_id:
            await _echo(session, account, recipient, mid, message, received_at)
        else:
            await _received(session, account, sender, mid, message, _when(event, received_at), received_at)
    elif isinstance(event.get("reaction"), dict) and sender != account.external_id:
        reaction = event["reaction"]
        chat = await conversation(session, account, sender)
        if chat:
            emoji = "" if reaction.get("action") == "unreact" else str(reaction.get("emoji") or "❤")
            await inbox.react(session, chat, reaction.get("mid"), {"kind": "reaction", "emoji": emoji, "sender": sender},
                              _when(event, received_at) or received_at)
    elif isinstance(event.get("read"), dict) and event["read"].get("mid"):
        await _read(session, account, sender, str(event["read"]["mid"]))
    elif isinstance(event.get("postback"), dict) and sender and sender != account.external_id:
        postback = event["postback"]
        await _received(session, account, sender, _postback_id(sender, event), {"text": postback.get("title") or ""},
                        _when(event, received_at), received_at)
    elif isinstance(event.get("referral"), dict) and sender and sender != account.external_id:
        # They opened the chat from a link, which allows a reply for 24 hours as writing does.
        chat, at = await conversation(session, account, sender), _when(event, received_at)
        if chat is None or chat.last_inbound_at is None:
            # Meta knows the chat, but here it is new, or has only what we sent.
            await _meet(session, account, sender)
            chat = await conversation(session, account, sender)
        if at:
            chat = await InboxRepository(session).lock_conversation(chat.id, reload=True)
            if chat.last_inbound_at is None or at > chat.last_inbound_at:
                chat.last_inbound_at = at
                await inbox.changed(session, chat)


async def conversation(session, account, person):
    theirs = await ChannelRepository(session).find_address(account.org_id, INSTAGRAM, person, account.id)
    return await InboxRepository(session).between(account.id, theirs.id) if theirs else None


def _parts(message: dict) -> list[tuple[str, dict, dict | None]]:
    """What the thread shows for a message, as (kind, content, file): one per attachment, as a message
    row holds one file. The text goes with the first."""
    text = str(message.get("text") or "")
    raw = {k: v for k, v in message.items() if k != "attachments"}
    parts = []
    attachments = message.get("attachments") if isinstance(message.get("attachments"), list) else []
    for attachment in (a for a in attachments if isinstance(a, dict)):
        kind, url = str(attachment.get("type")), (attachment.get("payload") or {}).get("url")
        shown = text if not parts else ""
        if kind in _FILES and url:
            parts.append((_FILES[kind], {"type": _FILES[kind], "text": shown, "raw": {**raw, "attachment": kind}},
                          {"provider_url": str(url), "kind": _FILES[kind], "mime": "", "filename": "attachment"}))
        else:
            parts.append(("text", {"type": "text", "text": shown or _LABELS.get(kind, "Shared something that can't be shown here"),
                                   "raw": {**raw, "attachment": kind, "url": url}}, None))
    if not parts:
        unsupported = message.get("is_unsupported") or not text
        parts.append(("unsupported" if unsupported else "text",
                      {"type": "unsupported" if unsupported else "text", "text": text or "Message (can't be shown here)", "raw": raw}, None))
    return parts


async def _received(session, account, person, mid, message, sent_at, received_at) -> None:
    repo = InboxRepository(session)
    if await repo.find_message(account.id, mid):
        return
    chat = await conversation(session, account, person)
    # Someone we only know from a comment or a link has no profile we may read until they write.
    known = chat and chat.last_inbound_at and chat.profile_name not in ("", NO_NAME)
    name = chat.profile_name if known else await _meet(session, account, person)
    for i, (_, content, file) in enumerate(_parts(message)):
        await inbox.receive(session, account, address=person, provider_message_id=mid if i == 0 else f"{mid}#{i}", content=content,
                            received_at=received_at, provider_at=sent_at, profile_name=name, media=file)


async def _meet(session, account, person) -> str:
    """Make the contact of someone writing for the first time; their name. They have no phone number, so
    nothing says whether they are also a WhatsApp contact."""
    known = {}
    try:
        connection = await session.get(InstagramConnection, account.id)
        if connection:
            known = await Instagram(connection.access_token).get_profile(person, timeout=5)
    except InstagramError as error:
        logger.warning("Instagram profile not read: %s", error.message)
    username = str(known.get("username") or "") or None
    name = str(known.get("name") or username or NO_NAME)
    chat = await _start(session, account, person, name, username)
    if name != NO_NAME and chat.profile_name in (username, NO_NAME, ""):
        before, chat.profile_name = chat.profile_name, storable(name)[:256]
        session.add(chat)
        contact = await session.get(Contact, chat.contact_id) if chat.contact_id else None
        if contact and contact.name == before:
            contact.name, contact.instagram_username = storable(name), contact.instagram_username or username
            session.add(contact)
        await session.flush()
    return name


async def _start(session, account, person, name, username):
    """Their chat, with the contact made if they have none."""
    chat = await inbox.conversation_for(session, account, person, name)
    theirs = chat.contact_channel
    if theirs.contact_id is None and account.connected_by:
        contact = Contact(org_id=account.org_id, name=storable(name), instagram_username=username, created_by=account.connected_by)
        session.add(contact)
        await session.flush()
        theirs.contact_id = contact.id
        session.add(theirs)
        await session.flush()
    return chat


async def runs_flows(session, account) -> bool:
    """Whether flows may run on this account now. Asked again before each step, as a run can wait for days."""
    if not settings.instagram_enabled or account is None or account.status != "active":
        return False
    with await hooks.instagram_scope(session, account.org_id) if hooks.instagram_scope is not None else nullcontext():
        return (await session.exec(select(InstagramConnection.account_id).where(InstagramConnection.account_id == account.id))).first() is not None


async def commenter(session, account, person, username):
    """The chat of someone who commented, to DM them. Meta gives only their username until they write."""
    return await _start(session, account, person, username or NO_NAME, username or None)


async def _echo(session, account, person, mid, message, received_at) -> None:
    """A message our account sent: from here, or typed in the Instagram app, which the thread shows too."""
    repo = InboxRepository(session)
    if await repo.find_message(account.id, mid):
        return
    conversation = await repo.lock_conversation(
        (await inbox.conversation_for(session, account, person)).id, reload=True)
    if await repo.find_message(account.id, mid):
        return
    # Ours can come back before Meta's answer to the send did: it is that one, not another.
    sending = await repo.sending(conversation.id, str(message.get("text") or ""), _copy_of(message))
    if sending:
        sending.provider_message_id = mid
        inbox_status.advance(sending, {"status": "SENT", "id": mid})
        session.add(sending)
        await inbox.changed(session, conversation)
        return
    for i, (_, content, _file) in enumerate(_parts(message)):
        sent = Message(id=inbox.stable("echo", account.id, mid, i), conversation_id=conversation.id, account_id=account.id,
                       provider_message_id=mid if i == 0 else f"{mid}#{i}", direction="OUT", created_at=received_at)
        sent.content = storable({**content, "sent_from": "instagram"})
        inbox_status.advance(sent, {"status": "SENT", "id": mid})
        session.add(sent)
        await session.flush()
        await inbox.show(session, sent)
    # Someone on the team answered from the Instagram app.
    inbox.stop_flows(conversation)


async def _deleted(session, account, mid) -> None:
    """They unsent it, so what it said goes too, with the files after the first."""
    repo = InboxRepository(session)
    found = await repo.parts(account.id, mid)
    if not found:
        return
    conversation = await repo.lock_conversation(found[0].conversation_id)
    for part in found:
        part = await repo.get_message(part.id, for_update=True)
        if not part.expired and part.type != "deleted":
            part.content = {"type": "deleted", "text": "This message was unsent"}
            session.add(part)
            await repo.expire_message_assets(part.id)
    await inbox.changed(session, conversation)


async def _read(session, account, person, mid) -> None:
    """They have read this message, so every earlier one too."""
    repo = InboxRepository(session)
    chat = await conversation(session, account, person)
    seen = chat and await repo.find_message(account.id, mid, conversation_id=chat.id)
    if seen and seen.seq:
        await repo.lock_conversation(chat.id)
        if await repo.mark_seen(chat.id, seen.seq, ["ACCEPTED", "SENT", "DELIVERED"]):
            await inbox.changed(session, chat)
