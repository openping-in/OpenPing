import asyncio
import base64
import json
import os
import tempfile
import hashlib
import logging
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from time import monotonic
from uuid import UUID, uuid4

import httpx
from fastapi import BackgroundTasks, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from jwt import InvalidTokenError

from app.core.settings import settings
from app.workers import inbox_sender as sender
from app.workers.inbox_realtime import account_channel, notifications, templates_channel
from app.services import inbox as service
from app.utils.inbox_media import (
    INSTAGRAM_LIMITS,
    LIMITS,
    MIMES,
    LocalObjects,
    header,
    instagram_outgoing_type,
    validate_codecs,
    validate_outgoing_image,
    validate_type,
)
from app import channels
from app.models.channels import INSTAGRAM, WHATSAPP
from app.models.inbox import MediaAsset
from app.repositories.channels import ChannelRepository
from app.dependencies import current_user_id
from app.models.templates import utcnow
from app.core.whatsapp_connection import active_scope
from app.utils import public_files
from app.utils.origins import allowed_origin

logger = logging.getLogger(__name__)
AUTH_INTERVAL = 15


def cursor_encode(conversation):
    return base64.urlsafe_b64encode(json.dumps([conversation.last_activity_at.isoformat(), conversation.id]).encode()).decode()


def account_json(account):
    return {"id": account.id, "channel": account.channel, "external_id": account.external_id, "name": account.name,
            "status": account.status}


def conversation_json(c):
    return {"id": c.id, "channel": c.channel, "account": account_json(c.account), "address": c.contact_channel.address,
            "contact_id": c.contact_id, "phone": c.phone, "profile_name": c.profile_name,
            "last_activity_at": c.last_activity_at, "last_inbound_at": c.last_inbound_at,
            "unread_count": c.unread_count, "read_seq": c.read_seq, "revision": c.revision,
            "flows_paused_until": c.flows_paused_until if c.flows_paused_until and c.flows_paused_until > utcnow() else None, **capabilities(c)}


def capabilities(c):
    """What the caller can do in this chat: its channel's rules, this install's settings, and whether
    our account is still connected."""
    can = channels.rules(c.channel)
    connected = c.account.status == "active" and (c.channel != WHATSAPP or bool(c.phone))
    return {"can_reply": connected and bool(c.last_inbound_at and c.last_inbound_at > utcnow() - can.reply_window),
            "replies_enabled": connected,
            "templates_enabled": can.templates,
            "media_enabled": channels.files_off(c.channel) is None,
            "sends": sorted(can.sends), "captions": can.captions, "images_per_message": can.images_per_message, "quick_replies": can.quick_replies,
            "reactions_enabled": settings.inbox_reactions_enabled if c.channel == WHATSAPP else True,
            "text_limit": can.text_limit, "text_limit_unit": can.text_limit_unit}


def _cursor(cursor):
    try:
        timestamp, cid = json.loads(base64.urlsafe_b64decode(cursor))
        when, cid = datetime.fromisoformat(timestamp), str(UUID(cid))
        if not when.tzinfo:
            raise ValueError()
    except Exception as error:
        raise HTTPException(422, "Invalid conversation cursor") from error
    return when, cid


async def accounts(session):
    return {"accounts": [account_json(a) for a in await service.visible_accounts(session)]}


async def conversations(session, q, unread, cursor, limit, channel=None, account_id=None):
    after = _cursor(cursor) if cursor else None
    # Always limited to the accounts the caller may see; a filter only narrows them.
    ids = [a.id for a in await service.visible_accounts(session)
           if channel in (None, a.channel) and account_id in (None, a.id)]
    rows = await service.conversations_page(session, ids, q, unread, after, limit) if ids else []
    page = rows[:limit]
    previews = await service.previews(session, [c.last_message_id for c in page if c.last_message_id])
    return {"conversations": [{**conversation_json(c), "preview": previews.get(c.last_message_id)} for c in page],
            "next_cursor": cursor_encode(page[-1]) if len(rows) > limit else None}


