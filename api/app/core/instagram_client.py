"""Instagram's messaging API with Instagram Login (graph.instagram.com). There is no Instagram SDK
yet, so only the calls the inbox makes are here."""

import httpx

HOST = "https://graph.instagram.com"
VERSION = "v27.0"
# Meta's own pages disagree on what these are called, so the fullest set it accepts is used.
FIELDS = ("messages,messaging_postbacks,messaging_seen,message_reactions,message_echoes",
          "messages,messaging_postbacks,messaging_seen,message_reactions",
          "messages,messaging_postbacks,messaging_seen,messaging_reactions", "messages")
# Where Meta serves received files from. Nothing else is ever fetched: the link comes in a webhook.
MEDIA_HOSTS = ("cdninstagram.com", "fbcdn.net", "fbsbx.com")


class InstagramError(Exception):
    """Meta refused the call, or never answered it (status None)."""

    def __init__(self, message: str, *, status: int | None = None, code: int | None = None, payload: dict | None = None):
        super().__init__(message)
        self.message, self.status, self.code, self.payload = message, status, code, payload or {}

    @property
    def refused(self) -> bool:
        """Meta answered no, so nothing was sent. Otherwise it may have been."""
        return self.status is not None and 400 <= self.status < 500 and self.status != 408

    @property
    def token_dead(self) -> bool:
        return self.code == 190


async def _call(method: str, path: str, token: str, *, client: httpx.AsyncClient | None = None, timeout: float = 20, **options) -> dict:
    async def go(http: httpx.AsyncClient) -> dict:
        try:
            # In the header, never the URL: httpx logs URLs.
            response = await http.request(method, f"{HOST}/{path}", headers={"Authorization": f"Bearer {token}"}, timeout=timeout, **options)
        except httpx.HTTPError as error:
            raise InstagramError("Instagram didn't answer") from error
        try:
            body = response.json()
        except ValueError:
            body = {}
        body = body if isinstance(body, dict) else {}
        if response.status_code >= 400:
            error = body.get("error") if isinstance(body.get("error"), dict) else {}
            raise InstagramError(error.get("error_user_msg") or error.get("message") or f"Instagram answered {response.status_code}",
                                 status=response.status_code, code=error.get("code"), payload=body)
        return body
    if client is not None:
        return await go(client)
    async with httpx.AsyncClient() as own:
        return await go(own)


async def me(token: str) -> dict:
    """{user_id, username}: user_id is what webhooks name the account by."""
    return await _call("GET", f"{VERSION}/me", token, params={"fields": "user_id,username"})


async def subscribe(token: str, account_id: str) -> None:
    for fields in FIELDS:
        try:
            await _call("POST", f"{VERSION}/{account_id}/subscribed_apps", token, params={"subscribed_fields": fields})
            return
        except InstagramError as error:
            if error.status != 400 or error.token_dead or fields == FIELDS[-1]:
                raise


async def unsubscribe(token: str, account_id: str) -> None:
    await _call("DELETE", f"{VERSION}/{account_id}/subscribed_apps", token)


async def profile(token: str, person: str) -> dict:
    """{name, username} of someone who has written to the account."""
    return await _call("GET", f"{VERSION}/{person}", token, params={"fields": "name,username"}, timeout=5)


async def send(token: str, account_id: str, body: dict, *, client: httpx.AsyncClient | None = None) -> dict:
    return await _call("POST", f"{VERSION}/{account_id}/messages", token, client=client, json=body, timeout=30)


async def refresh(token: str) -> dict:
    """{access_token, expires_in}. Needs a token at least a day old that hasn't expired."""
    return await _call("GET", "refresh_access_token", token, params={"grant_type": "ig_refresh_token"})
