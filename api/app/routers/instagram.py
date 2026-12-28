from fastapi import APIRouter, Depends, Request
from sqlmodel.ext.asyncio.session import AsyncSession

from app.controllers import instagram as controller
from app.core.db import get_session
from app.models.ids import Id
from app.schemas.instagram import InstagramConnect, InstagramStarters

router = APIRouter(prefix="/instagram", tags=["instagram"])


@router.get("/accounts")
async def instagram_accounts(request: Request, session: AsyncSession = Depends(get_session)):
    return await controller.accounts(request, session)


@router.post("/accounts", status_code=201)
async def connect_instagram(request: Request, body: InstagramConnect, session: AsyncSession = Depends(get_session)):
    """Connect an account with a token from the client's own Meta app; again, to replace its token."""
    return await controller.connect(request, body, session)


@router.get("/accounts/{account_id}/starters")
async def instagram_starters(account_id: Id, session: AsyncSession = Depends(get_session)):
    return await controller.starters(account_id, session)


@router.put("/accounts/{account_id}/starters")
async def save_instagram_starters(account_id: Id, body: InstagramStarters, session: AsyncSession = Depends(get_session)):
    """The questions and menu people can tap in a chat with this account. Replaces both."""
    return await controller.save_starters(account_id, body, session)


@router.delete("/accounts/{account_id}")
async def disconnect_instagram(account_id: Id, session: AsyncSession = Depends(get_session)):
    return await controller.disconnect(account_id, session)
