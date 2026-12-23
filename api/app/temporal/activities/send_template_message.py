from dataclasses import dataclass, field

from sqlmodel.ext.asyncio.session import AsyncSession
from temporalio import activity

from app.core.db import engine
from app.core import whatsapp_client as whatsapp
from app.core.whatsapp_connection import resolve


# No access token here: activity inputs are stored in plain text in Temporal's history and UI.
@dataclass
class SendTemplateMessageInput:
    phone_number_id: str
    to: str
    template_name: str
    language_code: str
    components: list[dict] = field(default_factory=list)
    # Unused: the connected Graph version applies. Kept so older runs' stored inputs still load.
    graph_version: str = "v21.0"


@activity.defn
async def send_template_message(data: SendTemplateMessageInput) -> dict:
    async with AsyncSession(engine) as session:
        connection = await resolve(session, phone_number_id=data.phone_number_id)
    return await whatsapp.connect(connection.access_token if connection else None, timeout=15.0).send_template_message(
        to=data.to, name=data.template_name, language=data.language_code,
        components=data.components, phone_number_id=data.phone_number_id)
