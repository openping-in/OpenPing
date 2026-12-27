from fastapi import APIRouter, Depends, Request
from sqlmodel.ext.asyncio.session import AsyncSession

from app.controllers import instagram as controller
from app.core.db import get_session
from app.models.ids import Id
from app.schemas.instagram import InstagramConnect

router = APIRouter(prefix="/instagram", tags=["instagram"])


@router.get("/accounts")
async def instagram_accounts(request: Request, session: AsyncSession = Depends(get_session)):
    return await controller.accounts(request, session)


@router.post("/accounts", status_code=201)
async def connect_instagram(request: Request, body: InstagramConnect, session: AsyncSession = Depends(get_session)):
    """Connect an account with a token from the client's own Meta app; again, to replace its token."""
    return await controller.connect(request, body, session)


@router.delete("/accounts/{account_id}")
async def disconnect_instagram(account_id: Id, session: AsyncSession = Depends(get_session)):
    return await controller.disconnect(account_id, session)
