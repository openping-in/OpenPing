"""What each channel allows. Code asks "can this chat take a template?", never "is this WhatsApp?"."""

from dataclasses import dataclass
from datetime import timedelta

from app.core.settings import settings
from app.models.channels import INSTAGRAM, WHATSAPP


@dataclass(frozen=True)
class Rules:
    # The SendBody types an agent can send.
    sends: frozenset[str]
    text_limit: int
    text_limit_unit: str  # characters | bytes (UTF-8)
    # The channel downloads our files from a link, so this API needs a public address.
    files_by_link: bool = False
    captions: bool = True
    images_per_message: int = 1
    # Buttons under a text that disappear once one is tapped. 0: not offered.
    quick_replies: int = 0
    # How long after the customer's last message a free-form reply is allowed.
    reply_window: timedelta = timedelta(hours=24)

    @property
    def templates(self) -> bool:
        return "template" in self.sends


_RULES = {
    WHATSAPP: Rules(sends=frozenset({"text", "template", "image", "audio", "video", "document", "sticker", "reaction"}),
                    text_limit=4096, text_limit_unit="characters"),
    INSTAGRAM: Rules(sends=frozenset({"text", "image", "audio", "video", "document", "reaction", "heart", "post", "buttons", "carousel"}),
                     text_limit=1000, text_limit_unit="bytes", files_by_link=True, captions=False, images_per_message=10, quick_replies=13),
}


def rules(channel: str) -> Rules:
    return _RULES[channel]


def files_off(channel: str) -> str | None:
    """Why files can't be sent on this channel, or None when they can."""
    if not settings.inbox_media_enabled:
        return "Attachments are not enabled"
    if rules(channel).files_by_link and not settings.public_api_url.startswith("https://"):
        return "Files can't be sent until PUBLIC_API_URL is this server's public https address"
    return None
