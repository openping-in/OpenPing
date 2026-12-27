from fastapi import Depends
from sqlmodel.ext.asyncio.session import AsyncSession

from datetime import datetime

from app.models.contacts import Contact, OptOut, phone_digits
from app.repositories.contacts import ContactRepository
from app.core.db import get_session
from app.plugins import hooks


class ContactService:
    """No HTTP here, so workers (the upload importer) can use it too."""

    def __init__(self, repo: ContactRepository):
        self.repo = repo

    async def get(self, contact_id: str) -> Contact | None:
        return await self.repo.get(contact_id)

    async def list_contacts(
        self, q: str | None, sort: str, order: str, offset: int, limit: int, params=()
    ) -> tuple[list[dict], int]:
        rows, total = await self.repo.search(q, sort, order, offset, limit, params)
        phones = {contact.id: phone_digits(contact.phone) for contact in rows}
        # Consent is per WABA and contacts aren't: opted out on any of the organization's shows here.
        consent = await self.repo.consent_flags(await self.repo.org_wabas(), list(phones.values())) if any(phones.values()) else {}
        contacts = []
        for contact in rows:
            opted_out, marketing_stopped = consent.get(phones[contact.id], (False, False))
            # opted_out: STOP or manual, blocks every send. marketing_stopped: the person
            # stopped marketing in WhatsApp; only they can resume it.
            contacts.append(
                {**contact.model_dump(), "opted_out": opted_out, "marketing_stopped": marketing_stopped}
            )
        return contacts, total

    async def set_opt_out(self, contact: Contact, opted_out: bool) -> bool:
        """Suppress the phone (or lift it) on every WABA of the organization, applying to every list like
        a STOP reply. False when there's no phone, or no WABA to opt out of."""
        phone = phone_digits(contact.phone)
        wabas = await self.repo.org_wabas() if phone else []
        for waba_id in wabas:  # sorted, so two of these can't deadlock
            await self.repo.lock_consent(waba_id, phone)
            await (self.repo.suppress if opted_out else self.repo.unsuppress)(waba_id, phone)
        await self.repo.commit()
        return bool(wabas)

    async def insert_new(self, rows: list[dict], created_by: str, org_id: str) -> list[str]:
        ids = await self.repo.insert_new(rows, created_by, org_id)
        await self.repo.commit()
        return ids

    async def ids_matching(self, q: str, *, limit: int) -> list[str]:
        return await self.repo.ids_matching(q, limit=limit)

    async def get_many(self, ids: list[str]) -> list[Contact]:
        """Ordered by id."""
        return await self.repo.get_many(ids)

    async def opted_out(self, waba_id: str | None, phones: list[str], *, marketing: bool) -> dict[str, bool]:
        """phone -> True if suppressed, False if only marketing-stopped; phones free to send are absent."""
        return await self.repo.opted_out(waba_id, phones, marketing=marketing)

    async def opted_out_contact_ids(self, waba_id: str | None, *, marketing: bool) -> list[str]:
        return await self.repo.opted_out_contact_ids(waba_id, marketing=marketing)

    async def ids_by_phone_digits(self, org_id: str, digits: set[str]) -> dict[str, str]:
        return await self.repo.ids_by_phone_digits(org_id, digits)

    async def find_by_phone(self, org_id: str, digits: str) -> Contact | None:
        return await self.repo.find_by_phone_digits(org_id, digits)

    async def get_or_create_by_phone(self, org_id: str, phone: str, name: str, actor: str | None) -> Contact | None:
        """The organization's contact for these digits, created under actor if missing (None without one)."""
        contact = await self.repo.find_by_phone_digits(org_id, phone)
        if contact is None and actor:
            # Generated phone_digits is the unique identity within the organization.
            await self.repo.insert_phone_if_absent(org_id, name, {"country_code": "", "number": phone}, actor)
            contact = await self.repo.find_by_phone_digits(org_id, phone)
        return contact

    async def merged_into(self, contact_ids: list[str]) -> dict[str, str]:
        return await self.repo.merged_into(contact_ids)

    async def merged_ids(self, contact_id: str) -> list[str]:
        return await self.repo.merged_ids(contact_id)

    async def is_suppressed(self, waba_id: str | None, phone: str) -> bool:
        return await self.repo.has_opt_out(waba_id, phone)

    async def marketing_stopped(self, waba_id: str | None, phone: str) -> bool:
        return await self.repo.has_opt_out(waba_id, phone, marketing=True)

    async def apply_keyword(self, waba_id: str, phone: str, suppress: bool, when: datetime | None,
                            received_at: datetime) -> None:
        """A STOP (suppress) or START keyword at provider time `when`. Uncommitted."""
        await self.repo.lock_consent(waba_id, phone)
        row = await self.repo.get_opt_out(waba_id, phone)
        # An unknown time can block but never unblock; a same-time STOP dominates START.
        if when is None:
            if not suppress:
                return
            when = received_at
        if row and row.keyword_at and (when < row.keyword_at or (when == row.keyword_at and not suppress)):
            return
        if row is None:
            row = OptOut(waba_id=waba_id, phone=phone, source="keyword", suppressed=False)
        row.keyword_at = when
        if suppress and not row.suppressed:
            row.source, row.suppressed = "keyword", True
        elif not suppress and row.source == "keyword":
            # A keyword START cannot clear a manual suppression.
            row.suppressed = False
        self.repo.add_opt_out(row)

    async def apply_marketing_preference(self, waba_id: str, phone: str, stop: bool, when: datetime | None,
                                         now: datetime) -> None:
        """Meta's word that a person stopped (or resumed) marketing messages. Uncommitted."""
        await self.repo.lock_consent(waba_id, phone)
        row = await self.repo.get_opt_out(waba_id, phone)
        # Same rule as keywords: an unknown time can stop but never resume; a same-time stop wins.
        if when is None:
            if not stop:
                return
            when = now
        if row and row.marketing_at and (when < row.marketing_at or (when == row.marketing_at and not stop)):
            return
        if row is None:
            row = OptOut(waba_id=waba_id, phone=phone, source="meta", suppressed=False)
        row.marketing_stopped, row.marketing_at = stop, when
        self.repo.add_opt_out(row)

    async def create(self, fields: dict, created_by: str) -> tuple[Contact, bool]:
        org_id = hooks.current_org()
        created = await self.repo.insert_new([fields], created_by, org_id)
        await self.repo.link_conversations(await self.repo.get_by_phone_digits(org_id, phone_digits(fields["phone"])))
        await self.repo.commit()
        contact = await self.repo.get_by_phone_digits(org_id, phone_digits(fields["phone"]))
        return contact, bool(created)


def get_contact_service(session: AsyncSession = Depends(get_session)) -> ContactService:
    return ContactService(ContactRepository(session))