async def start_conversation(session, contact_id):
    return conversation_json(await service.start_conversation(session, contact_id))


async def messages(session, request: Request, cid, before_seq, limit):
    c, rows = await service.messages_page(session, cid, before_seq, limit)
    page = list(reversed(rows[:limit]))
    actor = current_user_id(request)
    return {"conversation": conversation_json(c), "messages": await service.hydrate(session, c, page, actor),
            "broadcasts": await service.broadcast_messages(session, c, actor),
            "before_seq": page[0].seq if len(rows) > limit else None, "through_seq": page[-1].seq if page else 0,
            "revision": c.revision}


async def posts(session, cid, after):
    return await service.own_posts(session, cid, after)


async def resume_flows(session, cid):
    return conversation_json(await service.resume_flows(session, cid))


async def read(session, background: BackgroundTasks, cid, through_seq):
    c, moved = await service.mark_read(session, cid, through_seq)
    if moved:
        from app.workers.inbox_worker import acknowledge_read
        background.add_task(acknowledge_read, cid)
    return conversation_json(c)


async def send(session, request: Request, cid, body):
    try:
        message = await sender.stage(session, cid, current_user_id(request), body)
    except (httpx.HTTPError, RuntimeError) as error:
        raise HTTPException(503, "The reply could not be queued. Check the thread before sending again.") from error
    return {"message_id": message.id, "state": "QUEUED"}


async def upload(session, file: UploadFile, kind: str, conversation_id: str | None = None):
    # The chat's own account, which is what will send it; without one, the number picked now.
    if conversation_id is not None:
        account = (await service.scoped_conversation(session, conversation_id)).account
    else:
        waba, number, _ = await active_scope(session)
        account = await ChannelRepository(session).whatsapp(waba, number) if waba and number else None
    if off := channels.files_off(account.channel if account else WHATSAPP):
        raise HTTPException(409, off)
    limits = INSTAGRAM_LIMITS if account and account.channel == INSTAGRAM else LIMITS
    if account is None or kind not in limits:
        raise HTTPException(422, "This kind of file can't be sent here")
    # Set on WhatsApp's files only.
    account_id, waba, number = account.id, account.whatsapp and account.whatsapp.waba_id, account.external_id if account.channel == WHATSAPP else None
    mime = (file.content_type or "").split(";", 1)[0].lower()
    if account.channel == WHATSAPP and mime not in MIMES[kind]:
        raise HTTPException(422, "Unsupported MIME type")
    objects, asset_id = LocalObjects(), str(uuid4())
    fd, temporary = tempfile.mkstemp(dir=objects.root)
    size, digest = 0, hashlib.sha256()
    try:
        with os.fdopen(fd, "wb") as output:
            while chunk := await file.read(65536):
                size += len(chunk)
                if size > limits[kind]:
                    raise HTTPException(413, "Attachment exceeds the size limit")
                digest.update(chunk)
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
        if account.channel == INSTAGRAM:
            mime = instagram_outgoing_type(header(temporary), kind)
        else:
            validate_type(temporary, mime, kind, size)
            if kind == "image":
                validate_outgoing_image(temporary, mime)
            await validate_codecs(temporary, kind)
        objects.commit(temporary, asset_id)
        asset = MediaAsset(id=asset_id, account_id=account_id, waba_id=waba, phone_number_id=number,
            object_key=asset_id, mime=mime, kind=kind, filename=Path(file.filename or "attachment").name[:256],
            checksum=digest.hexdigest(), size=size, state="READY")
        await service.save_asset(session, asset)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    finally:
        Path(temporary).unlink(missing_ok=True)
        await file.close()
    return {"id": asset_id, "state": "READY", "kind": kind, "filename": asset.filename}


async def download(session, asset_id: str):
    asset = await service.get_asset(session, asset_id)
    if not await service.visible_asset(session, asset):
        raise HTTPException(404, "Attachment not found")
    return _file(asset)


