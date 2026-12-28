import re

from pydantic import field_validator
from sqlmodel import Field, SQLModel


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


def _filled(value: str) -> str:
    if not value.strip():
        raise ValueError("Fill it in or remove it")
    return value.strip()


class InstagramMenuItem(SQLModel):
    title: str = Field(max_length=30)
    url: str = Field(default="", max_length=2000)

    @field_validator("title")
    @classmethod
    def _title(cls, value):
        return _filled(value)

    @field_validator("url")
    @classmethod
    def _url(cls, value):
        value = value.strip()
        if value and not re.fullmatch(r"https://[^\s/]+\.[^\s/]+(/\S*)?", value):
            raise ValueError("The link must be a public https:// address")
        return value


class InstagramStarters(SQLModel):
    # Meta takes four questions, and advises at most five menu items.
    questions: list[str] = Field(default=[], max_length=4)
    menu: list[InstagramMenuItem] = Field(default=[], max_length=5)

    @field_validator("questions")
    @classmethod
    def _questions(cls, value):
        if any(len(q) > 80 for q in value):
            raise ValueError("A question can be up to 80 characters")
        return [_filled(q) for q in value]
