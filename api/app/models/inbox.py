"""Conversations and their messages, for every channel."""
from datetime import datetime

from sqlalchemy import Column, DateTime, Index, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Relationship, SQLModel

from app.models.channels import WHATSAPP, ChannelAccount, ContactChannel
from app.models.ids import UUID_TYPE, id_field, ref
from app.models.templates import utcnow


def timefield(nullable=False):
    return Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True)) if nullable else Field(default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False))


class Conversation(SQLModel, table=True):
    """One of our accounts talking to one of a contact's channels."""

    __tablename__ = "conversations"
    __table_args__ = (UniqueConstraint("account_id", "contact_channel_id"),
                      Index("ix_conversations_activity", "account_id", "last_activity_at", "id"))
    id: str = id_field()
    account_id: str = ref("channel_accounts")
    contact_channel_id: str = ref("contact_channels", index=True)
    profile_name: str = ""
    last_message_id: str | None = Field(default=None, sa_type=UUID_TYPE)
    last_activity_at: datetime = timefield()
    last_inbound_at: datetime | None = timefield(True)
    next_seq: int = 0
    read_seq: int = 0
    unread_count: int = 0
    revision: int = 0
    # Someone on the team stepped in: runs from before this end, and until the second none start.
    flows_stopped_at: datetime | None = timefield(True)
    flows_paused_until: datetime | None = timefield(True)

    account: ChannelAccount = Relationship(sa_relationship_kwargs={"lazy": "joined", "innerjoin": True})
    contact_channel: ContactChannel = Relationship(sa_relationship_kwargs={"lazy": "joined", "innerjoin": True})

    @property
    def channel(self) -> str:
        return self.account.channel

    @property
    def contact_id(self) -> str | None:
        return self.contact_channel.contact_id

    @property
    def phone(self) -> str | None:
        return self.contact_channel.phone

    @property
    def phone_number_id(self) -> str | None:
        return self.account.external_id if self.channel == WHATSAPP else None

    @property
    def waba_id(self) -> str | None:
        return self.account.whatsapp.waba_id if self.account.whatsapp else None


class Message(SQLModel, table=True):
    """Every channel's messages, with their content and latest state."""

    __tablename__ = "messages"
    __table_args__ = (UniqueConstraint("account_id", "provider_message_id"),
                      Index("ix_messages_thread", "conversation_id", "seq"),
                      Index("ix_messages_expiry", "expired", "created_at"),
                      Index("ix_messages_resend_of", "resend_of", postgresql_where=text("resend_of IS NOT NULL")))
    id: str = id_field()
    conversation_id: str = ref("conversations")
    # The channel's message IDs are only unique within one account.
    account_id: str = ref("channel_accounts")
    provider_message_id: str | None = None
    direction: str  # IN | OUT
    # Its place in the thread; NULL when it expired before it was ever shown.
    seq: int | None = None
    type: str = "unknown"
    text: str = Field(default="", sa_column=Column(Text, nullable=False, server_default=""))
    payload: dict | None = Field(default=None, sa_column=Column(JSONB(none_as_null=True)))
    # Outgoing only, and never backwards: see STATUS_RANK.
    status: str | None = None
    # The event that set the status: Meta's status, or its refusal.
    status_event: dict | None = Field(default=None, sa_column=Column(JSONB(none_as_null=True)))
    reaction: dict | None = Field(default=None, sa_column=Column(JSONB(none_as_null=True)))
    reaction_at: datetime | None = timefield(True)
    resend_of: str | None = Field(default=None, sa_type=UUID_TYPE)
    expired: bool = False
    provider_at: datetime | None = timefield(True)
    created_at: datetime = timefield()

    @property
    def content(self) -> dict | None:
        """What was sent or received, as one object; None once expired."""
        return None if self.expired or self.payload is None else {"type": self.type, "text": self.text, **self.payload}

    @content.setter
    def content(self, value: dict) -> None:
        self.type, self.text = value["type"], value.get("text") or ""
        self.payload = {k: v for k, v in value.items() if k not in ("type", "text")}


# FAILED outranks SENT, as Meta may accept a message and then fail it; a delivery outranks both.
STATUS_RANK = {name: rank for rank, name in enumerate(
    ("QUEUED", "IN_FLIGHT", "UNKNOWN", "ACCEPTED", "SENT", "FAILED", "DELIVERED", "READ"), 1)}


class MediaAsset(SQLModel, table=True):
    __tablename__ = "inbox_media_assets"
    __table_args__ = (Index("ix_inbox_media_cleanup", "state", "created_at"),)
    id: str = id_field()
    account_id: str = ref("channel_accounts", index=True)
    # Set on WhatsApp's only; kept for assets from before accounts.
    waba_id: str | None = None
    phone_number_id: str | None = None
    message_id: str | None = Field(default=None, index=True)
    provider_id: str | None = None
    # Where to download it, for a channel that sends links instead of media IDs.
    provider_url: str | None = None
    object_key: str
    mime: str
    kind: str
    filename: str = "attachment"
    checksum: str | None = None
    size: int | None = None
    state: str = "PENDING"
    created_at: datetime = timefield()
    # An incoming download's tries and when the next may start.
    attempts: int = 0
    due_at: datetime = timefield()
