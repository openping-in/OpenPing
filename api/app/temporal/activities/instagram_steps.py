"""What a flow does on Instagram. A message is sent by the inbox's own sender, so it shows in the thread and
its copy from Meta is known as ours. Each step makes one call at most: one that may have arrived is
never repeated, and the flow takes the step's error path.

An ApplicationError of type "Stopped" ends the run: someone on the team took the chat over, or flows may no
longer run on this account."""

import asyncio
import shutil
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from instagram_sdk import Instagram, InstagramError
from sqlmodel.ext.asyncio.session import AsyncSession
from temporalio import activity
from temporalio.exceptions import ApplicationError

from app import channels
from app.channels import instagram
from app.core import inbox_pending as pending
from app.models.channels import INSTAGRAM, ChannelAccount, InstagramConnection
from app.models.inbox import MediaAsset, Message
from app.models.templates import utcnow
from app.repositories.channels import ChannelRepository
from app.repositories.flows import FlowRepository
from app.repositories.inbox import InboxRepository
from app.services import contact_links
from app.services.inbox import changed, show, stable, stop_flows
from app.utils import inbox_status
from app.utils.flow_media import FlowObjects, file_refs
from app.utils.flow_messages import ContactInfo, render
from app.utils.inbox_media import LocalObjects
from app.utils.inbox_status import storable
from app.utils.instagram_messages import build
from app.utils.node_catalog import HANDOFF_PAUSES, IG_BUTTON_TEXT


# No access token here: activity inputs are stored in plain text in Temporal's history and UI.
@dataclass
class InstagramStepInput:
    account_id: str  # channel_accounts.id
    person: str
    node_type: str = ""
    properties: dict = field(default_factory=dict)
    contact_name: str = ""
    variables: dict[str, str] = field(default_factory=dict)
    # The comment that started the run.
    comment_id: str | None = None
    # Tags the step's buttons, so a tap finds the run and step that sent them.
    token: str = ""
    started_at: str | None = None  # ISO 8601


def _engine():
    from app.core.db import engine
    return engine


def _refused(message: str, kind: str = "Refused") -> ApplicationError:
    return ApplicationError(message, type=kind, non_retryable=True)


async def _connected(session: AsyncSession, account_id: str) -> tuple[ChannelAccount, str]:
    account = await ChannelRepository(session).get(account_id)
    if not await instagram.runs_flows(session, account):
        raise _refused("Flows can't run on this Instagram account now", "Stopped")
    return account, (await session.get(InstagramConnection, account_id)).access_token


def _still_ours(conversation, data: InstagramStepInput) -> None:
    if conversation and conversation.flows_stopped_at and data.started_at and conversation.flows_stopped_at > datetime.fromisoformat(data.started_at):
        raise _refused("Someone on the team took this chat over", "Stopped")


async def _assets(session: AsyncSession, account: ChannelAccount, message_id: str, node: dict) -> dict[str, str]:
    """Copies of the step's flow files among the inbox's, which Instagram can be given a link to."""
    out = {}
    for media_id, kind in file_refs(node):
        if off := channels.files_off(INSTAGRAM):
            raise _refused(off)
        media = await FlowRepository(session).get_media(media_id)
        source = FlowObjects().path(media.object_key) if media else None
        if source is None or not source.is_file():
            raise _refused("The step's file was deleted", "MissingFile")
        asset_id = out[media_id] = stable("flow-file", account.id, media_id)
        asset = await InboxRepository(session).get_asset(asset_id)
        target = LocalObjects().path(asset_id)
        if not target.is_file():
            await asyncio.to_thread(shutil.copyfile, source, target)
        asset = asset or MediaAsset(id=asset_id, account_id=account.id, object_key=asset_id, mime=media.mime, kind=kind, filename=media.filename,
                                    size=media.size)
        # Kept for as long as the newest message that shows it.
        asset.state, asset.message_id, asset.created_at = "READY", asset.message_id or message_id, utcnow()
        session.add(asset)
    return out


