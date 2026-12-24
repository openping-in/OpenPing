"""What each channel allows. Code asks "can this chat take a template?", never "is this WhatsApp?"."""

from dataclasses import dataclass
from datetime import timedelta

from app.models.channels import INSTAGRAM, WHATSAPP


@dataclass(frozen=True)
class Rules:
    templates: bool
    send_media: bool
    text_limit: int
    text_limit_unit: str  # characters | bytes (UTF-8)
    # How long after the customer's last message a free-form reply is allowed.
    reply_window: timedelta = timedelta(hours=24)


_RULES = {
    WHATSAPP: Rules(templates=True, send_media=True, text_limit=4096, text_limit_unit="characters"),
    # Meta fetches Instagram files from a public link, and ours are private.
    INSTAGRAM: Rules(templates=False, send_media=False, text_limit=1000, text_limit_unit="bytes"),
}


def rules(channel: str) -> Rules:
    return _RULES[channel]
