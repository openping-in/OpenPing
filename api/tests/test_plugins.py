"""The plugin contract (app/plugins.py): a plugin's env keys, node type, workflow step, routes,
middleware and column all work without a change to OpenPing. Offline: Temporal's test server."""

import asyncio
import json
import sys
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import Column, Integer
from sqlmodel import select
from temporalio import activity, workflow
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from app import plugins

failures: list[str] = []
stamped: list[tuple] = []


def check(label: str, ok: bool, detail=None) -> None:
    print(("PASS " if ok else "FAIL ") + label + ("" if ok or detail is None else f": {detail}"))
    if not ok:
        failures.append(label)


@activity.defn
async def acme_stamp(phone: str, color: str) -> bool:
    stamped.append((phone, color))
    return color == "red"


class StampProperties(BaseModel):
    color: str = "red"


async def stamp(properties: dict, data) -> str | None:
    red = await workflow.execute_activity(acme_stamp, args=[data.contact_phone, properties["color"]],
                                          start_to_close_timeout=timedelta(seconds=5))
    return "out" if red else None


class Acme:
    env_keys = {"ACME_KEY"}

    def setup(self):
        from app.models.users import User
        from app.utils.node_catalog import NODE_CATALOG, CatalogNode

        NODE_CATALOG["acme_stamp"] = CatalogNode("action", "Stamp", StampProperties, group="acme", run=stamp)
        plugins.add_column(User, "acme_level", int | None, Column(Integer))

    def setup_app(self, app):
        from app.middlewares.auth import PUBLIC_PATHS

        PUBLIC_PATHS.add("/webhooks/acme")
        router = APIRouter()

        @router.get("/webhooks/acme")
        async def acme():
            return {"acme": True}

        app.include_router(router)

        @app.middleware("http")
        async def mark(request, call_next):
            response = await call_next(request)
            response.headers["x-acme"] = "1"
            return response


async def sending() -> None:
    """before_send sees every message and may stop it or set its callback data; send_failed hears of a refusal."""
    from app.core import whatsapp_client as whatsapp
    went, seen, refused = [], [], []

    def meta(request: httpx.Request) -> httpx.Response:
        went.append(json.loads(request.content))
        if went[-1]["to"] == "2":
            return httpx.Response(400, json={"error": {"message": "No", "code": 131026}})
        return httpx.Response(200, json={"messages": [{"id": "wamid.1"}]})

    async def before(message: plugins.OutgoingMessage) -> None:
        seen.append(message)
        if message.to == "3":
            raise whatsapp.NotSent(400, {"error": {"code": 1, "message": "Not today"}}, retryable=False)
        message.callback_data, message.state = message.callback_data or "acme:1", "kept"

    async def failed(message: plugins.OutgoingMessage, error: Exception) -> None:
        refused.append((message.to, message.state, error.maybe_sent))

    async def sent(action) -> bool:
        try:
            await action
            return True
        except whatsapp.MetaApiError:
            return False

    text = {"messaging_product": "whatsapp", "type": "text", "text": {"body": "x"}}
    with patch.object(plugins.hooks, "before_send", before), patch.object(plugins.hooks, "send_failed", failed):
        async with httpx.AsyncClient(transport=httpx.MockTransport(meta)) as http:
            client = whatsapp._Client("t", client=http, waba_id="9", phone_number_id="8")
            await client.send_template_message(to="1", name="hello", language="en", phone_number_id="7")
            check("before_send gets a template message's number, account and template", seen[-1].kind == "template" and seen[-1].template == ("hello", "en")
                  and (seen[-1].phone_number_id, seen[-1].waba_id) == ("7", "9"), seen[-1])
            check("the callback data it sets goes to Meta", went[-1].get("biz_opaque_callback_data") == "acme:1", went[-1])
            payload = {**text, "to": "1", "biz_opaque_callback_data": "mine"}
            await client.send_message(payload)
            check("callback data a sender set stays", went[-1]["biz_opaque_callback_data"] == "mine" and seen[-1].phone_number_id == "8", went[-1])
            check("a message Meta refuses reaches send_failed, with before_send's state",
                  not await sent(client.send_message({**text, "to": "2"})) and refused == [("2", "kept", False)], refused)
            before_stop = len(went)
            check("a message before_send stops never leaves, and isn't a send_failed",
                  not await sent(client.send_message({**text, "to": "3"})) and len(went) == before_stop and len(refused) == 1)


async def main() -> int:
    entry = SimpleNamespace(load=lambda: Acme())
    with patch.object(plugins, "entry_points", lambda group: [entry] if group == "openping.plugins" else []):
        check("a plugin's env key is accepted", "acme_key" in plugins.env_keys())
        from app import main as api

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url="http://tests") as client:
        response = await client.get("/webhooks/acme")
        check("its route answers", response.status_code == 200 and response.json() == {"acme": True}, response.text)
        response = await client.get("/broadcasts")
        check("OpenPing's own routes still answer, through its middleware",
              response.status_code == 401 and response.headers.get("x-acme") == "1", response.status_code)

    from app.models.users import User
    user = User(email="a@tests.local", acme_level=3)
    check("its column is set in the constructor", user.acme_level == 3)
    user.acme_level += 1
    check("and like any attribute", user.acme_level == 4 and "acme_level" in User.__table__.c)
    check("and is in what the API returns", user.model_dump().get("acme_level") == 4)
    check("and works in a query", "users.acme_level" in str(select(User).where(User.acme_level > 1)))
    try:
        User(email="a@tests.local").acme_typo = 1
        check("a column nobody added is still refused", False)
    except ValueError:
        check("a column nobody added is still refused", True)

    try:
        plugins.hooks.no_such_hook = 1
        check("setting a hook that doesn't exist fails", False)
    except AttributeError:
        check("setting a hook that doesn't exist fails", True)
    check("without a plugin's tenants, a row is its owner's", plugins.Hooks().owns(1, 1) and not plugins.Hooks().owns(1, 2))
    check("with them, the plugin has filtered already", replace(plugins.Hooks(), tenant_scoped=True).owns(1, 2) is True)

    from app.temporal.workflows.flow_workflow import FlowWorkflow, FlowWorkflowInput
    from app.temporal.activities.trigger_nodes.keyword_trigger import keyword_trigger

    def graph(first: str) -> dict:
        return {"nodes": [{"id": "t", "type": "keyword_trigger", "properties": {"keywords": ["hi"]}},
                          {"id": "a", "type": "acme_stamp", "properties": {"color": first}},
                          {"id": "b", "type": "acme_stamp", "properties": {}}],
                "edges": [{"source": "t", "source_port": "out", "target": "a"},
                          {"source": "a", "source_port": "out", "target": "b"}]}

    async with await WorkflowEnvironment.start_time_skipping() as env:
        async with Worker(env.client, task_queue="acme", workflows=[FlowWorkflow], activities=[keyword_trigger, acme_stamp]):
            for color in ("red", "blue"):
                await asyncio.wait_for(env.client.execute_workflow(
                    FlowWorkflow.run,
                    FlowWorkflowInput(graph=graph(color), contact_phone=color, message="hi", source="text", phone_number_id="1"),
                    id=f"flow-{uuid4()}", task_queue="acme"), timeout=30)
    check("its flow step runs, and the port it returns decides what follows",
          stamped == [("red", "red"), ("red", "red"), ("blue", "blue")], stamped)

    await sending()

    print(f"\n{len(failures)} failed" if failures else "\nall checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
