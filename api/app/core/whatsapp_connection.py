"""Resolve env or DB credentials without mixing. settings.meta_* mirrors the process-wide
connection, refreshed by connection GET; resolve() picks the one a request or job works on."""

import logging
import secrets
from contextvars import ContextVar
from datetime import datetime

from sqlalchemy import text
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.settings import settings
from app.plugins import hooks
from app.core.settings import Settings
from app.models.templates import utcnow
from app.core import whatsapp_client as whatsapp
from app.models.whatsapp import WhatsAppConnection
from app.repositories.whatsapp import WhatsAppConnectionRepository

logger = logging.getLogger(__name__)
# Pristine env config: settings.meta_* is mutated by the mirror, so it can't pick the source.
_configured = Settings()
_configuration_error: str | None = None
_environment_phone: dict = {}
# Per task, so concurrent requests for different numbers never share credentials.
_current: ContextVar[WhatsAppConnection | None] = ContextVar("whatsapp_connection", default=None)
_NOT_CONNECTED = WhatsAppConnection(access_token="", waba_id="", phone_number_id="", app_secret="",
                                    webhook_verify_token="")


def uses_environment(config: Settings | None = None) -> bool:
    config = config or _configured
    if config.meta_credentials_source != "auto":
        return config.meta_credentials_source == "environment"
    return config.app_env == "development" and any(
        (config.meta_access_token, config.meta_waba_id, config.meta_phone_number_id)
    )


def environment_connection(config: Settings | None = None) -> WhatsAppConnection:
    config = config or _configured
    missing = [
        key for key in ("META_ACCESS_TOKEN", "META_WABA_ID", "META_PHONE_NUMBER_ID")
        if not getattr(config, key.lower()).strip()
    ]
    if missing:
        raise ValueError(f"Environment WhatsApp connection is incomplete: set {', '.join(missing)}")
    return WhatsAppConnection(
        id=None,  # never stored: public() tells it from a stored connection by this
        access_token=config.meta_access_token.strip(),
        waba_id=config.meta_waba_id.strip(),
        phone_number_id=config.meta_phone_number_id.strip(),
        app_secret=config.meta_app_secret.strip(),
        webhook_verify_token=config.meta_webhook_verify_token.strip(),
        display_phone_number=_environment_phone.get("display_phone_number"),
        verified_name=_environment_phone.get("verified_name"),
    )


def configuration_error() -> str | None:
    return _configuration_error


def apply_to_settings(connection: WhatsAppConnection | None) -> None:
    settings.meta_access_token = connection.access_token if connection else ""
    settings.meta_waba_id = connection.waba_id if connection else ""
    settings.meta_phone_number_id = connection.phone_number_id if connection else ""
    settings.meta_app_secret = connection.app_secret if connection else ""
    settings.meta_webhook_verify_token = (
        connection.webhook_verify_token if connection else ""
    )


def _mirror() -> WhatsAppConnection:
    return WhatsAppConnection(
        access_token=settings.meta_access_token, waba_id=settings.meta_waba_id,
        phone_number_id=settings.meta_phone_number_id, app_secret=settings.meta_app_secret,
        webhook_verify_token=settings.meta_webhook_verify_token,
    )


def current() -> WhatsAppConnection:
    """The connection this task last resolved, else the process-wide one in settings."""
    return _current.get() or _mirror()


def configured(*, sending: bool = False) -> bool:
    """settings.meta_configured (or meta_sending_configured) for this task's connection."""
    connection = current()
    return bool(connection.access_token and connection.waba_id and (connection.phone_number_id or not sending))


async def get_connection(
    session: AsyncSession, *, waba_id: str | None = None, phone_number_id: str | None = None
) -> WhatsAppConnection | None:
    return await WhatsAppConnectionRepository(session).get(waba_id=waba_id, phone_number_id=phone_number_id)


async def resolve(
    session: AsyncSession, *, waba_id: str | None = None, phone_number_id: str | None = None
) -> WhatsAppConnection | None:
    """The preferred (else first) connection, or the first with this number and/or WABA; None if
    none matches. It becomes this task's connection: Graph calls after it use its credentials."""
    connection = None
    if not uses_environment():
        picked = hooks.preferred_number() if waba_id is None and phone_number_id is None else None
        if picked:
            connection = await get_connection(session, waba_id=None, phone_number_id=picked)
        connection = connection or await get_connection(session, waba_id=waba_id, phone_number_id=phone_number_id)
    if connection is None and (uses_environment() or (settings.app_env != "production" and not await any_stored(session))):
        # The environment's connection; in development also the startup one while nothing is stored.
        mirror = _mirror()
        if mirror.waba_id and waba_id in (None, mirror.waba_id) and phone_number_id in (None, mirror.phone_number_id) \
                and hooks.may_use_environment(mirror.waba_id):
            connection = mirror
    # Bound even when nothing matched, so later Graph calls fail as not connected instead of
    # falling back to another number's credentials.
    _current.set(connection or _NOT_CONNECTED)
    return connection


