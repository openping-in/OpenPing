import re

from sqlalchemy import and_, func, or_, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.channels import WHATSAPP, ContactChannel
from app.models.contacts import Contact, OptOut, blocks, phone_digits
from app.core.db import lock
from app.models.inbox import Conversation
from app.models.templates import utcnow
from app.core.whatsapp_connection import active_waba_id
from app.plugins import hooks
from app.repositories.channels import ChannelRepository

_SORTABLE = {"id": Contact.id, "name": Contact.name}

# Contacts opted out of this WABA's broadcasts. ponytail: all of them, then
# checked against the upload; fine while opt-outs number in the thousands.
_OPTED_OUT_IDS = text("""
    SELECT c.id::text FROM opt_outs o JOIN contacts c ON c.phone_digits = o.phone
    WHERE o.waba_id = :waba AND (o.suppressed OR (:marketing AND o.marketing_stopped))
""")


def in_org(org_id: str):
    return and_(Contact.org_id == org_id, Contact.merged_into.is_(None))


class ContactRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def commit(self) -> None:
        await self.session.commit()

    async def get(self, contact_id: str) -> Contact | None:
        return await self.session.get(Contact, contact_id)

    async def get_by_phone_digits(self, org_id: str, digits: str) -> Contact:
        return (await self.session.exec(select(Contact).where(in_org(org_id), Contact.phone_digits == digits))).one()

    async def find_by_phone_digits(self, org_id: str, digits: str) -> Contact | None:
        return (await self.session.exec(select(Contact).where(in_org(org_id), Contact.phone_digits == digits))).first()

    async def insert_phone_if_absent(self, org_id: str, name: str, phone: dict, created_by: str) -> None:
        await self.session.execute(
            insert(Contact).values(org_id=org_id, name=name, phone=phone, created_by=created_by)
            .on_conflict_do_nothing()
        )

    async def merged_ids(self, contact_id: str) -> list[str]:
        """The contact's ID and those of the duplicates merged into it, which older records name."""
        return [contact_id, *(await self.session.exec(select(Contact.id).where(Contact.merged_into == contact_id))).all()]

    async def link_conversations(self, contact: Contact) -> None:
        """Give this number's inbox threads that have no contact yet (a template test sent to an
        unsaved number) this one, and its name if they show none."""
        linked = (await self.session.execute(
            update(ContactChannel)
            .where(ContactChannel.org_id == contact.org_id, ContactChannel.channel == WHATSAPP,
                   ContactChannel.address == contact.phone_digits, ContactChannel.contact_id.is_(None))
            .values(contact_id=contact.id).returning(ContactChannel.id)
        )).scalars().all()
        if linked and contact.name:
            await self.session.execute(
                update(Conversation).where(Conversation.contact_channel_id.in_(linked), Conversation.profile_name == "")
                .values(profile_name=contact.name[:256]))

    async def has_opt_out(self, waba_id: str | None, phone: str, *, marketing: bool = False) -> bool:
        """A suppression (blocks every send), or with marketing=True Meta's marketing stop."""
        flag = OptOut.marketing_stopped if marketing else OptOut.suppressed
        return (
            await self.session.exec(
                select(OptOut.id).where(OptOut.waba_id == waba_id, OptOut.phone == phone, flag)
            )
        ).first() is not None

    async def get_opt_out(self, waba_id: str, phone: str) -> OptOut | None:
        return (await self.session.exec(select(OptOut).where(OptOut.waba_id == waba_id, OptOut.phone == phone))).first()

    def add_opt_out(self, row: OptOut) -> None:
        self.session.add(row)

    async def get_many(self, ids: list[str]) -> list[Contact]:
        return list((await self.session.exec(select(Contact).where(Contact.id.in_(ids)).order_by(Contact.id))).all())

    async def opted_out(self, waba_id: str | None, phones: list[str], *, marketing: bool) -> dict[str, bool]:
        """phone -> suppressed, for phones a send must skip (see model.blocks)."""
        return dict((await self.session.exec(
            select(OptOut.phone, OptOut.suppressed).where(
                OptOut.waba_id == waba_id, OptOut.phone.in_(phones), blocks(marketing))
        )).all())

    async def opted_out_contact_ids(self, waba_id: str | None, *, marketing: bool) -> list[str]:
        return list((await self.session.execute(_OPTED_OUT_IDS, {"waba": waba_id, "marketing": marketing})).scalars().all())

    async def ids_by_phone_digits(self, org_id: str, digits: set[str]) -> dict[str, str]:
        return dict(
            (await self.session.execute(
                select(Contact.phone_digits, Contact.id).where(in_org(org_id), Contact.phone_digits.in_(digits))
            )).all()
        )

    async def ids_matching(self, q: str, *, limit: int) -> list[str]:
        """Ids of contacts whose name or phone contains `q`, in id order."""
        conditions = [Contact.name.icontains(q, autoescape=True)]
        if digits := re.sub(r"\D", "", q):  # "+91 98765" must find 9198765...
            conditions.append(Contact.phone_digits.contains(digits))
        return list((await self.session.exec(
            select(Contact.id).where(in_org(hooks.current_org()), or_(*conditions)).order_by(Contact.id).limit(limit))).all())

    async def search(
        self, q: str | None, sort: str, order: str, offset: int, limit: int, params=()
    ) -> tuple[list[Contact], int]:
        query = select(Contact).where(in_org(hooks.current_org()))
        if q:
            like = f"%{q}%"
            query = query.where(
                or_(
                    Contact.name.ilike(like),
                    Contact.phone_digits.ilike(like),
                    Contact.instagram_username.ilike(like),
                    Contact.facebook_user_id.ilike(like),
                )
            )
        first = None
        if hooks.refine_contacts is not None:
            query, first = await hooks.refine_contacts(self.session, query, params, sort, order)
        total = (
            await self.session.exec(select(func.count()).select_from(query.subquery()))
        ).one()
        sort_column = _SORTABLE.get(sort, Contact.id)
        sort_column = sort_column.asc() if order == "asc" else sort_column.desc()
        # Ties broken by ID, so pages don't overlap.
        ordering = (first, Contact.id.desc()) if first is not None else (sort_column,)
        rows = (
            await self.session.exec(query.order_by(*ordering).offset(offset).limit(limit))
        ).all()
        return list(rows), total

    async def active_waba_id(self) -> str | None:
        return await active_waba_id(self.session)

    async def merged_into(self, contact_ids: list[str]) -> dict[str, str]:
        """merged contact -> the one it was joined to, for those of these that were."""
        found: dict[str, str] = {}
        for i in range(0, len(contact_ids), 10_000):
            found.update((await self.session.exec(select(Contact.id, Contact.merged_into).where(
                Contact.id.in_(contact_ids[i:i + 10_000]), Contact.merged_into.is_not(None)))).all())
        return found

    async def consent_flags(self, waba_ids: list[str], phones: list[str]) -> dict[str, tuple[bool, bool]]:
        """phone -> (suppressed, marketing_stopped) on any of these WABAs, only for phones with either set."""
        rows = await self.session.exec(
            select(OptOut.phone, func.bool_or(OptOut.suppressed), func.bool_or(OptOut.marketing_stopped)).where(
                OptOut.waba_id.in_(waba_ids),
                OptOut.phone.in_(phones),
                or_(OptOut.suppressed, OptOut.marketing_stopped),
            ).group_by(OptOut.phone)
        )
        return {phone: (suppressed, stopped) for phone, suppressed, stopped in rows.all()}

    async def org_wabas(self) -> list[str]:
        """Every WABA of the caller's organization; the active one too, as an environment's has no account yet."""
        return sorted({*await ChannelRepository(self.session).wabas(hooks.current_org()), await self.active_waba_id()} - {None})

    async def lock_consent(self, waba_id: str | None, phone: str) -> None:
        # Same lock as a STOP/START webhook, which reads then writes this row.
        await lock(self.session, "consent", waba_id, phone)

    async def suppress(self, waba_id: str | None, phone: str) -> None:
        await self.session.execute(
            insert(OptOut)
            .values(waba_id=waba_id, phone=phone, source="manual", created_at=utcnow())
            .on_conflict_do_update(
                index_elements=["waba_id", "phone"], set_={"source": "manual", "suppressed": True}
            )
        )

    async def unsuppress(self, waba_id: str | None, phone: str) -> None:
        # Keep the row: its keyword time still outranks a delayed older STOP.
        await self.session.execute(
            update(OptOut)
            .where(OptOut.waba_id == waba_id, OptOut.phone == phone)
            .values(suppressed=False)
        )

    async def insert_new(self, rows: list[dict], created_by: str, org_id: str) -> list[str]:
        """Return IDs of newly inserted numbers; preserve existing contacts and sort inserts to
        prevent concurrent deadlocks."""
        rows = sorted(rows, key=lambda row: phone_digits(row["phone"]))
        result = await self.session.execute(
            insert(Contact)
            .values([{**row, "created_by": created_by, "org_id": org_id} for row in rows])
            .on_conflict_do_nothing(
                # A literal, not a bound parameter: PostgreSQL's generic plan
                # (from the 6th run on) can't match a parameter to the index.
                index_elements=["org_id", "phone_digits"], index_where=text("phone_digits <> '' AND merged_into IS NULL")
            )
            .returning(Contact.id)
        )
        return list(result.scalars())
