"""How a separate package extends OpenPing without changing it. This file is the whole contract:
OpenPing calls what a plugin sets here and nothing else, so everything else can change freely.

A plugin is an installed package with an entry point:

    [project.entry-points."openping.plugins"]
    acme = "acme.plugin:plugin"

naming an object with these, each optional:

    env_keys: set[str]       names it reads from .env itself; Settings refuses other unknown ones
    setup() -> None          set hooks, add node types and models; runs in the API and the flow worker
    setup_app(app) -> None   add routers and middleware; runs in the API only, after OpenPing's own

Besides the hooks below, setup may add to these: utils.node_catalog.NODE_CATALOG (step types),
middlewares.auth.PUBLIC_PATHS (routes without sign-in), core.token_scopes.add (routes API tokens may
call), and columns with add_column. A plugin's own tables join SQLModel.metadata when setup imports them.

env_keys is read while Settings is being built, so the plugin's module must not import app.* at the
top: import inside setup and setup_app.
"""

from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from functools import cache
from importlib.metadata import entry_points
from typing import Any

from pydantic.fields import FieldInfo


@dataclass(slots=True)
class OutgoingMessage:
    """A message about to go to Meta, for before_send and send_failed."""

    to: str  # digits, or a business-scoped user ID
    kind: str  # Meta's message type: "template", "text", "image", ...
    phone_number_id: str
    waba_id: str
    template: tuple[str, str] | None = None  # (name, language)
    # Meta returns it on each of the message's statuses. before_send may set it when there is none, or add
    # a fifth part to an inbox message's ("inbox:v1:<conversation>:<message>"); a broadcast's
    # ("<broadcast>:<contact>") must stay as it is.
    callback_data: str | None = None
    state: Any = None  # the plugin's own, carried from before_send to send_failed


# The one organization of an install without tenants.
DEFAULT_ORG = "00000000-0000-0000-0000-000000000001"


async def _default_org(session, waba_id: str) -> str:
    return DEFAULT_ORG