async def any_stored(session: AsyncSession) -> bool:
    """Whether any connection is stored, whoever may see it: raw SQL, so no ORM filter applies."""
    return bool((await session.execute(text("SELECT EXISTS (SELECT 1 FROM whatsapp_connections)"))).scalar())


async def load_into_settings(
    session: AsyncSession, *, validate_environment: bool = False
) -> WhatsAppConnection | None:
    global _configuration_error, _environment_phone
    if uses_environment():
        try:
            connection = environment_connection()
        except ValueError as error:
            _configuration_error = str(error)
            apply_to_settings(None)
            return None
        apply_to_settings(connection)
        if validate_environment:
            try:
                _environment_phone = await validate_credentials(
                    access_token=connection.access_token,
                    waba_id=connection.waba_id,
                    phone_number_id=connection.phone_number_id,
                )
                _configuration_error = None
                connection.display_phone_number = _environment_phone.get("display_phone_number")
                connection.verified_name = _environment_phone.get("verified_name")
            except whatsapp.MetaApiError as error:
                _configuration_error = error.message
                logger.warning("Environment WhatsApp validation failed (Meta code %s)", error.code)
        return connection

    _configuration_error = None
    connection = await get_connection(session)
    apply_to_settings(connection)
    return connection


class AppSecretMismatch(whatsapp.MetaApiError):
    """Meta rejected the appsecret_proof: the app secret is from another Meta app than the token."""


async def validate_credentials(
    *, access_token: str, waba_id: str, phone_number_id: str, app_secret: str | None = None
) -> dict:
    """Verify token access and number ownership; return the number's Graph record or raise
    MetaApiError."""
    # The secret signs the call: Meta rejects a wrong proof, so a secret from another app fails
    # here instead of silently failing every webhook signature later.
    try:
        numbers = await whatsapp.connect(access_token, app_secret=app_secret or None).list_phone_numbers(
            waba_id=waba_id, fields="id,display_phone_number,verified_name", limit=100
        )
    except whatsapp.MetaApiError as error:
        if "appsecret_proof" in error.message:
            raise AppSecretMismatch(400, {"error": {"code": error.code, "message": (
                "The app secret doesn't match this access token's Meta app.")}}) from error
        raise
    for number in numbers.get("data") or []:
        if str(number.get("id")) == phone_number_id:
            return number
    raise whatsapp.MetaApiError(
        400,
        {
            "error": {
                "code": 100,
                "message": "That phone number ID does not belong to this "
                "WhatsApp Business Account.",
            }
        },
    )


def embedded_signup_public(config: Settings | None = None) -> dict | None:
    """What the browser needs to open Meta's pop-up, or None while the feature is off. All of it
    is public: Meta's SDK puts the same values in the page."""
    config = config or _configured
    if not config.is_whatsapp_embedded_signup_turned_on or uses_environment(config):
        return None
    return {
        "app_id": config.meta_app_id.strip(),
        "config_id": config.meta_embedded_signup_config_id.strip(),
        "graph_version": config.meta_graph_version,
    }


async def exchange_embedded_signup_code(
    *, code: str, waba_id: str, phone_number_id: str, pin: str, config: Settings | None = None
) -> tuple[str, dict]:
    """Trade the pop-up's code for the business token, check the IDs the browser sent, then
    register the number on Cloud API. Returns (token, phone record)."""
    config = config or _configured
    # The env app's secret, never the stored row's: the row may hold another app pasted in earlier.
    app_id, app_secret = config.meta_app_id.strip(), config.meta_app_secret.strip()
    token = await whatsapp.exchange_code(
        code, app_id=app_id, app_secret=app_secret, graph_version=config.meta_graph_version
    )
    # The IDs come from the browser; this proves the new token can reach that WABA and number.
    phone = await validate_credentials(
        access_token=token, waba_id=waba_id, phone_number_id=phone_number_id, app_secret=app_secret
    )
    graph = whatsapp.connect(token, app_secret=app_secret)
    # Meta: a WhatsApp Business app (coexistence) number is already registered and must not be
    # registered again. OpenPing does not do the history sync coexistence needs, so refuse it.
    if (await graph.get_phone_number(phone_number_id, fields="is_on_biz_app")).get("is_on_biz_app") is True:
        raise whatsapp.MetaApiError(400, {"error": {"code": 100, "message": (
            "This number is on the WhatsApp Business app. OpenPing supports Cloud API numbers only.")}})
    # A new number cannot send until it is registered; the PIN becomes its two-step PIN, or must
    # match the one already set. Register before subscribing, so a wrong PIN leaves no webhooks
    # pointed at a number OpenPing did not save.
    await graph.register_phone_number(pin, phone_number_id=phone_number_id)
    await subscribe_waba(access_token=token, waba_id=waba_id)
    return token, phone


