"""Both ends of a conversation. `channel_accounts` is our side, whatever the channel; what only one
channel has lives in that channel's own tables. `contact_channels` is the customer's side."""

import re
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime, Index, String
from sqlmodel import Field, Relationship, SQLModel

from app.models.ids import UUID_TYPE, id_field, ref
from app.models.templates import utcnow
from app.models.whatsapp import EncryptedString

WHATSAPP, INSTAGRAM = "whatsapp", "instagram"


def moment(nullable: bool = False):
    column = Column(DateTime(timezone=True), nullable=nullable)
    return Field(default=None, sa_column=column) if nullable else Field(default_factory=utcnow, sa_column=column)


class ChannelAccount(SQLModel, table=True):
    """A number or profile we send from. Never deleted on disconnect: its chats stay readable."""

    __tablename__ = "channel_accounts"
    __table_args__ = (
        # Empty for a channel with no account IDs; NULLs don't collide.
        Index("uq_channel_accounts_external_id", "channel", "external_id", unique=True),
    )

    id: str = id_field()
    org_id: str = Field(sa_type=UUID_TYPE, index=True)
    channel: str
    # The channel's own ID: a phone number ID, an Instagram account ID.
    external_id: Optional[str] = None
    name: Optional[str] = None
    status: str = "active"  # active | reconnect | disconnected
    connected_by: Optional[str] = ref("users", default=None)
    created_at: datetime = moment()
    updated_at: datetime = moment()

    whatsapp: Optional["WhatsAppAccount"] = Relationship(sa_relationship_kwargs={"lazy": "joined", "uselist": False})


class WhatsAppAccount(SQLModel, table=True):
    """What outlives a WhatsApp number's connection, whose row and credentials are deleted."""

    __tablename__ = "whatsapp_accounts"

    account_id: str = Field(foreign_key="channel_accounts.id", ondelete="CASCADE", primary_key=True, sa_type=UUID_TYPE)
    waba_id: str = Field(index=True)


class InstagramConnection(SQLModel, table=True):
    """An Instagram account's credentials, from the client's own Meta app; deleted on disconnect."""

    __tablename__ = "instagram_connections"

    account_id: str = Field(foreign_key="channel_accounts.id", ondelete="CASCADE", primary_key=True, sa_type=UUID_TYPE)
    access_token: str = Field(sa_column=Column(EncryptedString, nullable=False))
    app_secret: str = Field(sa_column=Column(EncryptedString, nullable=False))
    webhook_verify_token: str = Field(sa_column=Column(String, nullable=False, unique=True))
    token_expires_at: Optional[datetime] = moment(nullable=True)
    updated_at: datetime = moment()


class ContactChannel(SQLModel, table=True):
    """Where a contact can be reached on one channel. Made when a chat starts, not on import."""

    __tablename__ = "contact_channels"
    __table_args__ = (
        Index("uq_contact_channels_address", "org_id", "channel", "address", "account_id",
              unique=True, postgresql_nulls_not_distinct=True),
    )

    id: str = id_field()
    org_id: str = Field(sa_type=UUID_TYPE)
    contact_id: Optional[str] = ref("contacts", default=None, ondelete="SET NULL", index=True)
    channel: str
    # WhatsApp: phone digits, or Meta's ID for someone who hides their number. Instagram: their ID.
    address: str
    # Only when the address means nothing to our other accounts, as on Instagram.
    account_id: Optional[str] = ref("channel_accounts", default=None, ondelete="CASCADE")
    created_at: datetime = moment()

    @property
    def phone(self) -> str | None:
        """The address when it is a complete phone number."""
        return self.address if self.channel == WHATSAPP and re.fullmatch(r"[0-9]{7,15}", self.address) else None
