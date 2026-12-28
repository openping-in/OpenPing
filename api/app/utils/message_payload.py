"""Build send-time values for a stored template; templates/meta_payload.py builds its definition.
Placeholder names determine parameter_name."""

from datetime import datetime, timedelta
import re

from pydantic import field_validator
from sqlmodel import Field, SQLModel

from app.models.contacts import phone_digits
from app.schemas.templates import VARIABLE_PATTERN, variable_tokens

# Catalog templates -> (fewest, most) products picked when sending. A catalog's one is its cover.
PRODUCT_TYPES = {"CATALOG": (0, 1), "MPM": (1, 30), "SPM": (1, 1)}

# Types with supported send-time inputs. Add other types only alongside the UI that collects their
# required parameters.
SUPPORTED_TYPES = {"STANDARD", *PRODUCT_TYPES}

# Header format -> the parameter type Meta wants for it.
MEDIA_FORMATS = {"IMAGE": "image", "VIDEO": "video", "DOCUMENT": "document"}

# Contact columns a variable may be bound to. `phone` is the resolved digits.
CONTACT_FIELDS = ("name", "phone", "instagram_username", "facebook_user_id")
_CONTACT_PREFIX = "contact."

# Meta rejects newlines, tabs, and runs of more than four spaces in text parameters; normalize sheet
# values.
_WHITESPACE = re.compile(r"\s+")


# Meta deletes uploaded media after 30 days. 28 leaves room for the held-back retry a day later and
# a file uploaded before the campaign was created.
# ponytail: a campaign paused or waiting past day 30 still fails at Meta; re-upload at send if that matters.
MEDIA_SCHEDULE_DAYS = 28


class MissingValue(Exception):
    """A variable resolved to nothing for this particular recipient."""


def is_named(tokens: list[str]) -> bool:
    """Infer named parameters from nonnumeric placeholders; schema validation forbids mixed
    styles."""
    return bool(tokens) and not tokens[0].isdigit()


def _clean(value: str) -> str:
    return _WHITESPACE.sub(" ", str(value)).strip()


def _text_param(token: str, value: str) -> dict:
    param: dict = {"type": "text", "text": value}
    if not token.isdigit():
        param["parameter_name"] = token
    return param


def _resolve(spec, contact, label: str, fields: dict | None = None) -> str:
    """Resolve contact.<field> from upload fields first, then the contact; all other values are
    literals."""
    spec = "" if spec is None else str(spec)
    if spec.startswith(_CONTACT_PREFIX):
        field = spec[len(_CONTACT_PREFIX) :]
        if contact is None:
            raise MissingValue(f"{label} needs a contact")
        if fields and fields.get(field):
            raw = fields[field]
        elif field == "phone":
            raw = phone_digits(contact.phone)
        else:
            raw = getattr(contact, field, None) if field in CONTACT_FIELDS else None
        value = _clean(raw or "")
    else:
        value = _clean(spec)

    if not value:
        raise MissingValue(f"{label} has no value for this contact")
    return value




def unsupported_reason(stored: dict | None) -> str | None:
    """Why this template cannot be broadcast, or None if it can."""
    stored = stored or {}
    template_type = stored.get("type") or "STANDARD"

    if template_type not in SUPPORTED_TYPES and not _product_cards(stored):
        label = template_type.replace("_", " ").lower()
        return (
            f"Broadcasts cannot send {label} templates yet — they need "
            "send-time parameters (cards or offers) that "
            "the broadcast form does not collect."
        )

    if stored.get("unsupported"):
        return (
            "This template uses components this app cannot read. Edit it in "
            "WhatsApp Manager and press Sync."
        )

    return None


def _product_cards(stored: dict) -> list[dict]:
    """The cards of a product carousel; none for a carousel of pictures or videos."""
    cards = stored.get("carousel") or [] if stored.get("type") == "CAROUSEL" else []
    return cards if all((c.get("header") or {}).get("format") == "PRODUCT" for c in cards) else []


def _product_ids(variables: dict | None) -> list[str]:
    return ((variables or {}).get("products") or {}).get("ids") or []


