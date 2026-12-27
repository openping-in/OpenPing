"""Links that let Meta download one private attachment without signing in. Instagram takes a file only as a
URL. Each link names one file, is signed, and expires."""

import hashlib
import hmac
import re
import time

from app.core.settings import settings

PREFIX = "/public/inbox-media/"
# Meta downloads a file while it answers the send.
FILE_FOR = 60 * 60
# Cards keep the picture's link, and Meta doesn't say how long it reads it for.
CARD_FOR = 30 * 24 * 60 * 60


def _sign(asset_id: str, expires: int) -> str:
    return hmac.new(settings.jwt_secret_key.encode(), f"inbox-media:{asset_id}:{expires}".encode(), hashlib.sha256).hexdigest()


def link(asset_id: str, filename: str, valid_for: int = FILE_FOR) -> str:
    expires = int(time.time()) + valid_for
    # The customer sees a document's name from its URL. Meta takes ASCII names only.
    stem, dot, suffix = filename.rpartition(".")
    stem, suffix = (re.sub(r"[^A-Za-z0-9_-]+", "_", part).strip("_") for part in ((stem, suffix) if dot else (suffix, "")))
    name = (stem or "file") + (f".{suffix}" if suffix else "")
    return f"{settings.public_api_url.rstrip('/')}{PREFIX}{asset_id}/{expires}/{_sign(asset_id, expires)}/{name}"


def valid(asset_id: str, expires: int, signature: str) -> bool:
    return expires > time.time() and hmac.compare_digest(_sign(asset_id, expires).encode(), signature.encode())
