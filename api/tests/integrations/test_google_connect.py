"""Connecting Google accounts: the feature flag, the OAuth round trip, stored tokens and disconnecting.

Google is mocked at the HTTP call. Uses a real Postgres and deletes every integration connection in
it, so it only runs on a database named openping_tests_*.

    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_integrations \
      uv run python -m tests.integrations.test_google_connect

Skips with exit 0 only if the database server is unreachable.
"""

import asyncio
import sys
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
from cryptography.fernet import MultiFernet
from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.core import google_oauth, security
from app.core.db import engine, init_db
from app.core.settings import Settings, settings
from app.main import app
from tests.auth import accounts

PREFIX = "integrations"
ON = dict(enable_integration_feature=True, google_client_id="client-1", google_client_secret="google-secret",
          frontend_url="https://app.example.com", google_redirect_uri="")


class FakeGoogle:
    """Answers the token and revoke calls, and records what was sent."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.answer, self.status, self.down = {}, 200, False
        self.sign_in("acct-1", "one@example.com")

    def sign_in(self, sub: str, email: str, *, scope=f"openid email {google_oauth.DRIVE_FILE}", drop=()):
        n = len(self.calls)
        self.answer = {"access_token": f"access-{sub}-{n}", "refresh_token": f"refresh-{sub}-{n}", "expires_in": 3599,
                       "scope": scope, "id_token": jwt.encode({"sub": sub, "email": email}, "k" * 32, algorithm="HS256")}
        for key in drop:
            del self.answer[key]

    async def __call__(self, url, data):
        self.calls.append((url, data))
        if self.down:
            raise google_oauth.GoogleOAuthError("could not reach Google (ConnectError)")
        return httpx.Response(self.status, json=self.answer if self.status == 200 else {"error": "invalid_grant"})

    def revoked(self) -> list[str]:
        return [data["token"] for url, data in self.calls if url == google_oauth.REVOKE_URL]


async def sql(statement: str):
    async with engine.begin() as conn:
        result = await conn.execute(text(statement))
        return result.all() if result.returns_rows else None


async def checks() -> None:
    owner, = await accounts.create(accounts.email("owner", PREFIX))
    transport = httpx.ASGITransport(app=app)

    def browser(cookie: str) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=transport, base_url="http://tests", cookies={settings.jwt_cookie_name: cookie})

    google = FakeGoogle()
    async with browser(await accounts.login_cookie(owner)) as client, browser(await accounts.login_cookie(owner)) as other_login, \
            httpx.AsyncClient(transport=transport, base_url="http://tests") as signed_out:

        async def begin() -> dict:
            response = await client.post("/integrations/google_sheets/connect")
            assert response.status_code == 200, response.text
            return {k: v[0] for k, v in parse_qs(urlsplit(response.json()["url"]).query).items()}

        async def back(on=client, **query) -> str:
            response = await on.get("/integrations/google/callback", params=query)
            assert response.status_code == 303, response.text
            page, _, result = response.headers["location"].partition("?google=")
            assert page == "https://app.example.com/dashboard/integrations", page
            return result

        async def connections() -> list[dict]:
            return (await client.get("/integrations")).json()["connections"]

        # Off by default, and then every route is gone.
        assert Settings(_env_file=None).enable_integration_feature is False
        with patch.multiple(settings, **(ON | {"enable_integration_feature": False})):
            assert (await client.get("/auth/me")).json()["integrations_enabled"] is False
            for method, path in (("GET", "/integrations"), ("POST", "/integrations/google_sheets/connect"),
                                 ("GET", "/integrations/google/callback?code=x"),
                                 ("DELETE", f"/integrations/connections/{owner}")):
                assert (await client.request(method, path)).status_code == 404, path

        # On without a Google client: the page works and says what is missing.
        with patch.multiple(settings, **(ON | {"google_client_secret": " "})):
            assert (await client.get("/auth/me")).json()["integrations_enabled"] is True
            assert (await client.get("/integrations")).json() == {"configured": [], "connections": []}
            assert (await client.post("/integrations/google_sheets/connect")).status_code == 409

        with patch.multiple(settings, **ON), patch.object(google_oauth, "_post", google):
            assert (await signed_out.get("/integrations")).status_code == 401
            assert (await client.get("/integrations")).json()["configured"] == ["google_sheets"]
            assert (await client.post("/integrations/dropbox/connect")).status_code == 404

            # The consent screen asks for lasting access to picked files only.
            asked = await begin()
            assert asked["scope"] == f"openid email {google_oauth.DRIVE_FILE}" and asked["access_type"] == "offline"
            assert "consent" in asked["prompt"] and asked["client_id"] == "client-1"
            assert asked["redirect_uri"] == "https://app.example.com/api/integrations/google/callback"
            assert "google-secret" not in str(asked)

            # A state that isn't ours, isn't this login's, or is a login token never reaches Google.
            forged = jwt.encode({"purpose": "google-connect"}, "x" * 32, algorithm="HS256")
            for bad in ({}, {"state": "nope"}, {"state": forged}, {"state": await accounts.login_cookie(owner)}):
                assert await back(code="c", **bad) == "expired", bad
            assert await back(other_login, code="c", state=asked["state"]) == "expired"
            with patch("app.services.integrations._STATE_LIFETIME", -timedelta(minutes=1)):
                stale = await begin()
            assert await back(code="c", state=stale["state"]) == "expired"
            assert await back(error="access_denied", state=asked["state"]) == "denied"
            assert await back(state=asked["state"]) == "failed"
            assert google.calls == [] and await connections() == []

            # Google's refusals save nothing.
            google.status = 400
            assert await back(code="c", state=asked["state"]) == "failed"
            google.status, google.down = 200, True
            assert await back(code="c", state=asked["state"]) == "failed"
            google.down = False
            google.sign_in("acct-1", "one@example.com", drop=["refresh_token"])
            assert await back(code="c", state=asked["state"]) == "failed"
            google.sign_in("acct-1", "one@example.com", scope="openid email")
            assert await back(code="c", state=asked["state"]) == "missing_access"
            assert await connections() == []

            # Connected: tokens are encrypted in the database and never in a response.
            google.sign_in("acct-1", "one@example.com")
            first_refresh = google.answer["refresh_token"]
            assert await back(code="the-code", state=(await begin())["state"]) == "connected"
            url, sent = google.calls[-1]
            assert url == google_oauth.TOKEN_URL and sent["code"] == "the-code" and sent["client_secret"] == "google-secret"
            assert sent["redirect_uri"] == asked["redirect_uri"]
            stored, = await sql("SELECT access_token, refresh_token, connected_by::text, expires_at > now() FROM integration_connections")
            assert all(map(security.is_encrypted, stored[:2])) and tuple(stored[2:]) == (owner, True), stored
            assert security.decrypt_secret(stored[1]) == first_refresh
            assert set((await connections())[0]) == {"id", "connector", "account_email", "created_at"}

            # As many as they want, the same account included.
            google.sign_in("acct-1", "one@example.com")
            assert await back(code="c", state=(await begin())["state"]) == "connected"
            google.sign_in("acct-2", "two@example.com")
            assert await back(code="c", state=(await begin())["state"]) == "connected"
            rows = await connections()
            assert [r["account_email"] for r in rows] == ["one@example.com", "one@example.com", "two@example.com"]

            # Revoking ends the account's whole grant, so only its last connection revokes.
            async def remove(row) -> int:
                return (await client.delete(f"/integrations/connections/{row['id']}")).status_code

            assert await remove(rows[0]) == 200 and google.revoked() == []
            assert await remove(rows[1]) == 200 and len(google.revoked()) == 1
            assert await remove(rows[1]) == 404
            # Google being down doesn't keep the connection.
            google.down = True
            assert await remove(rows[2]) == 200 and await connections() == []
            google.down = False

            # A changed credentials key moves these tokens too.
            google.sign_in("acct-3", "three@example.com")
            refresh = google.answer["refresh_token"]
            assert await back(code="c", state=(await begin())["state"]) == "connected"
        old, new = security._current_key, security._key("a-new-key")
        with patch.object(security, "_current_key", new), patch.object(security, "_fernet", MultiFernet([new, old])):
            await init_db()
        with patch.object(security, "_fernet", MultiFernet([new])):
            stored, = await sql("SELECT refresh_token FROM integration_connections")
            assert security.decrypt_secret(stored[0]) == refresh


async def run() -> int:
    name = make_url(settings.database_url).database or ""
    if not name.startswith("openping_tests_"):
        print(f"Refusing to run on {name!r}: use a database named openping_tests_*.")
        return 1
    try:
        await init_db()
    except OSError as error:
        print(f"SKIP: no database ({type(error).__name__}). docker compose up -d db")
        return 0
    try:
        await sql("DELETE FROM integration_connections")
        await checks()
    finally:
        await sql("DELETE FROM integration_connections")
        await accounts.remove(PREFIX)
    print("Google connections: all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