def required_variables(stored: dict | None) -> dict:
    """Derive required send-time inputs for the form so placeholder rules stay in the API."""
    stored = stored or {}
    header = stored.get("header") or {}
    header_format = header.get("format")
    header_tokens = (
        variable_tokens(header.get("text") or "") if header_format == "TEXT" else []
    )
    body_tokens = variable_tokens((stored.get("body") or {}).get("text") or "")

    buttons = []
    for index, button in enumerate(stored.get("buttons") or []):
        btype = button.get("type")
        if btype == "URL" and variable_tokens(button.get("url") or ""):
            buttons.append(
                {
                    "index": index,
                    "type": "URL",
                    "label": button.get("text") or "",
                    # What the value is appended to, so the form can show it.
                    "url": button.get("url") or "",
                }
            )
        elif btype == "COPY_CODE":
            buttons.append(
                {
                    "index": index,
                    "type": "COPY_CODE",
                    "label": "Coupon code",
                    "default": button.get("example") or "",
                }
            )
    cards = _product_cards(stored)
    for number, card in enumerate(cards):
        for index, button in enumerate(card.get("buttons") or []):
            if button.get("type") == "URL" and variable_tokens(button.get("url") or ""):
                buttons.append({"index": f"card{number}.{index}", "type": "URL",
                                "label": f"Card {number + 1}: {button.get('text') or 'link'}", "url": button.get("url") or ""})

    # A carousel shows one product on each of its cards.
    products = (len(cards), len(cards)) if cards else PRODUCT_TYPES.get(stored.get("type") or "")
    return {
        "products": {"min": products[0], "max": products[1]} if products else None,
        "parameter_format": "NAMED"
        if is_named(header_tokens or body_tokens)
        else "POSITIONAL",
        "header": {
            "format": header_format,
            "tokens": header_tokens,
            # Media headers always need an asset at send time, variables or not.
            "media": header_format in MEDIA_FORMATS,
            # With a sample file on the template, uploading custom media is optional.
            "sample": header_format in MEDIA_FORMATS and bool(sample_link(stored)),
            "location": header_format == "LOCATION",
        },
        "body": {"tokens": body_tokens},
        "buttons": buttons,
        "contact_fields": list(CONTACT_FIELDS),
    }


def sample_link(stored: dict | None) -> str:
    """The template's approved sample file, sent when the user picks no custom media."""
    header = (stored or {}).get("header") or {}
    link = str(header.get("sample_url") or header.get("example") or "").strip()
    return link if link.startswith("https://") else ""


def media_missing(stored: dict | None, variables: dict | None) -> bool:
    """The template's header needs a file and there is neither an uploaded one nor a sample."""
    header = (variables or {}).get("header") or {}
    return (
        required_variables(stored)["header"]["media"]
        and not str(header.get("media_id") or header.get("link") or "").strip()
        and not sample_link(stored)
    )


def media_outlives_upload(stored: dict | None, scheduled_at: datetime | None, now: datetime) -> bool:
    """Scheduled too far ahead for its uploaded file to still exist at Meta."""
    return bool(
        scheduled_at
        and required_variables(stored)["header"]["media"]
        and scheduled_at > now + timedelta(days=MEDIA_SCHEDULE_DAYS)
    )


def missing_variables(
    stored: dict | None, variables: dict | None, columns: list[str] | tuple = ()
) -> list[str]:
    """Find missing mapping values before sending; contact.<column> may reference the upload's
    columns."""
    required = required_variables(stored)
    variables = variables or {}
    missing: list[str] = []

    header = variables.get("header") or {}
    for token in required["header"]["tokens"]:
        if not str(header.get(token) or "").strip():
            missing.append(f"header {{{{{token}}}}}")
    if media_missing(stored, variables):
        missing.append(f"{required['header']['format'].lower()} header asset")
    if required["header"]["location"]:
        for key in ("latitude", "longitude"):
            try:
                float(str(header.get(key)).strip())
            except ValueError:
                missing.append(f"location {key} (a number)")

    body = variables.get("body") or {}
    for token in required["body"]["tokens"]:
        if not str(body.get(token) or "").strip():
            missing.append(f"body {{{{{token}}}}}")

    buttons = variables.get("buttons") or {}
    for button in required["buttons"]:
        value = buttons.get(str(button["index"])) or button.get("default")
        if not str(value or "").strip():
            missing.append(f"button {button['index'] + 1} value" if isinstance(button["index"], int) else f"{button['label']} value")

    if limits := required["products"]:
        count = len(_product_ids(variables))
        if count < limits["min"]:
            missing.append("a product from your catalog" if limits["min"] == 1 else f"{limits['min']} products from your catalog, one for each card")
        elif count > limits["max"]:
            missing.append(f"at most {limits['max']} {'product' if limits['max'] == 1 else 'products'}")

    known = {*CONTACT_FIELDS, *columns}
    unknown = [
        spec
        for section in ("header", "body", "buttons")
        for spec in (variables.get(section) or {}).values()
        if isinstance(spec, str)
        and spec.startswith(_CONTACT_PREFIX)
        and spec[len(_CONTACT_PREFIX) :] not in known
    ]
    missing += [f"unknown contact field in {spec}" for spec in unknown]

    return missing




