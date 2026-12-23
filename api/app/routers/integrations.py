from fastapi import APIRouter, Depends, Request

from app.controllers import integrations as controller
from app.models.ids import Id
from app.services.integrations import IntegrationService, get_integration_service

router = APIRouter(prefix="/integrations", tags=["integrations"], dependencies=[Depends(controller.require_integrations_on)])


@router.get("")
async def list_integrations(service: IntegrationService = Depends(get_integration_service)):
    return await controller.overview(service)


@router.get("/google/callback")
async def google_callback(
    request: Request, code: str | None = None, state: str | None = None, error: str | None = None,
    service: IntegrationService = Depends(get_integration_service),
):
    """Google sends the browser here after its consent screen."""
    return await controller.google_callback(request, code, state, error, service)


@router.post("/{connector}/connect")
async def connect_integration(connector: str, request: Request, service: IntegrationService = Depends(get_integration_service)):
    return controller.connect(request, connector, service)


@router.delete("/connections/{connection_id}")
async def disconnect_integration(connection_id: Id, service: IntegrationService = Depends(get_integration_service)):
    return await controller.disconnect(connection_id, service)
