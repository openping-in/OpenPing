"""Connecting Instagram accounts, and Meta's webhook for them. One URL serves every account: the
payload names the account, whose own app secret then checks the signature."""

import json
import logging
import secrets

from fastapi import HTTPException, Request, Response
from instagram_sdk import Instagram, InstagramError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.channels.instagram import subscribe
from app.controllers.webhooks import read_body, verify_signature
from app.core.settings import settings
from app.dependencies import current_user_id
from app.models.channels import INSTAGRAM, ChannelAccount, InstagramConnection
from app.models.templates import utcnow
from app.plugins import hooks
from app.repositories.channels import ChannelRepository
from app.schemas.instagram import InstagramConnect, InstagramStarters

logger = logging.getLogger(__name__)


async def allowed(session: AsyncSession) -> bool:
    return settings.instagram_enabled and (hooks.instagram_allowed is None or await hooks.instagram_allowed(session))


async def _require(session: AsyncSession) -> None:
    if not await allowed(session):
        raise HTTPException(404, "Instagram isn't available")


async def _webhook_url(request: Request, session: AsyncSession) -> str:
    if hooks.instagram_webhook_url is not None:
        return await hooks.instagram_webhook_url(request, session)
    return f"{(settings.public_api_url or str(request.base_url)).rstrip('/')}/webhooks/instagram"


def _public(url: str, account: ChannelAccount, connection: InstagramConnection | None) -> dict:
    """The token and app secret never leave."""
    return {"id": account.id, "username": account.name, "external_id": account.external_id, "status": account.status,
            "webhook_url": url,
            "webhook_verify_token": connection.webhook_verify_token if connection else None,
            "token_expires_at": connection.token_expires_at if connection else None}


async def accounts(request: Request, session: AsyncSession) -> dict:
    if not await allowed(session):
        return {"available": False, "accounts": []}
    rows = [a for a in await ChannelRepository(session).visible() if a.channel == INSTAGRAM and a.status != "disconnected"]
    url = await _webhook_url(request, session)
    return {"available": True, "accounts": [_public(url, a, await session.get(InstagramConnection, a.id)) for a in rows]}


async def connect(request: Request, body: InstagramConnect, session: AsyncSession) -> dict:
    await _require(session)
    try:
        me = await Instagram(body.access_token).me()
        external_id = str(me.get("user_id") or "")
        if not external_id:
            raise HTTPException(400, "This token isn't an Instagram professional account's")
        # Before anything is changed at Meta: another organization's account stays theirs.
        channels = ChannelRepository(session)
        existing = await channels.owner(INSTAGRAM, external_id)
        if existing is not None and existing != hooks.current_org():
            raise HTTPException(409, "This Instagram account is connected to another workspace")
        comments = await subscribe(Instagram(body.access_token, account_id=external_id))
    except InstagramError as error:
        raise HTTPException(400 if error.refused else 502, error.message) from error
    account = await channels.ensure(INSTAGRAM, external_id, hooks.current_org(), name=me.get("username"), status="active",
                                    connected_by=current_user_id(request))
    connection = await session.get(InstagramConnection, account.id)
    if connection is None:
        # Kept when only the token is replaced: it is already pasted into Meta's dashboard.
        connection = InstagramConnection(account_id=account.id, access_token="", app_secret="", webhook_verify_token=secrets.token_urlsafe(24))
    connection.access_token, connection.app_secret = body.access_token, body.app_secret
    # Meta doesn't say how old a pasted token is: unknown until it is renewed, a day from now.
    connection.token_expires_at, connection.updated_at = None, utcnow()
    session.add(connection)
    await session.commit()
    await session.refresh(account)
    await session.refresh(connection)
    return {**_public(await _webhook_url(request, session), account, connection), "comments": comments}


async def resubscribe(session: AsyncSession, account_id: str | None) -> None:
    """Best effort, as a flow goes live: an account connected before flows ran on Instagram doesn't get
    comments yet."""
    for account in await ChannelRepository(session).visible():
        connection = await session.get(InstagramConnection, account.id) if account.channel == INSTAGRAM and account_id in (None, account.id) else None
        if connection is None:
            continue
        try:
            await subscribe(Instagram(connection.access_token, account_id=account.external_id, timeout=10))
        except InstagramError as error:
            logger.warning("Instagram account %s not subscribed again: %s", account.id, error.message)


async def _client(session: AsyncSession, account_id: str) -> Instagram:
    await _require(session)
    account = next((a for a in await ChannelRepository(session).visible() if a.id == account_id and a.channel == INSTAGRAM), None)
    connection = await session.get(InstagramConnection, account.id) if account else None
    if connection is None:
        raise HTTPException(404, "Instagram account not found")
    return Instagram(connection.access_token, account_id=account.external_id, timeout=15)


