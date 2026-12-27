"""Revision 0002 and the copy of chat content: a database filled as the last release left it moves to the
new tables with nothing lost. Recreates the database it is given and its own ClickHouse database.

DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_channels_migration \\
  uv run python -m tests.migrations.test_channels_migration
"""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import text

from app.core import clickhouse
from app.core.db import engine, init_db
from app.core.settings import settings
from app.migrations import chat_content
from app.models.ids import new_id
from app.plugins import DEFAULT_ORG
from app.services.inbox import stable

OLD_SCHEMA = (Path(__file__).parent / "schema_before_channels.sql").read_text()
OLD_CLICKHOUSE = (
    """CREATE TABLE inbox_content (waba_id String, phone_number_id String, conversation_id String, message_id String,
       created_at DateTime64(3, 'UTC'), payload String) ENGINE = ReplacingMergeTree
       ORDER BY (waba_id, phone_number_id, conversation_id, message_id)""",
    """CREATE TABLE inbox_events (waba_id String, phone_number_id String, conversation_id String, message_id String,
       attempt_id String, event_id String, created_at DateTime64(3, 'UTC'), payload String) ENGINE = ReplacingMergeTree
       ORDER BY (waba_id, phone_number_id, conversation_id, message_id, attempt_id, event_id)""",
)
NOW = datetime.now(timezone.utc).replace(microsecond=0)
CH_DB = "openping_tests_channels_migration"
failures = []


def check(label, condition, detail=""):
    failures.extend([] if condition else [label])
    print(("ok   " if condition else "FAIL ") + label + ("" if condition else f": {detail}"), flush=True)


async def sql(statement, **params):
    async with engine.begin() as conn:
        result = await conn.execute(text(statement), params)
        return result.all() if result.returns_rows else None


class Old:
    """Writes rows as the last release did."""

    def __init__(self, user):
        self.user, self.content, self.events = user, [], []

    async def contact(self, waba, digits, name):
        contact_id = new_id()
        await sql("INSERT INTO contacts (id, name, phone, waba_id, created_by) VALUES (:id, :name, CAST(:phone AS jsonb), :waba, :user)",
                  id=contact_id, name=name, phone=json.dumps({"country_code": "", "number": digits}), waba=waba, user=self.user)
        return contact_id

    async def chat(self, waba, number, phone, contact=None, *, hidden=None, unread=0, days_ago=0):
        cid = stable("conversation", waba, number, "phone" if phone else "opaque", phone or hidden)
        await sql("INSERT INTO inbox_conversations (id, waba_id, phone_number_id, contact_id, phone, profile_name, last_activity_at, "
                  "next_seq, read_seq, unread_count, revision) VALUES (:id, :w, :n, :c, :p, 'Profile', :at, 0, 0, :u, 5)",
                  id=cid, w=waba, n=number, c=contact, p=phone, at=NOW - timedelta(days=days_ago), u=unread)
        return waba, number, cid

    async def message(self, chat, direction, payload, *, wamid=None, events=(), expired=False, days_ago=0, projected=True):
        waba, number, cid = chat
        mid, at = new_id(), NOW - timedelta(days=days_ago)
        seq = (await sql("UPDATE inbox_conversations SET next_seq = next_seq + 1, last_message_id = :m WHERE id = :c RETURNING next_seq",
                         c=cid, m=mid))[0][0] if projected else None
        await sql("INSERT INTO inbox_message_keys (id, conversation_id, waba_id, phone_number_id, wamid, direction, seq, projected, expired, created_at) "
                  "VALUES (:id, :c, :w, :n, :wamid, :d, :seq, :projected, :expired, :at)", id=mid, c=cid, w=waba, n=number, wamid=wamid, d=direction,
                  seq=seq, projected=projected, expired=expired, at=at)
        where = {"waba_id": waba, "phone_number_id": number, "conversation_id": cid, "message_id": mid}
        if payload is not None:
            self.content.append({**where, "created_at": at, "payload": json.dumps(payload)})
        for i, event in enumerate(events):
            self.events.append({**where, "attempt_id": "", "event_id": f"{mid}{i}", "created_at": at + timedelta(seconds=i), "payload": json.dumps(event)})
        return mid

    async def store(self):
        await clickhouse.insert("inbox_content", self.content)
        await clickhouse.insert("inbox_events", self.events)


def received(body, **raw):
    return {"type": "text", "text": body, "raw": {"type": "text", "text": {"body": body}, **raw}}


async def run():
    if not settings.database_url.rsplit("/", 1)[-1].startswith("openping_tests"):
        raise RuntimeError("Use an isolated openping_tests database: this one is recreated")
    clickhouse.DATABASE = "default"
    await clickhouse.execute(f"DROP DATABASE IF EXISTS {CH_DB}")
    await clickhouse.execute(f"CREATE DATABASE {CH_DB}")
    clickhouse.DATABASE = CH_DB
    for statement in OLD_CLICKHOUSE:
        await clickhouse.execute(statement)
    async with engine.begin() as conn:
        await conn.exec_driver_sql("DROP SCHEMA public CASCADE")
        await conn.exec_driver_sql("CREATE SCHEMA public")
        raw = (await conn.get_raw_connection()).driver_connection
        await raw.execute(OLD_SCHEMA)
    try:
        await moved()
        await interrupted_copy()
    finally:
        await clickhouse.execute(f"DROP DATABASE IF EXISTS {CH_DB}")
        await engine.dispose()
    print(f"channels migration: {len(failures)} failure(s)")
    return len(failures)


