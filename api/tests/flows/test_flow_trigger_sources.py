"""Which inbound messages may start flows: anything the contact sends, text or not, for triggers that
take any message; but no keyword matches a message without text, and reactions and system notices
start nothing. Offline."""

import asyncio
import sys

from app.services.flow_trigger import _text_and_source
from app.temporal.activities.trigger_nodes.keyword_trigger import KeywordTriggerInput, keyword_trigger

failures: list[str] = []


def check(label: str, ok: bool) -> None:
    print(("PASS " if ok else "FAIL ") + label)
    if not ok:
        failures.append(label)


async def main() -> int:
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
