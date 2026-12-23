from fastapi import HTTPException, Request, status
from fastapi.responses import RedirectResponse

from app.core.settings import settings
from app.dependencies import current_user_id
from app.services.integrations import IntegrationService


def require_integrations_on() -> None:
    if not settings.enable_integration_feature:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


async def overview(service: IntegrationService) -> dict:
    return await service.overview()


def connect(request: Request, connector: str, service: IntegrationService) -> dict:
    return {"url": service.connect_url(connector, request.state.session_id)}


async def google_callback(
    request: Request, code: str | None, state: str | None, error: str | None, service: IntegrationService
) -> RedirectResponse:
    result = await service.finish(
        code=code, state=state, error=error, user_id=current_user_id(request), session_id=request.state.session_id)
    return RedirectResponse(
        f"{settings.frontend_url.rstrip('/')}/dashboard/integrations?google={result}", status_code=status.HTTP_303_SEE_OTHER)


async def disconnect(connection_id: str, service: IntegrationService) -> dict:
    await service.disconnect(connection_id)
    return {"message": "Disconnected"}
