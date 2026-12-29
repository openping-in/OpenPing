from fastapi import Depends, HTTPException, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import get_session
from app.utils.flow_media import file_refs
from app.models.flows import FlowMedia, FlowWorkflow
from app.plugins import hooks
from app import channels
from app.models.channels import INSTAGRAM
from app.utils.inbox_media import INSTAGRAM_LIMITS, INSTAGRAM_SENDS
from app.utils.node_catalog import NODE_CATALOG
from app.repositories.channels import ChannelRepository
from app.repositories.flows import FlowRepository
from app.schemas.flows import FlowGraph, FlowWorkflowCreate, FlowWorkflowUpdate
from app.models.templates import utcnow


class FlowService:
    def __init__(self, repo: FlowRepository):
        self.repo = repo

    async def media_problems(self, owner_id: str, graph: dict, channel: str) -> list[dict]:
        """File checks problems() can't do without the database: the file exists, is the owner's and
        is the right kind, and a voice note is OGG."""
        refs = {n["id"]: file_refs(n) for n in graph["nodes"]}
        ids = {media_id for rs in refs.values() for media_id, _ in rs}
        if not ids:
            return []
        found = await self.repo.media_by_ids(ids)
        nodes = {n["id"]: n for n in graph["nodes"]}
        out = []
        for node_id, rs in refs.items():
            node = nodes[node_id]
            label = NODE_CATALOG[node["type"]].label
            for media_id, kind in rs:
                media = found.get(media_id)
                if media is None or not hooks.owns(media.owner_id, owner_id) or media.kind != kind:
                    text = "The chosen file is gone; choose another"
                elif node["properties"].get("voice") and media.mime != "audio/ogg":
                    text = "Voice messages need an OGG (Opus) file"
                elif channel == INSTAGRAM and kind not in INSTAGRAM_SENDS:
                    continue  # its step can't be used there at all, which problems() says
                elif channel == INSTAGRAM and media.mime not in INSTAGRAM_SENDS[kind][0]:
                    text = INSTAGRAM_SENDS[kind][1]
                elif channel == INSTAGRAM and media.size > INSTAGRAM_LIMITS[kind]:
                    text = f"Instagram takes files up to {INSTAGRAM_LIMITS[kind] // 1024**2} MB here"
                elif channel == INSTAGRAM and (off := channels.files_off(INSTAGRAM)):
                    text = off
                else:
                    continue
                out.append({"node_id": node_id, "message": f"{label}: {text[0].lower()}{text[1:]}", "text": text})
        return out

    async def problems(self, flow: FlowWorkflow) -> list[dict]:
        return FlowGraph.model_validate(flow.graph).problems(flow.channel) + await self.media_problems(flow.owner_id, flow.graph, flow.channel)

    async def check(self, owner_id: str, graph: FlowGraph, channel: str) -> list[dict]:
        return graph.problems(channel) + await self.media_problems(owner_id, graph.model_dump(), channel)

    async def _check_account(self, channel: str, account_id: str | None) -> None:
        if account_id is None:
            return
        accounts = await ChannelRepository(self.repo.session).visible()
        if channel != INSTAGRAM or not any(a.id == account_id and a.channel == INSTAGRAM for a in accounts):
            raise HTTPException(422, "Choose one of your Instagram accounts")

    async def get_owned(self, owner_id: str, flow_id: str) -> FlowWorkflow:
        flow = await self.repo.get(flow_id)
        if flow is None or not hooks.owns(flow.owner_id, owner_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Flow not found")
        return flow

    async def list_owned(self, owner_id: str) -> list[FlowWorkflow]:
        return await self.repo.list_owned(owner_id)

    async def create(self, owner_id: str, body: FlowWorkflowCreate) -> FlowWorkflow:
        await self._check_account(body.channel, body.account_id)
        return await self.repo.save(FlowWorkflow(owner_id=owner_id, **body.model_dump()))

    async def update(self, owner_id: str, flow_id: str, body: FlowWorkflowUpdate) -> FlowWorkflow:
        flow = await self.get_owned(owner_id, flow_id)
        for field, value in body.model_dump(exclude_none=True).items():
            setattr(flow, field, value)
        if "account_id" in body.model_fields_set:
            await self._check_account(flow.channel, body.account_id)
            flow.account_id = body.account_id

        # Drafts may be half-built; a live flow must be complete.
        problems = await self.problems(flow)
        if flow.status == "live" and problems:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="A live flow must be complete: " + "; ".join(p["message"] for p in problems),
            )

        flow.updated_at = utcnow()
        return await self.repo.save(flow)

    async def delete(self, owner_id: str, flow_id: str) -> None:
        await self.repo.delete(await self.get_owned(owner_id, flow_id))

    async def save_media(self, media: FlowMedia) -> FlowMedia:
        return await self.repo.save(media)

    async def media_library(self, owner_id: str, kind: str) -> list[FlowMedia]:
        return await self.repo.media_library(owner_id, kind, 100)

    async def owned_media(self, owner_id: str, media_id: str) -> FlowMedia:
        media = await self.repo.get_media(media_id)
        if media is None or not hooks.owns(media.owner_id, owner_id):
            raise HTTPException(404, "File not found")
        return media


def get_flow_service(session: AsyncSession = Depends(get_session)) -> FlowService:
    return FlowService(FlowRepository(session))
