from pydantic import field_validator
from sqlmodel import SQLModel


class InstagramConnect(SQLModel):
    access_token: str
    app_secret: str

    @field_validator("access_token", "app_secret", mode="before")
    @classmethod
    def _required(cls, value):
        value = str(value or "").strip()
        if not value:
            raise ValueError("This field is required")
        return value