def build_components(
    stored: dict | None, variables: dict | None, contact=None, fields: dict | None = None
) -> list[dict]:
    """Build one recipient's components, omitting components with no values; Meta rejects empty
    parameter arrays."""
    stored = stored or {}
    variables = variables or {}
    components: list[dict] = []
    template_type, products, cards = stored.get("type"), _product_ids(variables), _product_cards(stored)
    if template_type in ("SPM", "MPM") and not products:
        raise MissingValue("This template needs a product from your catalog")
    if len(products) < len(cards):
        raise MissingValue(f"This template needs {len(cards)} products from your catalog, one for each card")
    if template_type == "SPM":
        product = {"product_retailer_id": products[0], "catalog_id": variables["products"]["catalog_id"]}
        components.append({"type": "header", "parameters": [{"type": "product", "product": product}]})

    header = stored.get("header") or {}
    header_format = header.get("format")
    header_vars = variables.get("header") or {}

    if header_format == "TEXT":
        tokens = variable_tokens(header.get("text") or "")
        if tokens:
            components.append(
                {
                    "type": "header",
                    "parameters": [
                        _text_param(
                            token,
                            _resolve(header_vars.get(token), contact, f"header {{{{{token}}}}}", fields),
                        )
                        for token in tokens
                    ],
                }
            )
    elif header_format in MEDIA_FORMATS:
        kind = MEDIA_FORMATS[header_format]
        media_id = str(header_vars.get("media_id") or "").strip()
        # Meta downloads a link itself; the server never fetches it.
        link = str(header_vars.get("link") or "").strip() or sample_link(stored)
        if not media_id and not link:
            raise MissingValue(f"{kind} header needs an uploaded file")
        if not media_id and not link.startswith("https://"):
            raise MissingValue("The file link must start with https://")
        media = {"id": media_id} if media_id else {"link": link}
        if kind == "document":
            media["filename"] = header_vars.get("filename") or "document.pdf"
        components.append({"type": "header", "parameters": [{"type": kind, kind: media}]})
    elif header_format == "LOCATION":
        # Literal values only: one pin for the whole broadcast. Name and
        # address are optional to Meta and dropped when blank.
        location = {
            "latitude": str(header_vars.get("latitude")).strip(),
            "longitude": str(header_vars.get("longitude")).strip(),
        }
        for key in ("name", "address"):
            value = _clean(header_vars.get(key) or "")
            if value:
                location[key] = value
        components.append(
            {"type": "header", "parameters": [{"type": "location", "location": location}]}
        )

    body_tokens = variable_tokens((stored.get("body") or {}).get("text") or "")
    if body_tokens:
        body_vars = variables.get("body") or {}
        components.append(
            {
                "type": "body",
                "parameters": [
                    _text_param(
                        token,
                        _resolve(body_vars.get(token), contact, f"body {{{{{token}}}}}", fields),
                    )
                    for token in body_tokens
                ],
            }
        )

    button_vars = variables.get("buttons") or {}
    for index, button in enumerate(stored.get("buttons") or []):
        btype = button.get("type")
        key = str(index)

        if btype == "URL" and variable_tokens(button.get("url") or ""):
            # URL variables are plain-text suffixes and never take parameter_name, even in named
            # templates.
            value = _resolve(button_vars.get(key), contact, f"button {index + 1}", fields)
            components.append(
                {
                    "type": "button",
                    "sub_type": "url",
                    "index": key,
                    "parameters": [{"type": "text", "text": value}],
                }
            )
        elif btype == "COPY_CODE":
            value = _resolve(
                button_vars.get(key) or button.get("example"),
                contact,
                f"button {index + 1}",
                fields,
            )
            components.append(
                {
                    "type": "button",
                    "sub_type": "copy_code",
                    "index": key,
                    "parameters": [{"type": "coupon_code", "coupon_code": value}],
                }
            )

    if template_type in ("CATALOG", "MPM") and products:
        action: dict = {"thumbnail_product_retailer_id": products[0]}
        if template_type == "MPM":
            action["sections"] = [{"title": "Products", "product_items": [{"product_retailer_id": i} for i in products]}]
        # Meta's examples spell these "CATALOG" and "mpm".
        components.append({"type": "button", "sub_type": "CATALOG" if template_type == "CATALOG" else "mpm", "index": "0",
                           "parameters": [{"type": "action", "action": action}]})

    if cards:
        built = []
        for number, (card, product_id) in enumerate(zip(cards, products)):
            product = {"product_retailer_id": product_id, "catalog_id": variables["products"]["catalog_id"]}
            parts: list[dict] = [{"type": "header", "parameters": [{"type": "product", "product": product}]}]
            for index, button in enumerate(card.get("buttons") or []):
                if button.get("type") == "URL" and variable_tokens(button.get("url") or ""):
                    value = _resolve(button_vars.get(f"card{number}.{index}"), contact, f"card {number + 1} button", fields)
                    parts.append({"type": "button", "sub_type": "url", "index": str(index), "parameters": [{"type": "text", "text": value}]})
            built.append({"card_index": number, "components": parts})
        components.append({"type": "carousel", "cards": built})

    return components


