from pydantic import ConfigDict, Field

from app.models.ids import Id
from app.utils.contact_parser import DialingCode
from app.utils.message_payload import TemplateVariables


class SendRequest(TemplateVariables):
    model_config = ConfigDict(extra="forbid")

    # Checked in services/send.py, so the error is one plain sentence.
    to: str = Field(max_length=32)
    # For a number without one. Left out, the token's own is used.
    country_code: DialingCode | None = None
    template_id: Id
    # The caller's own ID for this message, such as an order number: sent once, however often it's repeated.
    reference: str | None = Field(default=None, min_length=1, max_length=200)