async def starters(account_id: str, session: AsyncSession) -> dict:
    """The questions and menu Instagram shows in a chat. Kept by Meta only."""
    client = await _client(session, account_id)
    try:
        found = [(await client.request("GET", "me/messenger_profile", params={"fields": name})) for name in ("ice_breakers", "persistent_menu")]
    except InstagramError as error:
        raise HTTPException(502, error.message) from error
    questions, menu = (_actions(answer, name) for answer, name in zip(found, ("ice_breakers", "persistent_menu")))
    return {"questions": [str(a.get("question") or "") for a in questions],
            "menu": [{"title": str(a.get("title") or ""), "url": a.get("url") or ""} for a in menu]}


def _actions(answer: dict, name: str) -> list[dict]:
    """The items of the first locale: this app sets only one."""
    rows = answer.get(name) or answer.get("data") or []
    first = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
    nested = first.get(name)  # Meta's samples differ on whether `data` holds the list or a wrapper of it.
    if isinstance(nested, list) and nested and isinstance(nested[0], dict):
        first = nested[0]
    return [a for a in first.get("call_to_actions") or [] if isinstance(a, dict)]


async def save_starters(account_id: str, body: InstagramStarters, session: AsyncSession) -> dict:
    client = await _client(session, account_id)
    # A tap arrives as a message with this text, which a flow's keyword then matches.
    wanted = {"ice_breakers": [{"call_to_actions": [{"question": q, "payload": q} for q in body.questions]}] if body.questions else [],
              "persistent_menu": [{"locale": "default", "call_to_actions": [
                  {"type": "web_url", "title": m.title, "url": m.url} if m.url else {"type": "postback", "title": m.title, "payload": m.title}
                  for m in body.menu]}] if body.menu else []}
    try:
        for name, rows in wanted.items():
            if rows:
                await client.request("POST", "me/messenger_profile", json={**({"platform": "instagram"} if name == "ice_breakers" else {}), name: rows})
            else:
                await client.request("DELETE", "me/messenger_profile", json={"fields": [name]})
    except InstagramError as error:
        raise HTTPException(400 if error.refused else 502, error.message) from error
    return body.model_dump()


async def disconnect(account_id: str, session: AsyncSession) -> dict:
    await _require(session)
    account = next((a for a in await ChannelRepository(session).visible() if a.id == account_id and a.channel == INSTAGRAM
                    and a.status != "disconnected"), None)
    if account is None:
        raise HTTPException(404, "Instagram account not found")
    connection = await session.get(InstagramConnection, account.id)
    token, external_id = connection.access_token if connection else None, account.external_id
    account.status = "disconnected"
    session.add(account)
    if connection:
        await session.delete(connection)
    await session.commit()
    if token:
        try:
            await Instagram(token, account_id=external_id).unsubscribe()
        except InstagramError as error:
            logger.warning("Instagram account %s not unsubscribed: %s", account_id, error.message)
    return {"disconnected": True}


async def verify_subscription(session: AsyncSession, mode: str | None, token: str | None, challenge: str | None):
    known = token and (await session.exec(select(InstagramConnection.account_id).where(
        InstagramConnection.webhook_verify_token == token))).first()
    if not settings.instagram_enabled or mode != "subscribe" or not known:
        raise HTTPException(403, "Verification failed")
    if not challenge:
        raise HTTPException(400, "Missing hub.challenge")
    return Response(content=challenge, media_type="text/plain")


async def receive_event(request: Request, session: AsyncSession) -> dict:
    from app.workers.webhook_worker import publish_for
    if not settings.instagram_enabled:
        raise HTTPException(404, "Not Found")
    body = await read_body(request)
    try:
        # Read before the signature is checked, only to pick whose secret checks it.
        external_id = str(json.loads(body)["entry"][0]["id"])
    except (ValueError, KeyError, IndexError, TypeError):
        raise HTTPException(400, "Unrecognized webhook") from None
    account = await ChannelRepository(session).find(INSTAGRAM, external_id)
    connection = await session.get(InstagramConnection, account.id) if account else None
    if connection is None:
        # Not an outage: asking Meta to retry for an account nobody has here would never end.
        raise HTTPException(404, "Unknown account")
    verify_signature(body, request.headers.get("x-hub-signature-256"), app_secret=connection.app_secret)
    try:
        receipt_id = await publish_for(body, account.id)
    except Exception as error:
        logger.warning("Instagram webhook not confirmed by broker: %s", type(error).__name__)
        raise HTTPException(503, "Webhook was not durably confirmed; retry later") from error
    return {"received": True, "receipt_id": receipt_id}
