from fastapi import APIRouter, Depends, Query, Request
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import get_session
from app.controllers import instagram
from app.controllers import webhooks as controller

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.get("/whatsapp")
async def verify_whatsapp_webhook(
    mode: str | None = Query(default=None, alias="hub.mode"),
    token: str | None = Query(default=None, alias="hub.verify_token"),
    challenge: str | None = Query(default=None, alias="hub.challenge"),
):
    return controller.verify_subscription(mode, token, challenge)


@router.get("/instagram")
async def verify_instagram_webhook(
    mode: str | None = Query(default=None, alias="hub.mode"),
    token: str | None = Query(default=None, alias="hub.verify_token"),
    challenge: str | None = Query(default=None, alias="hub.challenge"),
    session: AsyncSession = Depends(get_session),
):
    return await instagram.verify_subscription(session, mode, token, challenge)


@router.post("/instagram")
async def receive_instagram_webhook(request: Request, session: AsyncSession = Depends(get_session)):
    return await instagram.receive_event(request, session)


@router.post("/whatsapp")
async def receive_whatsapp_webhook(
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    return await controller.receive_event(request, session)
