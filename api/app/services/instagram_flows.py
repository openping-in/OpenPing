"""Starts flows from what people do on Instagram (channels.instagram.flow_event).

Unlike on WhatsApp, which flows an event is for is decided here, before a run starts: the default reply
is only for messages no other flow takes, and a comment gets one DM, so it goes to one flow."""

from contextlib import nullcontext
from datetime import datetime, timezone

from sqlmodel.ext.asyncio.session import AsyncSession
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError

from app.channels import instagram
from app.core.settings import settings
from app.models.channels import INSTAGRAM, InstagramConnection
from app.models.contacts import Contact
from app.models.flows import FlowWorkflow
from app.models.templates import utcnow
from app.plugins import hooks
from app.repositories.channels import ChannelRepository
from app.repositories.flows import FlowRepository
from app.services.flow_trigger import answer_wait
from app.temporal.activities.trigger_nodes.keyword_trigger import KeywordTriggerInput, keyword_trigger
from app.temporal.client import FLOW_TASK_QUEUE, get_client
from app.temporal.workflows.flow_workflow import FlowWorkflow as FlowRun
from app.temporal.workflows.flow_workflow import FlowWorkflowInput
from app.utils.node_catalog import NODE_CATALOG


def trigger_of(flow: FlowWorkflow) -> tuple[str, dict]:
    node = next(n for n in flow.graph["nodes"] if NODE_CATALOG[n["type"]].kind == "trigger")
    return node["type"], NODE_CATALOG[node["type"]].properties.model_validate(node["properties"]).model_dump()


async def _has_keyword(props: dict, event: dict) -> bool:
    if props.get("match") == "any":
        return True
    source = "button_reply" if event.get("payload") else "text"
    rules = {k: props[k] for k in ("keywords", "match_mode", "whole_words", "ignore_case_accents", "ignore_spaces_emoji")}
    return bool(await keyword_trigger(KeywordTriggerInput(
        message_from_potential_contact_or_contact=event["text"], source=source, look_in=props.get("look_in", [source]), **rules)))


async def matching(flows: list[FlowWorkflow], event: dict) -> list[FlowWorkflow]:
    """The flows an event starts. `flows` are live, oldest first."""
    triggers = [(flow, *trigger_of(flow)) for flow in flows]

    async def of(kind: str) -> list[FlowWorkflow]:
        return [flow for flow, trigger, props in triggers if trigger == kind and await _has_keyword(props, event)]

    if event["kind"] == "comment":
        found = [(props["where"] == "chosen", props["match"] == "keywords", flow) for flow, trigger, props in triggers
                 if trigger == "ig_comment_trigger" and (props["include_replies"] or not event["reply"])
                 and (props["where"] == "all" or {p["id"] for p in props["posts"]} & set(event["posts"])) and await _has_keyword(props, event)]
        # The most specific one; of two alike, the older.
        return [max(found, key=lambda f: f[:2])[2]] if found else []
    if referral := event["referral"]:
        ref, ad = str(referral.get("ref") or ""), bool(referral.get("ad_id")) or str(referral.get("source") or "").upper() == "ADS"
        found = [flow for flow, trigger, props in triggers if trigger == "ig_ref_trigger"
                 and (ref and ref in {r.strip() for r in props["refs"]} or ad and props["ads"])]
        if found or event["kind"] == "referral":
            return found
    if event["kind"] == "story_mention":
        return [flow for flow, trigger, _ in triggers if trigger == "ig_story_mention_trigger"]
    found = await of("ig_story_reply_trigger") if event["kind"] == "story_reply" else []
    return found or await of("keyword_trigger") or [flow for flow, trigger, _ in triggers if trigger == "ig_default_trigger"]


def _run_id(flow: FlowWorkflow, account_id: str, event: dict) -> str:
    trigger, props = trigger_of(flow)
    if trigger == "ig_default_trigger" and props["every"] == "day":
        return f"flow-{flow.id}-{account_id}-{event['from']}-{utcnow():%Y-%m-%d}"
    # One run per flow and event, so a webhook redelivery is a no-op.
    return f"flow-{flow.id}-{event['id']}"


def _reply(event: dict) -> dict:
    """The event as an answer to a waiting step, in flow_messages.reply_of's shape."""
    return {"id": event["id"], "type": "instagram", "timestamp": event["timestamp"], "reply_type": None, "reply_id": event["payload"],
            "flow_token": None, "text": event["text"], "fields": {}}


async def start_instagram_flows(session: AsyncSession, events: list[tuple[str, dict]]) -> None:
    """`events` are (our account's ID, flow_event) pairs, already stored by the inbox."""
    client = None
    for account_id, event in events:
        account = await ChannelRepository(session).get(account_id)
        if not settings.instagram_enabled or account is None or account.status != "active" or await session.get(InstagramConnection, account_id) is None:
            continue
        with await hooks.instagram_scope(session, account.org_id) if hooks.instagram_scope is not None else nullcontext():
            live = [f for f in await FlowRepository(session).live(INSTAGRAM) if f.account_id in (None, account_id)]
        chat = await instagram.conversation(session, account, event["from"])
        found = None
        if event["kind"] != "comment":
            if chat and chat.flows_paused_until and chat.flows_paused_until > utcnow():
                continue
            if event["referral"]:
                # Opening a link asks for its flow, even in the middle of another.
                found = await matching(live, event)
            if not found and event["kind"] in ("message", "story_reply"):
                client = client or await get_client()
                if await answer_wait(session, client, account_id, event["from"], _reply(event), since=chat.flows_stopped_at if chat else None):
                    continue
        if found is None:
            found = await matching(live, event)
        if not found:
            continue
        contact = await session.get(Contact, chat.contact_id) if chat and chat.contact_id else None
        name = contact.name if contact else chat.profile_name if chat else event.get("username", "")
        sent_at = event.get("timestamp")
        client = client or await get_client()
        for flow in found:
            try:
                await client.start_workflow(
                    FlowRun.run,
                    FlowWorkflowInput(
                        graph=flow.graph, contact_phone=event["from"], message=event["text"], source=event["kind"],
                        phone_number_id=account_id, message_id=event["id"], contact_name="" if name == instagram.NO_NAME else name,
                        received_at=datetime.fromtimestamp(sent_at, timezone.utc).isoformat() if sent_at else None,
                        channel=INSTAGRAM, comment_id=event["id"] if event["kind"] == "comment" else None,
                    ),
                    id=_run_id(flow, account_id, event), task_queue=FLOW_TASK_QUEUE, id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                )
            except WorkflowAlreadyStartedError:
                pass