@activity.defn
async def send_instagram_step(data: InstagramStepInput) -> None:
    from app.workers.inbox_sender import send_instagram, with_links
    info, private = activity.info(), data.node_type == "ig_private_reply"
    mid = stable("flow", info.workflow_id, info.workflow_run_id, info.activity_id)
    async with AsyncSession(_engine(), expire_on_commit=False) as session:
        repo = InboxRepository(session)
        if await repo.get_message(mid):
            # An earlier try got as far as sending.
            return await _outcome(mid)
        account, token = await _connected(session, data.account_id)
        if private:
            conversation = await instagram.commenter(session, account, data.person, data.contact_name)
        else:
            conversation = await instagram.conversation(session, account, data.person)
        if conversation:
            conversation = await repo.lock_conversation(conversation.id, reload=True)
        _still_ours(conversation, data)
        window = channels.rules(INSTAGRAM).reply_window
        if not private and (conversation is None or conversation.last_inbound_at is None or conversation.last_inbound_at <= utcnow() - window):
            raise _refused("The 24-hour reply window is closed", "WindowClosed")
        contact = ContactInfo(phone="", name=data.contact_name, variables=data.variables)
        assets = await _assets(session, account, mid, {"type": data.node_type, "properties": data.properties})
        code = contact_links.make(session, conversation.contact_channel) if data.properties.get("link_contact") else None
        message, shown = build(data.node_type, data.properties, contact, data.token, assets=assets, code=code)
        body = message.get("text")
        if body is not None and not body:
            raise _refused("The message is empty once its variables are filled in", "Empty")
        above_buttons = message.get("attachment", {}).get("payload", {}).get("text") or ""
        if len((body or "").encode()) > channels.rules(INSTAGRAM).text_limit or len(above_buttons) > IG_BUTTON_TEXT:
            raise _refused("The message is longer than Instagram allows once its variables are filled in", "TooLong")
        payload = {"recipient": {"comment_id": data.comment_id} if private else {"id": data.person},
                   "message": await with_links(session, message)}
        before = conversation.flows_stopped_at, conversation.flows_paused_until
        row = Message(id=mid, conversation_id=conversation.id, account_id=account.id, direction="OUT", status="QUEUED",
                      status_event={"status": "QUEUED"})
        row.content = storable({**shown, "sent_from": "flow"})
        # Being sent before it is: its copy may come back before Meta's answer does.
        inbox_status.advance(row, {"status": "IN_FLIGHT"})
        session.add(row)
        await session.flush()
        await show(session, row)
        await pending.flow_sending(mid, row.created_at)
        await session.commit()
    await send_instagram(mid, account.external_id, payload, token)
    await pending.flow_done(mid)
    await _outcome(mid, before)


async def _outcome(mid: str, before: tuple | None = None) -> None:
    async with AsyncSession(_engine(), expire_on_commit=False) as session:
        repo = InboxRepository(session)
        row = await repo.get_message(mid)
        if row.status in ("SENT", "DELIVERED", "READ"):
            if before and row.provider_message_id is None:
                # Its copy came first and was taken for one typed in the Instagram app (inbox_sender.claim),
                # which stopped the flows of this chat: nobody took it over.
                conversation = await repo.lock_conversation(row.conversation_id, reload=True)
                conversation.flows_stopped_at, conversation.flows_paused_until = before
                session.add(conversation)
                await session.commit()
            return
        event = row.status_event or {}
        if row.status == "FAILED":
            raise _refused(str(event.get("error") or "Instagram refused the message"))
        raise _refused("No answer from Instagram; the message may or may not have been sent", "Unknown")


@activity.defn
async def reply_to_comment(data: InstagramStepInput) -> None:
    """A public answer under the comment. Not retried: nothing records whether it arrived."""
    async with AsyncSession(_engine()) as session:
        account, token = await _connected(session, data.account_id)
        _still_ours(await instagram.conversation(session, account, data.person), data)
        external_id = account.external_id
    contact = ContactInfo(phone="", name=data.contact_name, variables=data.variables)
    texts = [t for text in data.properties["texts"] if (t := render(text, contact))]
    if not texts:
        raise _refused("The reply is empty once its variables are filled in", "Empty")
    text = texts[zlib.crc32(str(data.comment_id).encode()) % len(texts)]
    try:
        await Instagram(token, account_id=external_id).request("POST", f"{data.comment_id}/replies", params={"message": text})
    except InstagramError as error:
        raise _refused(error.message) from error


@activity.defn
async def follows_us(data: InstagramStepInput) -> bool:
    async with AsyncSession(_engine()) as session:
        account, token = await _connected(session, data.account_id)
        _still_ours(await instagram.conversation(session, account, data.person), data)
    try:
        profile = await Instagram(token).get_profile(data.person, fields="is_user_follow_business", timeout=15)
    except InstagramError as error:
        if error.refused:
            raise _refused(error.message) from error
        raise
    return bool(profile.get("is_user_follow_business"))


@activity.defn
async def hand_to_team(data: InstagramStepInput) -> None:
    async with AsyncSession(_engine(), expire_on_commit=False) as session:
        account, _ = await _connected(session, data.account_id)
        conversation = await instagram.conversation(session, account, data.person)
        if conversation is None:
            return
        conversation = await InboxRepository(session).lock_conversation(conversation.id, reload=True)
        _still_ours(conversation, data)
        stop_flows(conversation, timedelta(seconds=HANDOFF_PAUSES[data.properties["pause"]]))
        await changed(session, conversation)
        await session.commit()


@activity.defn
async def may_go_on(data: InstagramStepInput) -> None:
    """Asked before a plugin's step, which knows nothing of takeovers."""
    async with AsyncSession(_engine()) as session:
        account, _ = await _connected(session, data.account_id)
        _still_ours(await instagram.conversation(session, account, data.person), data)


ACTIVITIES = (send_instagram_step, reply_to_comment, follows_us, hand_to_team, may_go_on)
