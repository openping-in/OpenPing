from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime
from sqlmodel import Field, SQLModel

from app.models.ids import id_field, ref
from app.models.templates import utcnow
from app.models.whatsapp import EncryptedString


class IntegrationConnection(SQLModel, table=True):
    """One account connected to one connector. The same account can be connected more than once."""

    __tablename__ = "integration_connections"

    id: str = id_field()
    connector: str = Field(index=True)  # a key of services.integrations.CONNECTORS
    # Google's permanent ID for the account ("sub"); its email address can change.
    account_id: str = Field(index=True)
    account_email: str
    access_token: str = Field(sa_column=Column(EncryptedString, nullable=False))
    refresh_token: str = Field(sa_column=Column(EncryptedString, nullable=False))
    # When the access token stops working, about an hour after Google issues it.
    expires_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    scopes: str  # space-separated, as Google granted them
    connected_by: Optional[str] = ref("users", default=None)
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    updated_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
