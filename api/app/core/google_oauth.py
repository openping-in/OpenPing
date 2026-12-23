"""Google sign-in for connectors: the consent URL, trading its code for tokens, and revoking them."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
import jwt

from app.core.settings import settings

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
# Only files the person picks for us. Google rates it non-sensitive, so it needs no security review.
DRIVE_FILE = "https://www.googleapis.com/auth/drive.file"


class GoogleOAuthError(Exception):
    """Safe to log: never carries a code, a token or the client secret."""


@dataclass(frozen=True)
class GoogleTokens:
    account_id: str
    email: str
    access_token: str
    refresh_token: str
    expires_at: datetime
    scopes: str


def authorize_url(scope: str, state: str) -> str:
    return f"{AUTHORIZE_URL}?" + urlencode({
        "client_id": settings.google_client_id,
        "redirect_uri": settings.resolved_google_redirect_uri,
        "response_type": "code",
        "scope": f"openid email {scope}",
        "state": state,
        # Google sends a refresh token only with offline access, and again only after a new consent.
        "access_type": "offline",
        "prompt": "consent select_account",
    })


async def _post(url: str, data: dict) -> httpx.Response:
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            return await client.post(url, data=data)
    except httpx.HTTPError as error:
        raise GoogleOAuthError(f"could not reach Google ({type(error).__name__})") from error


async def exchange_code(code: str) -> GoogleTokens:
    response = await _post(TOKEN_URL, {
        "code": code,
        "client_id": settings.google_client_id,
        "client_secret": settings.google_client_secret,
        "redirect_uri": settings.resolved_google_redirect_uri,
        "grant_type": "authorization_code",
    })
    try:
        body = response.json()
        if response.status_code != 200:
            raise GoogleOAuthError(f"Google refused the code: {response.status_code} {body.get('error')}")
        # Straight from Google over TLS, so its signature needs no check.
        account = jwt.decode(body["id_token"], options={"verify_signature": False})
        return GoogleTokens(
            account_id=account["sub"],
            email=account["email"],
            access_token=body["access_token"],
            refresh_token=body["refresh_token"],
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=int(body["expires_in"])),
            scopes=body["scope"],
        )
    except (AttributeError, KeyError, TypeError, ValueError, jwt.InvalidTokenError) as error:
        raise GoogleOAuthError(f"unexpected answer from Google ({type(error).__name__})") from error


async def revoke(token: str) -> None:
    """Ends the account's whole grant to us: every other token it gave this app stops working too."""
    response = await _post(REVOKE_URL, {"token": token})
    # 400: already revoked or expired.
    if response.status_code not in (200, 400):
        raise GoogleOAuthError(f"Google did not revoke the token: {response.status_code}")
