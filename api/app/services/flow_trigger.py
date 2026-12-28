"""Routes each message a contact sends us. If a run is waiting for that contact's reply, the
message is its answer; otherwise every live flow starts and its trigger node decides whether the
rest of it runs."""

from contextlib import nullcontext
from datetime import datetime, timezone
from decimal import Decimal

from sqlmodel.ext.asyncio.session import AsyncSession
from temporalio.common import WorkflowIDReusePolicy
from temporalio.service import RPCError, RPCStatusCode
from temporalio.exceptions import WorkflowAlreadyStartedError

from app.repositories.contacts import ContactRepository
from app.services.contacts import ContactService
from app.utils.flow_messages import payload_tag, reply_of
from app.models.flows import FlowWait
from app.repositories.flows import FlowRepository
from app.temporal.client import FLOW_TASK_QUEUE, get_client
from app.temporal.workflows.flow_workflow import FlowWorkflow as FlowRun
from app.temporal.workflows.flow_workflow import FlowWorkflowInput
from app.models.templates import utcnow
from app.core.whatsapp_connection import active_scope
from app.plugins import hooks
from app.utils.node_catalog import NODE_CATALOG, CatalogNode


# Not a message from the contact: nothing to start a flow with.
_NOT_MESSAGES = {"reaction", "system", "unsupported", "errors"}


def _order_text(order: dict) -> str:
    """A cart as {{trigger.text}}: "3 items, 1500.00 INR". WhatsApp sends product IDs, not names."""
    items = order.get("product_items") or []
    try:
        count = sum(int(i["quantity"]) for i in items)
        total = sum(int(i["quantity"]) * Decimal(str(i["item_price"])) for i in items)
        return f"{count} {'item' if count == 1 else 'items'}, {total:.2f} {items[0]['currency']}"
    except (KeyError, IndexError, TypeError, ValueError, ArithmeticError):
        return "New order"


def _text_and_source(message: dict) -> tuple[str, str] | None:
    """What the trigger reads: (text, source). A message without text, like a voice note, is
    ("", "other"), for triggers that take any message (CatalogNode.any_message)."""
    kind = message.get("type")
    if kind in _NOT_MESSAGES:
        return None
    text, source = None, None
    if kind == "order":
        return _order_text(message.get("order") or {}), "order"
    if kind == "text":
        text, source = (message.get("text") or {}).get("body"), "text"
    elif kind == "button":
        text, source = (message.get("button") or {}).get("text"), "button_reply"
    elif kind == "interactive":
        interactive = message.get("interactive") or {}
        for source in ("button_reply", "list_reply"):
            if source in interactive:
                text = interactive[source].get("title")
                break
    elif kind in ("image", "video", "document"):
        text, source = (message.get(kind) or {}).get("caption"), "media_caption"
    return (text, source) if text else ("", "other")


def _trigger(flow) -> CatalogNode | None:
    return next((s for node in flow.graph["nodes"] if (s := NODE_CATALOG.get(node["type"])) and s.kind == "trigger"), None)


def _starts_on(flow, source: str) -> bool:
    """Whether a message from `source` can start this flow; its trigger then reads the message."""
    spec = _trigger(flow)
    if spec is None:
        return False
    if spec.starts_on:
        return spec.starts_on == source
    return spec.any_message or source not in ("other", "order")


def _sent_at(message: dict) -> str | None:
    """When the contact sent it, which starts the 24-hour reply window."""
    try:
        return datetime.fromtimestamp(int(message["timestamp"]), timezone.utc).isoformat()
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


async def _answer_wait(session: AsyncSession, client, phone_number_id: str, message: dict) -> bool:
    """Hands the message to the run waiting on this contact: the run whose WhatsApp Flow it submits,
    else the newest. False if none is."""
    reply = reply_of(message)
    repo = FlowRepository(session)
    waits = await repo.open_waits(phone_number_id, str(message["from"]), utcnow())
    # A Flow's submission carries its run's workflow ID as the flow token, and a template's quick
    # reply the tag of the run and step that sent it (messages.quick_reply_payload).
    tag = str((reply["fields"] or {}).get("id") or "").partition(":")[0] if reply["type"] == "button" else None

    def sent_it(wait: FlowWait) -> bool:
        return wait.workflow_id == reply["flow_token"] or (tag and tag == payload_tag(f"{wait.workflow_id}:{wait.node_id}"))

    for wait in sorted(waits, key=lambda w: not sent_it(w)):
        try:
            await client.get_workflow_handle(wait.workflow_id).signal(FlowRun.reply, reply)
            return True
        except RPCError as error:
            if error.status != RPCStatusCode.NOT_FOUND:
                raise
            # The run has ended without clearing its row (e.g. it was terminated).
            await repo.delete(wait)
    return False


async def start_flows(session: AsyncSession, messages: list[tuple[str, dict]]) -> None:
    """`messages` are (receiving phone_number_id, message) pairs."""
    client, live = None, {}
    for number, message in messages:
        if not message.get("id") or not message.get("from"):
            continue
        waba, phone_number_id, connection = await active_scope(session, phone_number_id=number)
        # Only checked here: the send activity reads the token itself.
        if not (connection and connection.access_token):
            continue
        if client is None:
            client = await get_client()
        if waba not in live:
            with await hooks.waba_scope(session, waba) if hooks.waba_scope is not None else nullcontext():
                live[waba] = await FlowRepository(session).live()
        # A run asked them something: this is their answer, even if it also matches a keyword.
        # Switching a flow off doesn't stop its runs that are already waiting.
        # An order isn't an answer: when a flow handles orders, it gets every one.
        parsed = _text_and_source(message)
        takes_order = parsed is not None and parsed[1] == "order" and any(
            (spec := _trigger(flow)) and spec.starts_on == "order" for flow in live[waba])
        if not takes_order and await _answer_wait(session, client, phone_number_id, message):
            continue
        if parsed is None:
            continue
        text, source = parsed
        # Stored by the inbox from the contact's WhatsApp profile, just before this runs.
        contact = await ContactService(ContactRepository(session)).find_by_phone(waba, str(message["from"]))
        for flow in live[waba]:
            if not _starts_on(flow, source):
                continue
            try:
                await client.start_workflow(
                    FlowRun.run,
                    FlowWorkflowInput(
                        graph=flow.graph,
                        contact_phone=str(message["from"]),
                        message=text,
                        source=source,
                        phone_number_id=phone_number_id,
                        message_id=str(message["id"]),
                        received_at=_sent_at(message),
                        contact_name=contact.name if contact else "",
                    ),
                    # One run per flow per wamid, so a webhook redelivery is a no-op.
                    id=f"flow-{flow.id}-{message['id']}",
                    task_queue=FLOW_TASK_QUEUE,
                    id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                )
            except WorkflowAlreadyStartedError:
                pass
