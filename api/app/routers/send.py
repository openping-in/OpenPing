from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.dependencies import current_user_id
from app.models.ids import Id
from app.schemas.send import SendRequest
from app.services import send as service
from app.services.inbox import inbox_session

router = APIRouter(prefix="/send", tags=["send"])


@router.post("", status_code=202)
async def send_message(body: SendRequest, request: Request, session: AsyncSession = Depends(inbox_session)):
    """Send a template to a phone number. Repeating a `reference` within 24 hours returns the first message."""
    return await service.send(session, request, current_user_id(request), body, once=False)


@router.get("", status_code=202)
async def send_message_from_link(
    request: Request, response: Response,
    to: str = Query(), template_id: str = Query(), reference: str | None = Query(default=None),
    session: AsyncSession = Depends(inbox_session),
):
    """The same send for software that can only open a link. The template's blanks go in as `body.1=Priya`,
    `buttons.0=track/1042` and `header.link=https://…`. The same link opened again within 60 seconds doesn't send."""
    # A signed-in browser would send for any site that links here.
    if not getattr(request.state, "api_token", False):
        raise HTTPException(403, "Use an API token to send from a link")
    response.headers["Cache-Control"] = "no-store"
    variables: dict[str, dict[str, str]] = {}
    for name, value in request.query_params.items():
        section, dot, key = name.partition(".")
        if dot and section in {"header", "body", "buttons"}:
            variables.setdefault(section, {})[key] = value
    if to.startswith(" "):
        to = f"+{to[1:]}"  # a + written straight into a link arrives as a space
    try:
        body = SendRequest(to=to, template_id=template_id, reference=reference, variables=variables)
    except ValidationError as error:
        raise RequestValidationError([{**e, "loc": ("query", *e["loc"])} for e in error.errors(include_context=False)]) from error
    return await service.send(session, request, current_user_id(request), body, once=True)


@router.get("/{message_id}")
async def message_status(message_id: Id, session: AsyncSession = Depends(inbox_session)):
    """Where a message is: QUEUED, IN_FLIGHT, ACCEPTED, SENT, DELIVERED, READ, FAILED (with `error`) or UNKNOWN."""
    return await service.status(session, message_id)
