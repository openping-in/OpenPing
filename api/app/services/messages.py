import httpx

from app.core.coordinator import sender_turn
from app.utils.pacing import pace
from app.core import whatsapp_client as whatsapp


class SenderBusy(Exception):
    """Another process holds the number's sender turn."""


class MessageService:
    """Sends WhatsApp messages. Broadcasts, inbox replies and flows go through here.

    Calls whatsapp.<fn> at call time, so tests that patch the client still apply."""

    async def send_template(self, **kwargs) -> dict:
        """See whatsapp.client.send_template_message for the arguments."""
        return await whatsapp.send_template_message(**kwargs)

    async def send(self, payload: dict, *, phone_number_id: str, client: httpx.AsyncClient | None = None,
                   access_token: str | None = None) -> dict:
        """Any Cloud API message body (text, media, reaction, template)."""
        return await whatsapp.send_message(payload, phone_number_id=phone_number_id, client=client,
                                           access_token=access_token)

    async def send_template_now(self, phone_number_id: str, *, prepare=None, **kwargs) -> dict:
        """One template, right now: takes the number's sender turn (SenderBusy if it's held) and
        waits for its pace. `prepare` is awaited once the turn is held, so never for a busy
        sender; it returns the callback data to send with."""
        async with sender_turn(phone_number_id) as held:
            if not held:
                raise SenderBusy(phone_number_id)
            if prepare is not None:
                kwargs["callback_data"] = await prepare()
            speed = await pace(phone_number_id)
            await speed.limiter.acquire()
            return await self.send_template(**kwargs)


def get_message_service() -> MessageService:
    return MessageService()
