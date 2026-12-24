"""A message's state: which event wins, why a send failed, and whether to try it again."""

from app.models.inbox import STATUS_RANK, Message
from app.utils.message_errors import ERROR_LABELS


def advance(message: Message, event: dict) -> bool:
    """Apply a status event unless a stronger one already has: late and repeated webhooks can't undo
    a delivery. The caller holds the message's row lock. True when it applied."""
    status = str(event.get("status", "")).upper()
    if STATUS_RANK.get(status, 0) < STATUS_RANK.get(message.status, 0) or status not in STATUS_RANK:
        return False
    message.status, message.status_event = status, event
    return True


def _error(event):
    """Meta's error and its words. A failed webhook carries them in errors[]; a refused send under
    response.error.error."""
    event = event if isinstance(event, dict) else {}
    errors = event.get("errors")
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        error = errors[0]
        data = error.get("error_data")
        text = (data.get("details") if isinstance(data, dict) else None) or error.get("title") or error.get("message")
    else:
        response = event.get("response")
        error = response.get("error") if isinstance(response, dict) else None
        error = error.get("error") if isinstance(error, dict) else None
        error = error if isinstance(error, dict) else {}
        text = event.get("error")
    return error, text


def reason(event, channel="whatsapp"):
    """Why a reply failed, as the thread shows it: a label for known WhatsApp codes, else Meta's own words."""
    error, text = _error(event)
    # The same number means something else on another channel.
    return (ERROR_LABELS.get(error.get("code")) if channel == "whatsapp" else None) or (text if isinstance(text, str) else None)


# Undeliverable or opted out: the same reply fails again. The window and template approval can
# change, so validate rechecks those on the resend instead.
_FINAL_CODES = {131026, 131050}


def resendable(event):
    """A FAILED reply that could succeed if sent again."""
    return _error(event)[0].get("code") not in _FINAL_CODES


def storable(value):
    """The value as PostgreSQL takes it: no NUL characters or lone surrogates, which text and jsonb
    refuse. Customers can type both, and one must not fail a webhook forever."""
    if isinstance(value, str):
        return value.replace("\x00", "").encode("utf-8", "replace").decode()
    if isinstance(value, dict):
        return {storable(k): storable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [storable(v) for v in value]
    return value
