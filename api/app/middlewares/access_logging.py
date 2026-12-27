"""Keep credentials, public file links, and what GET /send sends to whom, out of Uvicorn's request logs."""

import logging
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.utils.public_files import PREFIX


class RedactQuerySecrets(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # Uvicorn's access record is (client, method, path, version, status).
        if not isinstance(record.args, tuple) or len(record.args) != 5:
            return True
        path = record.args[2]
        if not isinstance(path, str):
            return True
        if PREFIX in path:
            # The asset stays, for tracing; its signature opens the file.
            path = re.sub(rf"({re.escape(PREFIX)}[^/?]*).*", r"\1/REDACTED", path)
            record.args = (*record.args[:2], path, *record.args[3:])
        if "?" not in path:
            return True
        parts = urlsplit(path)
        if parts.path.startswith("/send"):
            record.args = (*record.args[:2], f"{parts.path}?REDACTED", *record.args[3:])
            return True
        parameters = parse_qsl(parts.query, keep_blank_values=True)
        sensitive = {"hub.verify_token", "hub_verify_token", "access_token", "token"}
        if any(key.lower() in sensitive for key, _ in parameters):
            query = urlencode([
                (key, "REDACTED" if key.lower() in sensitive else value)
                for key, value in parameters
            ])
            clean = urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))
            record.args = (*record.args[:2], clean, *record.args[3:])
        return True
