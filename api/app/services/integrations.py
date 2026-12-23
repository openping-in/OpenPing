import logging
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import google_oauth
from app.core.db import get_session
from app.core.settings import settings
from app.models.integrations import IntegrationConnection
from app.repositories.integrations import IntegrationRepository

logger = logging.getLogger(__name__)

# What each connector asks Google for. A new Google connector is a new line here.
CONNECTORS = {"google_sheets": google_oauth.DRIVE_FILE}

_STATE_PURPOSE = "google-connect"
_STATE_LIFETIME = timedelta(minutes=10)


def _public(connection: IntegrationConnection) -> dict:
    # List fields explicitly: the row also holds the tokens.
    return {
        "id": connection.id,
        "connector": connection.connector,
        "account_email": connection.account_email,
        "created_at": connection.created_at,
    }


class IntegrationService:
    def __init__(self, repo: IntegrationRepository):
        self.repo = repo

    async def overview(self) -> dict:
        return {
            "configured": list(CONNECTORS) if settings.google_configured else [],
            "connections": [_public(connection) for connection in await self.repo.list()],
        }

    def connect_url(self, connector: str, session_id: str) -> str:
        if connector not in CONNECTORS:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown connector")
        if not settings.google_configured:
            raise HTTPException(status.HTTP_409_CONFLICT, "Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET, then restart the API.")
        # Comes back through the browser, so it is signed and tied to this login: nobody else's
        # Google account can be slipped into this workspace with a crafted link.
        state = jwt.encode(
            {"purpose": _STATE_PURPOSE, "connector": connector, "sid": session_id,
             "exp": datetime.now(timezone.utc) + _STATE_LIFETIME},
            settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
        return google_oauth.authorize_url(CONNECTORS[connector], state)

    async def finish(self, *, code: str | None, state: str | None, error: str | None, user_id: str, session_id: str) -> str:
        """Saves the connection Google sent the browser back with. Returns a word for the page to
        explain: connected, denied, expired, missing_access or failed."""
        try:
            claims = jwt.decode(state or "", settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
        except jwt.InvalidTokenError:
            return "expired"
        connector = claims.get("connector")
        if claims.get("purpose") != _STATE_PURPOSE or claims.get("sid") != session_id or connector not in CONNECTORS:
            return "expired"
        if error or not code:
            return "denied" if error == "access_denied" else "failed"

        try:
            tokens = await google_oauth.exchange_code(code)
        except google_oauth.GoogleOAuthError as problem:
            logger.warning("Google connection not saved: %s", problem)
            return "failed"
        # Google lets people untick a permission and still continue.
        if CONNECTORS[connector] not in tokens.scopes.split():
            return "missing_access"
        await self.repo.add(IntegrationConnection(
            connector=connector, account_id=tokens.account_id, account_email=tokens.email,
            access_token=tokens.access_token, refresh_token=tokens.refresh_token,
            expires_at=tokens.expires_at, scopes=tokens.scopes, connected_by=user_id))
        return "connected"

    async def disconnect(self, connection_id: str) -> None:
        connection = await self.repo.get(connection_id)
        if connection is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Connection not found")
        account_id, token = connection.account_id, connection.refresh_token
        await self.repo.delete(connection)
        # Revoking would also break this account's other connections.
        if await self.repo.account_in_use(account_id):
            return
        try:
            await google_oauth.revoke(token)
        except google_oauth.GoogleOAuthError as problem:
            logger.warning("Disconnected, but the access at Google may remain: %s", problem)


def get_integration_service(session: AsyncSession = Depends(get_session)) -> IntegrationService:
    return IntegrationService(IntegrationRepository(session))