async def moved():
    user = new_id()
    await sql("INSERT INTO users (id, first_name, last_name, phone, org_name, address, email, password, created_at) "
              "VALUES (:id, 'A', 'B', '{}', 'Org', '{}', 'm@example.test', 'x', now())", id=user)
    await sql("INSERT INTO whatsapp_connections (id, waba_id, phone_number_id, access_token, app_secret, webhook_verify_token, "
              "display_phone_number, connected_by, created_at, updated_at) VALUES (:id, 'W1', 'N1', 't', 's', 'v', '+91 1', :u, now(), now())", id=new_id(), u=user)
    old = Old(user)
    ada = await old.contact("W1", "919876543210", "Ada")
    twin = await old.contact("W2", "919876543210", "Ada again")
    bob = await old.contact("W1", "919000000001", "Bob")

    chat = await old.chat("W1", "N1", "919876543210", ada, unread=1)
    first = await old.message(chat, "IN", received("Hello"), wamid="in.1",
                              events=[{"kind": "reaction", "emoji": "👍"}, {"kind": "reaction", "emoji": "❤️"}])
    # Late "sent" after "read": the thread showed READ.
    sent = await old.message(chat, "OUT", {"type": "text", "text": "Hi", "request": {"type": "text", "text": "Hi"}, "dispatch": {"to": "x"}}, wamid="out.1",
                             events=[{"status": "QUEUED"}, {"status": "read", "id": "out.1"}, {"status": "sent", "id": "out.1"}])
    failed = await old.message(chat, "OUT", {"type": "text", "text": "No", "request": {"type": "text"}}, events=[{"status": "FAILED", "error": "Refused"}])
    again = await old.message(chat, "OUT", {"type": "text", "text": "No", "request": {"type": "text", "resend_of": failed}}, events=[{"status": "QUEUED"}])
    nul = await old.message(chat, "IN", received("bad\x00 \ud800text"), wamid="in.nul")
    gone = await old.message(chat, "IN", None, wamid="in.gone", expired=True, days_ago=500)
    lost = await old.message(chat, "IN", None, wamid="in.lost")
    never = await old.message(chat, "IN", None, wamid="in.never", expired=True, projected=False)
    # The same person on a number since disconnected, in another WABA, under their duplicate contact.
    other = await old.chat("W2", "N2", "919876543210", twin)
    await old.message(other, "IN", received("From W2"), wamid="in.1")  # the same Meta ID in another account
    # Someone who hides their number, on both numbers.
    hidden = [await old.chat("W1", "N1", None, hidden="IN.abc"), await old.chat("W2", "N2", None, hidden="IN.abc")]
    for i, c in enumerate(hidden):
        await old.message(c, "IN", received("secret", **{"from": "IN.abc"}), wamid=f"in.hidden{i}")
    # N1 was under W0 before W1: two chats with Bob on one number.
    before = await old.chat("W0", "N1", "919000000001", bob, unread=2, days_ago=30)
    old_ids = [await old.message(before, "IN", received(f"old {i}"), wamid=f"in.old{i}", days_ago=30) for i in range(2)]
    after = await old.chat("W1", "N1", "919000000001", bob, unread=1)
    new_ids = [await old.message(after, "IN", received(f"new {i}"), wamid=f"in.new{i}") for i in range(2)]
    await sql("UPDATE inbox_conversations SET read_seq = 1 WHERE id = :c", c=after[2])
    asset = new_id()
    await sql("INSERT INTO inbox_media_assets (id, waba_id, phone_number_id, object_key, mime, kind, filename, state, created_at, due_at, attempts) "
              "VALUES (:id, 'W2', 'N2', :id, 'image/png', 'image', 'x', 'READY', now(), now(), 0)".replace(":id, 'W2'", "CAST(:id AS uuid), 'W2'").replace("'N2', :id", "'N2', CAST(:id AS text)"), id=asset)
    await old.store()

    async def counts():
        return [(await sql(f"SELECT count(*) FROM {t}"))[0][0] for t in ("inbox_conversations", "inbox_message_keys", "contacts")]
    kept = await counts()

    await init_db()
    check("nothing serves until the content is copied", await chat_content.pending() and not await chat_content.ready())
    real = clickhouse.execute

    async def down(*args, **kwargs):
        raise RuntimeError("ClickHouse down")
    with patch.object(clickhouse, "execute", down):
        try:
            await chat_content.copy()
            check("an unreachable ClickHouse stops the copy", False)
        except RuntimeError:
            check("an unreachable ClickHouse stops the copy, to be tried again", await chat_content.pending())
    with patch.object(chat_content, "BATCH", 3):
        state = await chat_content.copy()
    check("the copy finishes and says what it did", state["done"] and state["copied"] == state["messages"] and state["missing"] == 1
          and state["contacts_merged"] == 1 and state["chats_joined"] == 1 and await chat_content.ready(), state)
    check("the old tables and every contact are still there", await counts() == kept, await counts())

    rows = {r.id: r for r in await sql("SELECT m.id::text, m.conversation_id::text AS cid, m.provider_message_id AS wamid, m.seq, m.type, m.text, m.payload, "
                                       "m.status, m.status_event, m.reaction, m.resend_of::text, m.expired FROM messages m")}
    check("a message keeps its ID, chat, place and content", (rows[first].cid, rows[first].seq, rows[first].type, rows[first].text) == (chat[2], 1, "text", "Hello")
          and rows[first].payload["raw"]["text"]["body"] == "Hello", rows[first])
    check("the latest reaction is kept", rows[first].reaction["emoji"] == "❤️", rows[first].reaction)
    check("the strongest status wins, with Meta's event", rows[sent].status == "READ" and rows[sent].status_event["id"] == "out.1", rows[sent])
    check("a failure keeps its reason", rows[failed].status == "FAILED" and rows[failed].status_event["error"] == "Refused")
    check("a resent reply points at the original", rows[again].resend_of == failed)
    check("characters PostgreSQL refuses are dropped, the message kept", rows[nul].text == "bad ?text", repr(rows[nul].text))
    check("expired and unstored messages keep their place, empty", rows[gone].expired and rows[gone].seq == 6 and rows[lost].payload is None and rows[lost].seq == 7)
    check("a message never shown stays unshown", rows[never].seq is None)
    check("one Meta ID may be in two accounts", len([r for r in rows.values() if r.wamid == "in.1"]) == 2)

    accounts = {r.external_id: r for r in await sql("SELECT a.*, w.waba_id FROM channel_accounts a JOIN whatsapp_accounts w ON w.account_id = a.id")}
    check("connected and old numbers have accounts", (accounts["N1"].status, accounts["N1"].waba_id, accounts["N2"].status, accounts["N2"].waba_id)
          == ("active", "W1", "disconnected", "W2") and str(accounts["N1"].org_id) == DEFAULT_ORG, accounts)
    check("a file follows its number", (await sql("SELECT account_id FROM inbox_media_assets"))[0][0] == accounts["N2"].id)

    merged = (await sql("SELECT merged_into::text, phone_digits FROM contacts WHERE id = :id", id=twin))[0]
    check("the later duplicate is merged, not deleted", merged == (ada, "919876543210"), merged)
    linked = await sql("SELECT c.id::text, t.contact_id::text, t.address FROM conversations c JOIN contact_channels t ON t.id = c.contact_channel_id")
    by = {r.id: r for r in linked}
    check("one person's chats on two numbers share a contact and address", by[chat[2]][1:] == by[other[2]][1:] == (ada, "919876543210"), linked)
    check("a hidden sender's address comes from their messages, once", [by[c[2]].address for c in hidden] == ["IN.abc", "IN.abc"]
          and (await sql("SELECT count(*) FROM contact_channels WHERE address = 'IN.abc' OR address LIKE 'unknown:%'"))[0][0] == 1, linked)

    joined = (await sql("SELECT next_seq, read_seq, unread_count FROM conversations WHERE id = :c", c=after[2]))[0]
    order = [r.id for r in sorted((r for r in rows.values() if r.cid == after[2]), key=lambda r: r.seq)]
    check("chats of a number that moved WABA are one, in order, with the same unread", before[2] not in by and order == old_ids + new_ids
          and joined == (4, 3, 1), (order, joined))

    check("starting again changes nothing", await _snapshot() == await _after_restart())
    clickhouse.execute = real


