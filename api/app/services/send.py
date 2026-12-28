"""POST and GET /send: one template message to a phone number, through the inbox's own queue."""
import hashlib
import json

import phonenumbers
from fastapi import HTTPException, Request

from app.controllers import inbox as inbox_controller
from app.core.audience import _redis
from app.core.settings import settings
from app.models.contacts import phone_digits
from app.repositories import inbox_storage as storage
from app.repositories.contacts import ContactRepository
from app.repositories.inbox import InboxRepository
from app.repositories.templates import TemplateRepository
from app.schemas.send import SendRequest
from app.services import inbox
from app.services.contacts import ContactService
from app.services.templates import TemplateService
from app.utils.contact_parser import normalize_phone
from app.utils.message_payload import (
    missing_variables,
    required_variables,
    unsupported_reason,
)

REFERENCE_SECONDS = 24 * 60 * 60
# Reloading a link, or an app previewing it, must not send again.
REPEAT_SECONDS = 60


def _recipient(to: str, country_code: str | None) -> str:
    """The number in digits. One with + or 00 is sent as written; any other is read as a number of country_code."""
    raw = to.strip()
    if raw.startswith(("+", "00")):
        number = phone_digits(normalize_phone(None, raw))
        if 7 <= len(number) <= 15:
            return number
        raise HTTPException(422, "This phone number isn't valid. Check the digits after the country code")
    if not country_code:
        raise HTTPException(422, "Add the country code to the phone number, like +91 98765 43210, or use a token that has one")
    try:
        # Drops a leading 0, and a country code written without its +.
        number = phonenumbers.parse(raw, phonenumbers.region_code_for_country_code(int(country_code)))
    except phonenumbers.NumberParseException:
        number = None
    if number is None or not phonenumbers.is_valid_number(number):
        raise HTTPException(422, f"This isn't a +{country_code} phone number. Check the digits, or start with + and another country code")
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)[1:]


def _unused(required: dict, variables: dict) -> list[str]:
    """Values the template has nowhere to put. Sent anyway, the message would arrive without them."""
    header = set(required["header"]["tokens"])
    if required["header"]["media"]:
        header |= {"link", "media_id", "filename"}
    if required["header"]["location"]:
        header |= {"latitude", "longitude", "name", "address"}
    places = {"header": header, "body": set(required["body"]["tokens"]), "buttons": {str(b["index"]) for b in required["buttons"]}}
    sections = {*places, "products"} if required["products"] else places
    unknown = [section for section, values in variables.items() if values and section not in sections]
    return unknown + [f"{section}.{key}" for section, known in places.items() for key, value in (variables.get(section) or {}).items()
                      if str(value or "").strip() and str(key) not in known]


async def _check(session, waba: str, body: SendRequest) -> None:
    """Refuse a bad request before it leaves a contact or an empty chat behind."""
    template = await TemplateService(TemplateRepository(session)).get_scoped(body.template_id, waba)
    if reason := unsupported_reason(template.components):
        raise HTTPException(422, reason)
    header = body.variables.get("header") or {}
    every = required_variables(template.components)
    required = every["header"]
    unused = _unused(every, body.variables)
    if not required["media"] and {"header.link", "header.media_id"} & set(unused):
        raise HTTPException(422, "This template has no place for a file. Remove the file, or use a template with a document, picture or video header")
    if unused:
        raise HTTPException(422, f"This template has no place for: {', '.join(unused)}")
    # A template's own picture or video is what it's meant to send. Its sample document is someone else's report.
    if required["media"] and (required["format"] == "DOCUMENT" or not required["sample"]) and not (header.get("link") or header.get("media_id")):
        raise HTTPException(422, "This template needs a file: add header.link or header.media_id")
    if header.get("link") and not header.get("media_id") and required["media"] and not str(header["link"]).startswith("https://"):
        raise HTTPException(422, "header.link must start with https://")
    if missing := missing_variables(template.components, body.variables):
        raise HTTPException(422, f"Missing values: {', '.join(missing)}")


async def send(session, request: Request, actor: str, body: SendRequest, *, once: bool) -> dict:
    body = body.model_copy(update={"to": _recipient(body.to, body.country_code or getattr(request.state, "country_code", None))})
    waba, number, _ = await inbox.active_scope(session)
    if not waba or not number:
        raise HTTPException(409, "Connect WhatsApp first")
    await _check(session, waba, body)

    guard, seconds = None, REFERENCE_SECONDS
    if body.reference:
        guard = ["reference", body.reference]
    elif once:
        guard, seconds = ["repeat", body.to, body.template_id, body.variables], REPEAT_SECONDS
    if guard:
        digest = hashlib.sha256(json.dumps([actor, number, *guard], sort_keys=True).encode()).hexdigest()
        guard = f"{settings.database_url.rsplit('/', 1)[-1]}:send:{digest}"
        if not await _redis().set(guard, "", nx=True, ex=seconds):
            if message_id := await _redis().get(guard):
                return {"message_id": message_id, "state": "QUEUED", "duplicate": True}
            raise HTTPException(409, "This message is already being sent")

    try:
        contact = await ContactService(ContactRepository(session)).get_or_create_by_phone(waba, body.to, body.to, actor)
        chat = await inbox.start_conversation(session, contact.id)
        sent = await inbox_controller.send(session, request, chat.id, {
            "type": "template", "template_id": body.template_id, "variables": body.variables})
    except Exception:
        # Nothing was queued, so the same request may try again.
        if guard:
            await _redis().delete(guard)
        raise
    if guard:
        await _redis().set(guard, sent["message_id"], xx=True, keepttl=True)
    return {**sent, "duplicate": False}


async def status(session, message_id: str) -> dict:
    key = await InboxRepository(session).get_key(message_id)
    if key is None or key.direction != "OUT":
        raise HTTPException(404, "Message not found")
    try:
        chat = await inbox.scoped_conversation(session, key.conversation_id)
    except HTTPException:
        raise HTTPException(404, "Message not found") from None
    event = (await storage.events(chat, [key.id]))[0].get(key.id)
    state = storage.status(event)
    return {"message_id": key.id, "state": state, "error": storage.reason(event) if state == "FAILED" else None}
