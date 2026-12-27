import json
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field as PydanticField, StringConstraints, model_validator

from app.models.ids import Id
from app.utils.message_payload import TemplateVariables

FILES = {"image", "audio", "video", "document", "sticker"}


class ReadBody(BaseModel):
    through_seq: int = PydanticField(ge=0)


class StartBody(BaseModel):
    contact_id: Id


def _web(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname or any(c.isspace() for c in url):
        raise ValueError("Links must start with https:// or http://")
    return url


Link = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000), AfterValidator(_web)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]


class Button(BaseModel):
    """Opens `url`; without one, tapping it sends its title back as the customer's message."""
    model_config = ConfigDict(extra="forbid")
    title: Label
    url: Link | None = None


class Card(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    subtitle: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] = ""
    asset_id: Id | None = None  # its picture
    url: Link | None = None  # opened by tapping the card
    buttons: list[Button] = PydanticField(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def more_than_a_title(self):
        if not (self.subtitle or self.asset_id or self.url or self.buttons):
            raise ValueError("A card needs a picture, subtitle, link or button besides its title")
        return self


class Post(BaseModel):
    """One of the account's own posts. `url` and `caption` are only what the thread shows."""
    model_config = ConfigDict(extra="forbid")
    id: Annotated[str, StringConstraints(pattern=r"^[0-9]{1,64}$")]
    url: Link | None = None
    caption: str = PydanticField(default="", max_length=2200)


class SendBody(BaseModel):
    """What a chat's channel takes is checked when sending (app/channels)."""
    model_config = ConfigDict(extra="forbid")
    type: Literal["text", "template", "image", "audio", "video", "document", "sticker", "reaction",
                  "heart", "post", "buttons", "carousel"] = "text"
    text: str = PydanticField(default="", max_length=4096)
    template_id: Id | None = None
    variables: dict = PydanticField(default_factory=dict)
    asset_id: Id | None = None
    # Several pictures in one message, instead of asset_id.
    asset_ids: list[Id] = PydanticField(default_factory=list, max_length=10)
    quick_replies: list[Label] = PydanticField(default_factory=list, max_length=13)
    buttons: list[Button] = PydanticField(default_factory=list, max_length=3)
    cards: list[Card] = PydanticField(default_factory=list, max_length=10)
    post: Post | None = None
    reply_to: Id | None = None
    emoji: str = PydanticField(default="", max_length=16)
    resend_of: Id | None = None
    confirm_duplicate_risk: bool = False

    @model_validator(mode="after")
    def valid_content(self):
        if self.type in {"text", "buttons"} and not self.text.strip():
            raise ValueError("Text cannot be empty")
        if self.type == "template" and not self.template_id:
            raise ValueError("An approved template is required")
        if self.asset_ids and (self.type != "image" or self.asset_id or len(set(self.asset_ids)) != len(self.asset_ids)):
            raise ValueError("Several attachments must be different images, without a single one beside them")
        if self.type in FILES and not (self.asset_id or self.asset_ids):
            raise ValueError("An uploaded attachment is required")
        if self.type == "reaction" and not self.reply_to:
            raise ValueError("A reaction target is required")
        if self.asset_id and self.type not in FILES:
            raise ValueError("Only attachment messages may reference a media asset")
        if self.type != "template" and (self.template_id is not None or self.variables):
            raise ValueError("Template fields require a template message")
        if self.type in {"audio", "sticker", "reaction", "template", "heart", "post", "carousel"} and self.text:
            raise ValueError("This message type does not accept a caption or text body")
        if self.type in {"image", "video", "document"} and len(self.text) > 1024:
            raise ValueError("Attachment captions must be at most 1024 characters")
        if self.type == "buttons" and len(self.text) > 640:
            raise ValueError("Text above buttons must be at most 640 characters")
        if self.type != "reaction" and self.emoji:
            raise ValueError("Emoji fields require a reaction message")
        if self.quick_replies and self.type != "text":
            raise ValueError("Quick replies go with a text message")
        for kind, field in (("buttons", self.buttons), ("carousel", self.cards), ("post", self.post)):
            if bool(field) != (self.type == kind):
                raise ValueError(f"A {kind} message needs its content, and no other type takes it")
        TemplateVariables(variables=self.variables)
        if len(json.dumps(self.variables, allow_nan=False)) > 16384:
            raise ValueError("Template variables exceed the size limit")
        return self
