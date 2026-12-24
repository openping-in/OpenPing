"""Check phone uniqueness per organization, merged duplicates, and
preservation on reimport. Requires DATABASE_URL naming openping_tests; also imported by test_uploads.py."""

import asyncio

import httpx
from sqlalchemy import text
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.security import hash_password

from app.utils.contact_parser import normalize_phone
from app.core.settings import settings
from app.models.users import User
from app.plugins import hooks
from app.repositories.contacts import ContactRepository
from app.services.contacts import ContactService
from tests import workspace
from tests.broadcasts.test_broadcasts_api import PASSWORD, USER, cleanup, seed, skip_rabbitmq

ADA = "919876543210"  # seeded by test_broadcasts_api.seed()


def check_phone_rules(check) -> None:
    def phone(code, number):
        found = normalize_phone(code, number)
        return found and found["country_code"] + found["number"]

    check("10 digits, no code: the default 91 is added", phone("", "98765 43210") == ADA)
    check("a leading 0 is dropped before adding 91", phone("", "09876543210") == ADA)
    check("+ means it has a code: kept as written", phone("", "+44 7911 123456") == "447911123456")
    check("00 means it has a code too", phone("", "0044 7911 123456") == "447911123456")
    check("+ wins over the country code column", phone("91", "+919876543210") == ADA)
    check("already 12 digits: 91 is not added again", phone("", "919876543210") == ADA)
    check("a country code column is used as given", phone("+1", "415 555 2671") == "14155552671")
    check("too short is refused", phone("", "12345") is None)
    check("more than 15 digits is refused", phone("", "+1234567890123456") is None)
    check("empty is refused", phone("", "") is None)
    original = settings.default_country_code
    settings.default_country_code = "1"
    try:
        check("the default code is a setting", phone("", "4155552671") == "14155552671")
    finally:
        settings.default_country_code = original


async def run() -> int:
    if not settings.database_url.rsplit("/", 1)[-1].startswith("openping_tests"):
        raise RuntimeError("Set DATABASE_URL to the isolated openping_tests database")
    from app import main
    skip_rabbitmq()
    from app.core.db import engine, init_db

    failures = []

    def check(label, condition, detail=None):
        failures.extend([] if condition else [label])
        print(("ok   " if condition else "FAIL ") + label + ("" if condition or detail is None else f": {detail}"))

    async def sql(statement: str, **params):
        async with engine.begin() as conn:
            return await conn.execute(text(statement), params)

    check_phone_rules(check)
    await init_db()
    owner_id, _, (ada_id, _) = await seed()
    other_email = f"other-{USER['email']}"
    try:
        # 1. Another organization keeps its own contact for the number, and starting again merges neither:
        # the clean-up that once ran on every start would have deleted one.
        waba_a = f"waba-a-{USER['email']}"
        elsewhere = str((await sql(
            "INSERT INTO contacts (name, phone, created_by, org_id) VALUES "
            "('Ada Elsewhere', '{\"country_code\": \"91\", \"number\": \"9876543210\"}', :o, gen_random_uuid()) RETURNING id",
            o=owner_id,
        )).scalar_one())
        await init_db()
        rows = set((await sql("SELECT id::text FROM contacts WHERE phone_digits = :p", p=ADA)).scalars().all())
        check("the same number in another organization is its own contact, kept on restart", rows == {ada_id, elsewhere}, rows)

        # 2. A duplicate merged into another contact is out of the lists but still there by its ID.
        org_id = (await sql("SELECT org_id FROM contacts WHERE id = :i", i=ada_id)).scalar_one()
        twin = str((await sql(
            "INSERT INTO contacts (name, phone, created_by, org_id, merged_into) VALUES "
            "('Ada Twin', '{\"country_code\": \"91\", \"number\": \"9876543210\"}', :o, :org, :i) RETURNING id",
            o=owner_id, org=org_id, i=ada_id)).scalar_one())
        async with AsyncSession(engine) as session:
            contacts = ContactService(ContactRepository(session))
            check("a merged contact is still found by its ID", [c.name for c in await contacts.get_many([twin])] == ["Ada Twin"])
            found = await contacts.find_by_phone(str(org_id), ADA)
            check("its number belongs to the one it was merged into", found.id == ada_id, found)
            check("older records under the merged ID are found", await contacts.merged_ids(ada_id) == [ada_id, twin])

        settings.meta_waba_id = waba_a
        await workspace.own(engine, owner_id, waba_a)
        org_id = (await sql("SELECT org_id FROM contacts WHERE id = :i", i=ada_id)).scalar_one()

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://tests") as client:
            assert (await client.post("/auth/login", json={"email": USER["email"], "password": PASSWORD})).status_code == 200

            # 4. Adding a number that exists returns the stored contact as is.
            response = await client.post("/contacts", json={
                "name": "Someone Else", "phone": {"country_code": "", "number": "098765 43210"},
            })
            body = response.json()
            check("adding an existing number: 200, 'already exists'",
                  response.status_code == 200 and body["message"] == "Contact already exists", body)
            check("the stored contact is unchanged",
                  body["contact"]["id"] == ada_id and body["contact"]["name"] == "Ada Lovelace", body)
            response = await client.post("/contacts", json={"name": "Bad", "phone": {"country_code": "", "number": "123"}})
            check("an unusable number is refused with 400", response.status_code == 400, response.text)

            check("the database refuses a number twice in an organization", await _refused(sql, owner_id, org_id))

        # 5. Another user sees the same contacts.
        async with AsyncSession(engine) as session:
            other = User(**{**USER, "email": other_email}, password=hash_password(PASSWORD))
            session.add(other)
            await session.flush()
            other_id = other.id
            await session.commit()
        await workspace.join(engine, other_id, owner_id)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://tests") as other:
            response = await other.post("/auth/login", json={"email": other_email, "password": PASSWORD})
            assert response.status_code == 200, response.text
            found = (await other.get("/contacts", params={"q": ADA[2:]})).json()["contacts"]
            check("another user finds the same contact", [c["id"] for c in found] == [ada_id], found)
    finally:
        await sql("DELETE FROM users WHERE email = :e", e=other_email)
        await cleanup(owner_id)

    print(f"shared contacts: {len(failures)} failure(s)")
    return len(failures)


async def _refused(sql, owner_id: str, org_id: str) -> bool:
    try:
        await sql("INSERT INTO contacts (name, phone, created_by, org_id) VALUES "
                  "('Dup', '{\"country_code\": \"91\", \"number\": \"9876543210\"}', :o, :w)", o=owner_id, w=org_id)
    except Exception:
        return True
    return False


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