# Slots, so setting a hook that doesn't exist (a typo, or one a new version removed) stops startup.
# ponytail: one plugin per hook; chain them if a second plugin ever needs the same one.
@dataclass(slots=True)
class Hooks:
    # -- Tenants
    # True when the plugin filters every query by tenant itself: rows are then not also limited to
    # the user who made them.
    tenant_scoped: bool = False
    # (session, waba_id) -> a context in which queries see only that WABA's tenant. For work that no
    # request scopes, like an inbound message starting flows.
    waba_scope: Callable[[Any, str], Awaitable[AbstractContextManager]] | None = None
    # (session, org_id) -> the same for an organization, for an Instagram event starting flows. Nothing is
    # seen when the organization may not use Instagram.
    instagram_scope: Callable[[Any, str], Awaitable[AbstractContextManager]] | None = None

    # The organization a request works in, and the one that owns a WABA (for webhooks and workers, which no
    # request scopes). Contacts and channel accounts belong to an organization; without tenants there is one.
    current_org: Callable[[], str] = lambda: DEFAULT_ORG
    org_of_waba: Callable[[Any, str], Awaitable[str]] = _default_org

    # (session) -> whether the caller's organization may connect Instagram, on top of INSTAGRAM_ENABLED.
    instagram_allowed: Callable[[Any], Awaitable[bool]] | None = None

    # (request, session) -> the webhook URL to paste into Meta for Instagram, when it isn't PUBLIC_API_URL's.
    instagram_webhook_url: Callable[[Any, Any], Awaitable[str]] | None = None

    # -- WhatsApp connection
    # Whether this task may use the environment's (or development's startup) WABA.
    may_use_environment: Callable[[str], bool] = lambda waba_id: True
    # The phone_number_id to work on when the caller names none; the first number if None or gone.
    preferred_number: Callable[[], str | None] = lambda: None
    # (message) before every message to Meta, from any path. Raise whatsapp_client.NotSent to stop it.
    before_send: Callable[[OutgoingMessage], Awaitable[None]] | None = None
    # (message, error) when a message before_send let through got no acceptance from Meta. With
    # error.maybe_sent it may still arrive. Must not raise.
    send_failed: Callable[[OutgoingMessage, Exception], Awaitable[None]] | None = None

    # -- Contacts and uploads
    # (session, query, params, sort, order) -> (query, order_by or None). Narrows and sorts the
    # contacts list by the request's other query params.
    refine_contacts: Callable[..., Awaitable[tuple]] | None = None
    # (request, headers) -> dict merged into every batch job of the upload. Raises HTTPException to
    # refuse the upload.
    upload_job: Callable[..., Awaitable[dict]] | None = None
    # (job, number, rows, ids) once a batch's contacts are saved, with the job as queued, its valid
    # rows and their contact IDs by phone digits. May run again for the same batch.
    upload_batch_saved: Callable[..., Awaitable[None]] | None = None

    # -- Broadcasts
    # (service, owner_id, body) -> (upload, {contact_id: fields}, extra Broadcast columns), or None
    # to use the body's own audience. Add the upload uncommitted; its audience is stored for you.
    broadcast_audience: Callable[..., Awaitable[tuple | None]] | None = None
    # (session, broadcast, template, phones) -> why it can't send, or None. As a broadcast is created (in
    # its transaction) and each time its sending starts or resumes. `phones()` pages through the phone
    # digits still to send to.
    broadcast_ready: Callable[..., Awaitable[str | None]] | None = None
    # (broadcast, [(phone, status)]) after each chunk: ACCEPTED, UNKNOWN, FAILED or SKIPPED; None will be
    # tried again. A chunk cut off by a crash may never be reported.
    broadcast_chunk_sent: Callable[..., Awaitable[None]] | None = None
    # (broadcast_id) once a broadcast completed, failed or was cancelled. May run more than once, and a
    # failed one can be resumed, which calls broadcast_ready again.
    broadcast_ended: Callable[[str], Awaitable[None]] | None = None
    # (session, [(waba_id, phone_number_id, status)]) once a batch of webhooks' events are stored.
    statuses_stored: Callable[..., Awaitable[None]] | None = None

    # -- Moving to one contact per organization (migrations/versions/0002): runs once per database
    # A query for (waba_id, org_id) rows: who owns each WABA. None: DEFAULT_ORG owns them all.
    waba_owners: str | None = None
    # SQL that moves the plugin's rows from merged contacts, listed in contact_merges (merged_id, kept_id),
    # to the ones kept. Also runs when someone's Instagram and WhatsApp contacts turn out to be one person.
    contacts_merged: list[str] = field(default_factory=list)

    # -- Storage
    # SQL run at the end of init_db, after OpenPing's own revisions, on every start: use IF NOT EXISTS.
    migrations: list[str] = field(default_factory=list)
    # ClickHouse statements run at the end of init_clickhouse, on every start.
    clickhouse_schema: list[str] = field(default_factory=list)

    # -- Flow worker. Node types are added to utils.node_catalog.NODE_CATALOG, with their own `run`.
    flow_activities: list[Callable] = field(default_factory=list)
    flow_workflows: list[type] = field(default_factory=list)
    # (temporal client, task queue) as the worker starts.
    worker_started: Callable[..., Awaitable[None]] | None = None

    def owns(self, owner, user_id: str):
        """Whether the user may see a row. `owner` is the row's owner, or the column for a query."""
        return True if self.tenant_scoped else owner == user_id


hooks = Hooks()


@cache
def plugins() -> tuple:
    return tuple(entry.load() for entry in entry_points(group="openping.plugins"))


def env_keys() -> set[str]:
    return {key.lower() for plugin in plugins() for key in getattr(plugin, "env_keys", ())}


@cache
def setup() -> None:
    """Once per process, before anything uses the models or hooks."""
    for plugin in plugins():
        if hasattr(plugin, "setup"):
            plugin.setup()


def setup_app(app) -> None:
    for plugin in plugins():
        if hasattr(plugin, "setup_app"):
            plugin.setup_app(app)


def add_column(model: type, name: str, annotation: Any, column) -> None:
    """A plugin's own nullable column on one of OpenPing's tables, used like any other field:
    `add_column(User, "level", int | None, Column(Integer))`, then `user.level`. Existing databases
    need it in hooks.migrations."""
    setattr(model, name, column)
    model.__annotations__[name] = annotation
    model.__pydantic_fields__[name] = FieldInfo.from_annotated_attribute(annotation, None)
    model.model_rebuild(force=True)
