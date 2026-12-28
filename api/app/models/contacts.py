import re
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, Computed, DateTime, Index, String, UniqueConstraint, or_, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from app.models.ids import UUID_TYPE, id_field, ref
from app.models.templates import utcnow
from app.plugins import DEFAULT_ORG

# Generated digits match phone_digits(); uq_contacts_org_phone_digits enforces one contact per
# number in each organization.
PHONE_DIGITS_SQL = (
    "regexp_replace(coalesce(phone->>'country_code', ''), '\\D', '', 'g')"
    " || regexp_replace(coalesce(phone->>'number', ''), '\\D', '', 'g')"
)


class Contact(SQLModel, table=True):
    __tablename__ = "contacts"
    # A contact with no digits isn't a number to dedupe, and a merged one gave its number up.
    __table_args__ = (Index("uq_contacts_org_phone_digits", "org_id", "phone_digits", unique=True,
                            postgresql_where=text("phone_digits <> '' AND merged_into IS NULL")),)

    id: str = id_field()
    name: str = Field(index=True)
    # {country_code, number} as stored: rows load it as a dict; contacts/schemas.py validates input.
    # None for someone only known from a channel without phone numbers, like Instagram.
    phone: Optional[dict] = Field(default=None, sa_column=Column(JSONB(none_as_null=True)))
    phone_digits: Optional[str] = Field(
        default=None, sa_column=Column(String, Computed(PHONE_DIGITS_SQL, persisted=True))
    )
    org_id: str = Field(default=DEFAULT_ORG, sa_type=UUID_TYPE, sa_column_kwargs={"server_default": DEFAULT_ORG})
    # The contact this duplicate became part of. Kept, not deleted: reports, audiences and delivery
    # updates still name it. Lists leave it out.
    merged_into: Optional[str] = ref("contacts", default=None, index=True, ondelete="CASCADE")
    instagram_username: Optional[str] = None
    facebook_user_id: Optional[str] = None
    created_by: str = ref("users", description="The user who added this number first. Contacts are shared within the organization.")


def phone_digits(phone: dict | None) -> str:
    """Join country code and national digits without stripping overlapping prefixes. Italian 39x
    and Kazakh 7xx numbers would otherwise be rewritten to other recipients."""
    if not isinstance(phone, dict):
        return ""
    country = re.sub(r"\D", "", str(phone.get("country_code") or ""))
    number = re.sub(r"\D", "", str(phone.get("number") or ""))
    return f"{country}{number}"


class OptOut(SQLModel, table=True):
    """A phone's consent per WABA, so a STOP applies across contact lists. Only suppressed rows block."""

    __tablename__ = "opt_outs"
    __table_args__ = (UniqueConstraint("waba_id", "phone"),)

    id: str = id_field()
    waba_id: Optional[str] = Field(default=None, index=True)
    # Digits only, country code first, as contacts.phone_digits.
    phone: str = Field(index=True)
    # "keyword" (a STOP reply), "manual" (toggled in the contacts list), or "meta" (a row that
    # only holds Meta's marketing preference).
    source: str = "keyword"
    suppressed: bool = True
    # Provider time of the latest STOP/START; a delayed older keyword can't override it.
    keyword_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    # Meta's marketing preference (user_preferences webhook, or a 131050 failure): blocks
    # marketing sends only. Separate from `suppressed`, which blocks every send.
    marketing_stopped: bool = False
    # Meta's time for that preference; a delayed older one can't override it.
    marketing_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


def blocks(marketing: bool):
    """Opt-out rows that stop a send: any suppression, plus Meta's marketing stop for marketing."""
    return or_(OptOut.suppressed, OptOut.marketing_stopped) if marketing else OptOut.suppressed


class ContactLink(SQLModel, table=True):
    """A code in the WhatsApp message a flow's button writes for someone on Instagram. Whoever sends it to
    us on WhatsApp is that person, so their two contacts become one (services.contact_links)."""

    __tablename__ = "contact_links"

    code: str = Field(primary_key=True)
    org_id: str = Field(sa_type=UUID_TYPE)
    contact_channel_id: str = ref("contact_channels", ondelete="CASCADE", index=True)
    expires_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    used_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True))