async def public_file(session, asset_id: str, expires: int, signature: str):
    """A file Instagram is about to deliver: the signature stands in for signing in."""
    asset = await service.get_asset(session, asset_id) if public_files.valid(asset_id, expires, signature) else None
    if asset is None:
        raise HTTPException(404, "Not found")
    return _file(asset)


def _file(asset):
    if asset.state == "EXPIRED":
        raise HTTPException(410, "Attachment has expired")
    if asset.state != "READY":
        raise HTTPException(409, f"Attachment is {asset.state.lower()}")
    path = LocalObjects().path(asset.object_key)
    if not path.is_file():
        raise HTTPException(503, "Attachment file is temporarily unavailable")
    return FileResponse(path, media_type=asset.mime, filename=asset.filename,
        content_disposition_type="attachment" if asset.kind == "document" else "inline",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store", "Content-Security-Policy": "sandbox"})


async def retry_download(session, asset_id):
    await service.retry_download(session, asset_id)
    return {"id": asset_id, "state": "PENDING"}


async def live(websocket: WebSocket):
    # HTTP middleware does not authenticate WebSockets; validate cookies and Origin explicitly.
    if not allowed_origin(websocket):
        await websocket.close(code=1008)
        return
    token = websocket.cookies.get(settings.jwt_cookie_name, "")
    try:
        scope = await service.authorized_scope(token)
    except InvalidTokenError:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    if not notifications.available:
        await websocket.close(code=1013, reason="Live updates temporarily unavailable")
        return
    listening = [templates_channel(scope[0])] if websocket.query_params.get("events") == "templates" else \
        [account_channel(account_id) for account_id in scope[1]]
    queue = notifications.subscribe(*listening)
    receive = asyncio.create_task(websocket.receive())
    pending = asyncio.create_task(queue.get())
    next_auth = monotonic() + AUTH_INTERVAL
    awaiting_pong = False

    async def emit(payload):
        await asyncio.wait_for(websocket.send_json(payload), timeout=5)

    try:
        # Register before ready so the client's catch-up cannot race subscription setup.
        await emit({"type": "ready"})
        while True:
            if monotonic() >= next_auth:
                if await service.authorized_scope(token) != scope:
                    # An account connected, disconnected or was taken away: reconnect to follow the new set.
                    await websocket.close(code=1013, reason="Accounts changed")
                    break
                if awaiting_pong:
                    await websocket.close(code=1013, reason="Heartbeat timed out")
                    break
                next_auth = monotonic() + AUTH_INTERVAL
                await emit({"type": "ping"})
                awaiting_pong = True
            done, _ = await asyncio.wait({receive, pending}, timeout=max(0, next_auth - monotonic()),
                                         return_when=asyncio.FIRST_COMPLETED)
            if receive in done:
                frame = receive.result()
                if frame["type"] == "websocket.disconnect":
                    break
                if frame.get("text") != '{"type":"pong"}':
                    await websocket.close(code=1008, reason="Unsupported frame")
                    break
                awaiting_pong = False
                receive = asyncio.create_task(websocket.receive())
            if pending in done:
                payload = pending.result()
                if payload["type"] == "unavailable":
                    await websocket.close(code=1013, reason="Live updates reconnecting")
                    break
                await emit(payload)
                pending = asyncio.create_task(queue.get())
    except InvalidTokenError:
        await websocket.close(code=4401, reason="Session ended")
    except (WebSocketDisconnect, OSError):
        pass
    except TimeoutError:
        with suppress(Exception):
            await websocket.close(code=1013, reason="Live connection timed out")
    except Exception:
        logger.warning("Inbox live session interrupted")
        with suppress(Exception):
            await websocket.close(code=1013, reason="Live updates temporarily unavailable")
    finally:
        notifications.unsubscribe(listening, queue)
        receive.cancel()
        pending.cancel()
        await asyncio.gather(receive, pending, return_exceptions=True)