def render_text(stored: dict | None, components: list[dict]) -> str:
    """The text one recipient sees: header, body and footer with their values filled in."""
    return "\n\n".join(part for part in render_parts(stored, components) if part)


def render_parts(stored: dict | None, components: list[dict]) -> tuple[str, str, str]:
    """(header, body, footer) with values filled in. A media or location header shows as [image] etc."""
    stored = stored or {}
    params = {c["type"]: c.get("parameters") or [] for c in components if c["type"] in ("header", "body")}

    def fill(text: str, kind: str) -> str:
        # As Meta fills them: named values by name, numbered ones by position.
        filled = {p.get("parameter_name") or str(i): p.get("text", "") for i, p in enumerate(params.get(kind, []), 1)}
        return VARIABLE_PATTERN.sub(lambda m: filled.get(m.group(1), m.group(0)), text)

    header = stored.get("header") or {}
    return (
        fill(header.get("text") or "", "header") if header.get("format") == "TEXT"
        else f"[{header['format'].lower()}]" if header.get("format") else "",
        fill((stored.get("body") or {}).get("text") or "", "body"),
        (stored.get("footer") or {}).get("text") or "",
    )


def check_variables(value: dict) -> dict:
    for section in ("header", "body", "buttons"):
        fields = value.get(section)
        if fields is None:
            continue
        if not isinstance(fields, dict):
            raise ValueError(f"{section} variables must be an object")
        if any(item is not None and type(item) not in (str, int, float) for item in fields.values()):
            raise ValueError(f"{section} variable values must be text or numbers")
    if value.get("products") is not None:
        ids = value["products"].get("ids") if isinstance(value["products"], dict) else None
        if not isinstance(ids, list) or len(ids) > 30 or any(not isinstance(i, str) or not 0 < len(i) <= 100 for i in ids):
            raise ValueError("products needs ids: up to 30 product IDs from your catalog")
        # Only the IDs: which catalog they are in is the server's to say (catalog.fill_products).
        value = {**value, "products": {"ids": list(dict.fromkeys(ids))}}
    media_id = (value.get("header") or {}).get("media_id")
    if media_id is not None and str(media_id).strip() and not str(media_id).strip().isdigit():
        raise ValueError("header media_id must be a numeric WhatsApp media ID")
    return value


class TemplateVariables(SQLModel):
    # {"header": {...}, "body": {...}, "buttons": {...}, "products": {"ids": [...]}}
    variables: dict = Field(default_factory=dict)

    @field_validator("variables")
    @classmethod
    def _validate_variables(cls, value: dict) -> dict:
        return check_variables(value)
