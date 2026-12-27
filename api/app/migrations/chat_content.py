"""Copy what messages say, and their states, from ClickHouse to the rows revision 0002 made. In
batches that each commit, so it carries on where a stopped run left off. OpenPing doesn't serve or
send until it is done: a chat must never look empty, nor a queued reply be sent twice."""

import json
import logging
from datetime import datetime, timezone

from sqlalchemy import text

from app.core import clickhouse
from app.core.db import engine
from app.utils.inbox_status import storable

logger = logging.getLogger(__name__)
BATCH = 500

_CONTENT = """
    SELECT message_id, any(payload) AS payload FROM inbox_content
    WHERE waba_id IN {w:Array(String)} AND phone_number_id IN {p:Array(String)} AND conversation_id IN {c:Array(String)}
    AND message_id IN {ids:Array(String)} GROUP BY message_id FORMAT JSONEachRow
"""
# The strongest status, and the latest reaction, as the thread read them until now.
_EVENTS = """
    SELECT message_id, argMaxIf(payload, tuple(transform(upper(JSONExtractString(payload, 'status')),
    ['READ','DELIVERED','FAILED','SENT','ACCEPTED','UNKNOWN','IN_FLIGHT','QUEUED'], [8,7,6,5,4,3,2,1], 0), created_at),
    JSONExtractString(payload, 'kind') != 'reaction') AS event,
    argMaxIf(payload, created_at, JSONExtractString(payload, 'kind') = 'reaction') AS reaction,
    toUnixTimestamp64Milli(maxIf(created_at, JSONExtractString(payload, 'kind') = 'reaction')) AS reacted FROM inbox_events
    WHERE waba_id IN {w:Array(String)} AND phone_number_id IN {p:Array(String)} AND conversation_id IN {c:Array(String)}
    AND message_id IN {ids:Array(String)} GROUP BY message_id FORMAT JSONEachRow
"""
_NEXT = text("""
    SELECT k.id::text, k.conversation_id::text, k.waba_id, k.phone_number_id, k.direction, k.expired
    FROM inbox_message_keys k
    WHERE CAST(:c AS uuid) IS NULL OR (k.conversation_id, k.id) > (CAST(:c AS uuid), CAST(:m AS uuid))
    ORDER BY k.conversation_id, k.id LIMIT :limit
""")
_SAVE = text("""
    UPDATE messages m SET type = r.type, text = r.text, payload = r.payload, status = r.status, status_event = r.status_event,
                          reaction = r.reaction, reaction_at = r.reaction_at, resend_of = r.resend_of
    FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS r(id uuid, type text, text text, payload jsonb, status text,
        status_event jsonb, reaction jsonb, reaction_at timestamptz, resend_of uuid) WHERE m.id = r.id
""")


async def pending() -> bool:
    """Whether chats are still being moved, so nothing may serve or send yet."""
    async with engine.connect() as conn:
        if not await conn.scalar(text("SELECT to_regclass('chat_content_copy') IS NOT NULL")):
            return False
        return bool(await conn.scalar(text("SELECT EXISTS (SELECT 1 FROM chat_content_copy WHERE NOT done)")))


async def ready() -> bool:
    """Whether this version's tables are there with every chat in them: what the flow worker waits for."""
    async with engine.connect() as conn:
        made = await conn.scalar(text("SELECT to_regclass('conversations') IS NOT NULL AND to_regclass('alembic_version') IS NOT NULL"))
    return bool(made) and not await pending()


