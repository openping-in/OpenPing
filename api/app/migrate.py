"""Update the databases and stop: `python -m app.migrate`. Starting the API does the same; run this
first when it should finish, and be looked at, before anything serves."""

import asyncio
import logging

from app.core import clickhouse
from app.core.db import engine, init_db
from app.migrations import chat_content


async def run() -> dict | None:
    await init_db()
    ready = await clickhouse.init_clickhouse()
    if not ready and await chat_content.pending():
        raise RuntimeError("ClickHouse is unreachable, and chats still have to be copied from it")
    return await chat_content.copy()


async def main() -> None:
    moved = await run()
    await engine.dispose()
    if moved is None:
        print("Up to date.")
    else:
        print(f"Moved {moved['messages']} messages ({moved['missing']} had no stored content any more), "
              f"merged {moved['contacts_merged']} duplicate contacts, joined {moved['chats_joined']} chats of moved numbers.")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