async def subscribe_waba(*, access_token: str, waba_id: str) -> None:
    """Turn on webhook delivery for the token's app on this WABA."""
    await whatsapp.connect(access_token).subscribe_app_to_waba(waba_id=waba_id)


async def save_connection(
    session: AsyncSession,
    *,
    user_id: str,
    waba_id: str,
    phone_number_id: str,
    access_token: str,
    app_secret: str,
    webhook_verify_token: str | None,
    phone: dict,
) -> WhatsAppConnection:
    repo = WhatsAppConnectionRepository(session)
    connection = await repo.get()
    if connection is None:
        connection = WhatsAppConnection(
            waba_id=waba_id,
            phone_number_id=phone_number_id,
            access_token=access_token,
            app_secret=app_secret,
            webhook_verify_token="",
        )

    replaced = connection.phone_number_id
    connection.waba_id = waba_id
    connection.phone_number_id = phone_number_id
    connection.access_token = access_token
    connection.app_secret = app_secret
    # Kept across reconnects unless the user supplies one: it is already
    # pasted into the Meta dashboard, and rotating it silently breaks that.
    connection.webhook_verify_token = (
        webhook_verify_token
        or connection.webhook_verify_token
        or secrets.token_urlsafe(24)
    )
    connection.display_phone_number = phone.get("display_phone_number")
    connection.verified_name = phone.get("verified_name")
    connection.connected_by = user_id
    connection.updated_at = utcnow()

    if replaced and replaced != phone_number_id:
        await account_disconnected(session, replaced)
    connection = await repo.save(connection)
    await account_connected(session, connection)
    await session.commit()
    await session.refresh(connection)  # the commit above expired it
    apply_to_settings(connection)
    return connection


async def delete_connection(session: AsyncSession) -> None:
    repo = WhatsAppConnectionRepository(session)
    connection = await repo.get()
    if connection is not None:
        await account_disconnected(session, connection.phone_number_id)
        await repo.delete(connection)
    apply_to_settings(None)


async def account_connected(session: AsyncSession, connection: WhatsAppConnection) -> None:
    """The number's inbox account, which outlives the connection. Uncommitted."""
    from app.repositories.channels import ChannelRepository  # it imports the plugins' models
    await ChannelRepository(session).whatsapp(
        connection.waba_id, connection.phone_number_id, status="active", connected_by=connection.connected_by,
        name=connection.display_phone_number)


async def account_disconnected(session: AsyncSession, phone_number_id: str) -> None:
    from app.repositories.channels import ChannelRepository
    await ChannelRepository(session).disconnected("whatsapp", [phone_number_id])


def token_hint(token: str) -> str:
    return f"…{token[-4:]}" if len(token) > 4 else "…"


def public(connection: WhatsAppConnection, *, webhook_url: str) -> dict:
    """What the API returns. The access token and app secret never leave."""
    return {
        "connected": True,
        "source": "environment" if connection.id is None else "database",
        "waba_id": connection.waba_id,
        "phone_number_id": connection.phone_number_id,
        "display_phone_number": connection.display_phone_number,
        "verified_name": connection.verified_name,
        "token_hint": token_hint(connection.access_token),
        "connected_at": _iso(connection.updated_at),
        "webhook_url": webhook_url,
        "webhook_verify_token": connection.webhook_verify_token,
    }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


async def connected_numbers(session: AsyncSession) -> set[str]:
    """Every connected phone_number_id."""
    stored = [] if uses_environment() else await WhatsAppConnectionRepository(session).numbers()
    return set(stored or [settings.meta_phone_number_id]) - {""}


async def active_scope(
    session: AsyncSession, *, waba_id: str | None = None, phone_number_id: str | None = None
) -> tuple[str, str, WhatsAppConnection | None]:
    """(waba_id, phone_number_id, connection) to work on, see resolve. Reads the authoritative
    row on each access; another API process may have changed it."""
    connection = await resolve(session, waba_id=waba_id, phone_number_id=phone_number_id)
    if connection is None:
        return "", "", None
    return connection.waba_id, connection.phone_number_id, connection


async def active_waba_id(session: AsyncSession) -> str | None:
    waba_id, _, _ = await active_scope(session)
    return waba_id or None