async def copy() -> dict | None:
    """Finish the move; None when there is none to finish. Raises when ClickHouse can't be read."""
    if not await pending():
        return None
    while True:
        async with engine.begin() as conn:
            # One process at a time; the others find nothing left when their turn comes.
            state = (await conn.execute(text("SELECT * FROM chat_content_copy FOR UPDATE"))).one()
            if state.done:
                return dict(state._mapping)
            batch = (await conn.execute(_NEXT, {"c": state.last_conversation, "m": state.last_message, "limit": BATCH})).all()
            if not batch:
                await _addresses(conn)
                await conn.execute(text("UPDATE chat_content_copy SET done = TRUE"))
                logger.info("Chats moved: %s", {**state._mapping, "done": True})
                continue
            missing = await _copy(conn, batch)
            await conn.execute(text("UPDATE chat_content_copy SET last_conversation = :c, last_message = :m, "
                                    "copied = copied + :n, missing = missing + :missing"),
                               {"c": batch[-1].conversation_id, "m": batch[-1].id, "n": len(batch), "missing": missing})


async def _copy(conn, batch) -> int:
    params = {"w": repr(sorted({k.waba_id for k in batch})), "p": repr(sorted({k.phone_number_id for k in batch})),
              "c": repr(sorted({k.conversation_id for k in batch})), "ids": repr([k.id for k in batch])}
    contents, events = [{r["message_id"]: r for r in map(json.loads, (await clickhouse.execute(
        query, params=params, timeout=120)).splitlines())} for query in (_CONTENT, _EVENTS)]
    rows, missing = [], 0
    for key in batch:
        if key.expired:
            continue
        found, event = contents.get(key.id), events.get(key.id) or {}
        body = storable(json.loads(found["payload"])) if found else None
        if body is None:
            missing += 1  # past ClickHouse's 13 months, or never stored: the thread already said so
        status = storable(json.loads(event["event"])) if event.get("event") else None
        reaction = storable(json.loads(event["reaction"])) if event.get("reaction") else None
        rows.append({
            "id": key.id, "type": (body or {}).get("type") or "unknown", "text": str((body or {}).get("text") or ""),
            "payload": None if body is None else {k: v for k, v in body.items() if k not in ("type", "text")},
            "status": (str(status.get("status") or "").upper() or None) if status and key.direction == "OUT" else None,
            "status_event": status, "reaction": reaction,
            "reaction_at": datetime.fromtimestamp(int(event["reacted"]) / 1000, timezone.utc).isoformat() if reaction else None,
            "resend_of": ((body or {}).get("request") or {}).get("resend_of"),
        })
    await conn.execute(_SAVE, {"rows": json.dumps(rows)})
    return missing


async def _addresses(conn) -> None:
    """Hidden senders' addresses, now their messages are here. Two chats with one person (on two of the
    organization's numbers) come to share an address."""
    await conn.execute(text("""
        CREATE TEMP TABLE hidden ON COMMIT DROP AS
        SELECT DISTINCT ON (t.id) t.id, t.org_id, m.payload->'raw'->>'from' AS address
        FROM contact_channels t JOIN conversations c ON c.contact_channel_id = t.id
        JOIN messages m ON m.conversation_id = c.id AND m.direction = 'IN'
        WHERE t.address LIKE 'unknown:%' AND m.payload->'raw'->>'from' <> '' ORDER BY t.id, m.seq"""))
    await conn.execute(text("""
        UPDATE contact_channels t SET address = h.address FROM (
            SELECT DISTINCT ON (org_id, address) id, address, org_id FROM hidden ORDER BY org_id, address, id) h
        WHERE h.id = t.id AND NOT EXISTS (SELECT 1 FROM contact_channels x WHERE x.org_id = h.org_id
            AND x.channel = 'whatsapp' AND x.address = h.address)"""))
    await conn.execute(text("""
        UPDATE conversations c SET contact_channel_id = t.id FROM hidden h
        JOIN contact_channels t ON t.org_id = h.org_id AND t.channel = 'whatsapp' AND t.address = h.address
        WHERE c.contact_channel_id = h.id AND t.id <> h.id"""))
    await conn.execute(text("""
        DELETE FROM contact_channels t USING hidden h WHERE t.id = h.id AND t.address LIKE 'unknown:%'
        AND NOT EXISTS (SELECT 1 FROM conversations c WHERE c.contact_channel_id = t.id)"""))
