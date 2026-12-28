"""Which inbound messages may start flows: anything the contact sends, text or not, for triggers that
take any message; but no keyword matches a message without text, and reactions and system notices
start nothing. An order starts the flows that handle orders, and only those. Offline."""

import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from app.services import flow_trigger
from app.services.flow_trigger import _text_and_source
from app.temporal.activities.trigger_nodes.keyword_trigger import KeywordTriggerInput, keyword_trigger

failures: list[str] = []


def check(label: str, ok: bool) -> None:
    print(("PASS " if ok else "FAIL ") + label)
    if not ok:
        failures.append(label)


ORDER = {"id": "wamid.o", "from": "919800000000", "type": "order", "order": {"catalog_id": "c", "product_items": [
    {"product_retailer_id": "TEA", "quantity": 2, "item_price": 499.5, "currency": "INR"},
    {"product_retailer_id": "MUG", "quantity": "1", "item_price": "501", "currency": "INR"}]}}
TEXT = {"id": "wamid.t", "from": "919800000000", "type": "text", "text": {"body": "hi"}}


async def started(message: dict, *triggers: str, waiting: bool = False) -> tuple[list[str], bool]:
    """The live flows a message starts, by trigger, and whether a waiting run got it instead."""
    client = MagicMock(start_workflow=AsyncMock())
    flows = [SimpleNamespace(id=t, graph={"nodes": [{"id": "t", "type": t}]}) for t in triggers]
    answer = AsyncMock(return_value=waiting)
    with patch.object(flow_trigger, "active_scope", AsyncMock(return_value=("w", "1", SimpleNamespace(access_token="x")))), \
            patch.object(flow_trigger, "get_client", AsyncMock(return_value=client)), \
            patch.object(flow_trigger, "FlowRepository", lambda _: SimpleNamespace(live=AsyncMock(return_value=flows))), \
            patch.object(flow_trigger, "ContactService", lambda _: SimpleNamespace(find_by_phone=AsyncMock(return_value=None))), \
            patch.object(flow_trigger, "_answer_wait", answer):
        await flow_trigger.start_flows(None, [("1", message)])
    ids = [c.kwargs["id"].removeprefix("flow-").removesuffix(f"-{message['id']}") for c in client.start_workflow.await_args_list]
    return ids, waiting and answer.await_count == 1


async def main() -> int:
    both = ("keyword_trigger", "order_trigger")
    check("an order reads as its items and total", _text_and_source(ORDER) == ("3 items, 1500.00 INR", "order"))
    check("an order without items still reads", _text_and_source({"type": "order", "order": {}}) == ("New order", "order"))
    check("an order starts only the order flow", await started(ORDER, *both) == (["order_trigger"], False))
    check("a text starts only the keyword flow", await started(TEXT, *both) == (["keyword_trigger"], False))
    check("a voice note starts neither", await started({"id": "wamid.v", "from": "9198", "type": "audio", "audio": {}}, *both) == ([], False))
    check("an order starts its flow while another run waits", await started(ORDER, *both, waiting=True) == (["order_trigger"], False))
    check("with no order flow, the waiting run gets the order", await started(ORDER, "keyword_trigger", waiting=True) == ([], True))
    check("a text goes to the waiting run", await started(TEXT, *both, waiting=True) == ([], True))
    check("text is read as text", _text_and_source({"type": "text", "text": {"body": "hi"}}) == ("hi", "text"))
    check("a caption is read", _text_and_source({"type": "image", "image": {"caption": "look"}}) == ("look", "media_caption"))
    for kind in ("audio", "image", "sticker", "location", "contacts"):
        check(f"{kind} without text still starts flows", _text_and_source({"type": kind, kind: {}}) == ("", "other"))
    for kind in ("reaction", "system", "unsupported"):
        check(f"a {kind} starts nothing", _text_and_source({"type": kind}) is None)
    matched = await keyword_trigger(KeywordTriggerInput(message_from_potential_contact_or_contact="", source="other", keywords=["hi"]))
    check("no keyword matches a message without text", matched is None)
    print(f"\n{len(failures)} failed" if failures else "\nall checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