async def _snapshot():
    return [tuple(map(str, r)) for t in ("contacts", "channel_accounts", "contact_channels", "conversations", "messages")
            for r in await sql(f"SELECT * FROM {t} ORDER BY id")]


async def _after_restart():
    await init_db()
    assert await chat_content.copy() is None
    return await _snapshot()


async def interrupted_copy():
    """A copy stopped part way carries on from its last batch."""
    before = await sql("SELECT id, type, text, payload, status, reaction FROM messages ORDER BY id")
    await sql("UPDATE messages SET type = 'unknown', text = '', payload = NULL, status = NULL, status_event = NULL, reaction = NULL")
    await sql("UPDATE chat_content_copy SET done = FALSE, last_conversation = NULL, last_message = NULL, copied = 0, missing = 0")
    copy_batch, calls = chat_content._copy, 0

    async def dies(conn, batch):
        nonlocal calls
        calls += 1
        if calls == 3:
            raise RuntimeError("killed")
        return await copy_batch(conn, batch)
    with patch.object(chat_content, "BATCH", 4):
        with patch.object(chat_content, "_copy", dies):
            try:
                await chat_content.copy()
            except RuntimeError:
                pass
        part = (await sql("SELECT copied, done FROM chat_content_copy"))[0]
        await chat_content.copy()
    check("a stopped copy resumes and ends the same", part == (8, False)
          and await sql("SELECT id, type, text, payload, status, reaction FROM messages ORDER BY id") == before, part)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
