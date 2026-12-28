from fastapi import HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from sqlmodel.ext.asyncio.session import AsyncSession

from app.utils import flow_media as media
from app.controllers import instagram
from app.core import meta_lookup
from app.models.channels import INSTAGRAM
from app.repositories.channels import ChannelRepository
from app.services.inbox import posts_of
from app.models.flows import FlowWorkflow
from app.utils.node_catalog import NODE_CATALOG
from app.schemas.flows import FlowGraph, FlowWorkflowCreate, FlowWorkflowUpdate
from app.services.flows import FlowService
from app.dependencies import current_user_id


async def _out(service: FlowService, flow: FlowWorkflow) -> dict:
    # Read back with today's settings: a step saved before a setting existed gets its default.
    graph = FlowGraph.model_validate(flow.graph).model_dump()
    return {**flow.model_dump(), "graph": graph, "problems": await service.problems(flow)}


def node_catalog() -> dict:
    return {
        node_type: {
            "kind": spec.kind,
            "label": spec.label,
            "group": spec.group,
            "window": spec.window,
            "tag": spec.tag,
            "channels": spec.channels,
            # Its ports follow its settings (see CatalogNode.ports); "outputs" are the defaults'.
            "waits": hasattr(spec.properties, "reply_ports"),
            "outputs": list(spec.ports(spec.properties().model_dump())),
            "defaults": spec.properties().model_dump(),
        }
        for node_type, spec in NODE_CATALOG.items()
    }


async def check(request: Request, graph: FlowGraph, service: FlowService, channel: str) -> list[dict]:
    return await service.check(current_user_id(request), graph, channel)


async def accounts(session: AsyncSession) -> list[dict]:
    """The numbers and profiles a flow can name, for the builder."""
    on = await instagram.allowed(session)
    return [{"id": a.id, "channel": a.channel, "name": a.name, "external_id": a.external_id}
            for a in await ChannelRepository(session).visible() if a.status == "active" and (a.channel != INSTAGRAM or on)]


async def instagram_posts(session: AsyncSession, account_id: str, after: str | None) -> dict:
    account = next((a for a in await ChannelRepository(session).visible() if a.id == account_id and a.channel == INSTAGRAM), None)
    if account is None:
        raise HTTPException(404, "Instagram account not found")
    return await posts_of(session, account, after)


async def list_flows(request: Request, service: FlowService) -> list[dict]:
    return [await _out(service, flow) for flow in await service.list_owned(current_user_id(request))]


async def get_flow(request: Request, service: FlowService, flow_id: str) -> dict:
    return await _out(service, await service.get_owned(current_user_id(request), flow_id))


async def create_flow(request: Request, body: FlowWorkflowCreate, service: FlowService) -> dict:
    return await _out(service, await service.create(current_user_id(request), body))


async def update_flow(request: Request, flow_id: str, body: FlowWorkflowUpdate, service: FlowService) -> dict:
    flow = await service.update(current_user_id(request), flow_id, body)
    if body.status == "live" and flow.channel == INSTAGRAM:
        await instagram.resubscribe(service.repo.session, flow.account_id)
    return await _out(service, flow)


async def delete_flow(request: Request, flow_id: str, service: FlowService) -> None:
    await service.delete(current_user_id(request), flow_id)


async def media_library(request: Request, kind: str, service: FlowService) -> list[dict]:
    return [media.media_json(m) for m in await service.media_library(current_user_id(request), kind)]


async def upload_media(request: Request, kind: str, file: UploadFile, service: FlowService) -> dict:
    return await media.upload(current_user_id(request), kind, file, service)


async def media_file(request: Request, media_id: str, service: FlowService) -> FileResponse:
    return media.file_response(await service.owned_media(current_user_id(request), media_id))


async def whatsapp_flows(session: AsyncSession) -> list[dict]:
    return await meta_lookup.whatsapp_flows(session)


async def catalogs(session: AsyncSession) -> list[dict]:
    return await meta_lookup.catalogs(session)


async def catalog_products(session: AsyncSession, catalog_id: str, q: str) -> list[dict]:
    return await meta_lookup.products(session, catalog_id, q)
