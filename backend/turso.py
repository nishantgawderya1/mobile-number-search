"""Server-side Turso access for the Vercel deployment."""

import hashlib
import logging
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

import httpx

from .catalog import SCHEMA_VERSION
from .holds import HOLD_MS, HoldResponse, UnavailableNumber, UnknownNumber
from .search import SearchIndex

logger = logging.getLogger(__name__)

CLAIM = """
INSERT INTO holds (number_id, owner, request_key, expires_ms)
SELECT id, ?, ?, CAST(unixepoch('subsec') * 1000 AS INTEGER) + ?
FROM inventory WHERE id = ? AND available = 1
ON CONFLICT (number_id) DO UPDATE SET
    owner = excluded.owner,
    request_key = excluded.request_key,
    expires_ms = CASE
        WHEN holds.expires_ms <= excluded.expires_ms - ? THEN excluded.expires_ms
        ELSE holds.expires_ms
    END
WHERE holds.expires_ms <= excluded.expires_ms - ?
    OR (holds.owner = excluded.owner AND holds.request_key = excluded.request_key)
RETURNING (SELECT number FROM inventory WHERE id = holds.number_id), expires_ms
"""


class BackendUnavailable(Exception):
    """Turso could not serve the request."""


class Rows(list):
    @property
    def get(self):
        if not self:
            return None
        row = self[0]
        return row[0] if len(row) == 1 else row


def statement(sql, args=()):
    return {"type": "execute", "stmt": {
        "sql": sql,
        "want_rows": True,
        "args": [
            {"type": "integer", "value": str(arg)} if isinstance(arg, int)
            else {"type": "text", "value": arg}
            for arg in args
        ],
    }}


def decode(value):
    kind = value["type"]
    if kind == "null":
        return None
    if kind == "integer":
        return int(value["value"])
    if kind == "text":
        return value["value"]
    raise ValueError("Unexpected Turso result type")


def endpoint(url):
    parsed = urlsplit(url.replace("libsql://", "https://", 1))
    if (parsed.scheme != "https" or not parsed.hostname
            or not parsed.hostname.endswith(".turso.io") or parsed.username or parsed.password
            or parsed.query or parsed.fragment):
        raise ValueError("Expected a Turso HTTPS database URL")
    return url.rstrip("/").replace("libsql://", "https://", 1) + "/v2/pipeline"


class TursoClient:
    def __init__(self, url, token):
        self.endpoint = endpoint(url)
        self.http = httpx.Client(
            headers={"Authorization": f"Bearer {token}"},
            timeout=httpx.Timeout(8.0, connect=3.0), follow_redirects=False,
        )

    def close(self):
        self.http.close()

    def send(self, url, baton, requests):
        try:
            reply = self.http.post(url, json={"baton": baton, "requests": requests})
            reply.raise_for_status()
            payload = reply.json()
            if len(payload["results"]) != len(requests):
                raise ValueError("Unexpected result count")
            return payload
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            logger.warning("Turso request failed (%s)", type(error).__name__)
            raise BackendUnavailable from error

    @staticmethod
    def rows(result):
        try:
            if result["type"] == "error":
                logger.warning("Turso SQL failed (%s)", result["error"].get("code", "unknown"))
                raise BackendUnavailable
            return Rows(tuple(decode(value) for value in row)
                        for row in result["response"]["result"]["rows"])
        except (ValueError, KeyError, TypeError) as error:
            raise BackendUnavailable from error

    def execute(self, sql, args=()):
        payload = self.send(self.endpoint, None, [statement(sql, args), {"type": "close"}])
        return self.rows(payload["results"][0])


class TursoRead:
    def __init__(self, client):
        self.client = client
        self.url = client.endpoint
        self.baton = None

    def execute(self, sql, args=()):
        requests = []
        if self.baton is None:
            requests.append(statement("BEGIN"))
        requests.append(statement(sql, args))
        payload = self.client.send(self.url, self.baton, requests)
        self.baton = payload.get("baton")
        if not self.baton:
            raise BackendUnavailable
        if payload.get("base_url"):
            self.url = endpoint(payload["base_url"])
        for result in payload["results"][:-1]:
            self.client.rows(result)
        return self.client.rows(payload["results"][-1])

    def close(self):
        if self.baton:
            try:
                self.client.send(self.url, self.baton, [{"type": "close"}])
            except BackendUnavailable:
                # Closing a read snapshot cannot change the already computed page.
                logger.warning("Turso read stream will expire on the server")


class TursoCatalog(SearchIndex):
    def __init__(self, index: Path, url, token):
        self.load_catalog(index, "SELECT last_id FROM inventory_info")
        self.client = TursoClient(url, token)
        self.checked = False
        self.check_lock = Lock()

    def close(self):
        self.client.close()

    def verify(self):
        values = self.client.execute("""
            SELECT version, generation, (SELECT MAX(id) FROM inventory)
            FROM catalog
        """).get
        if values != (SCHEMA_VERSION, self.generation, self.last_id):
            logger.error("Turso inventory and deployed index do not match")
            raise BackendUnavailable

    def ensure_verified(self):
        if not self.checked:
            with self.check_lock:
                if not self.checked:
                    self.verify()
                    self.checked = True

    @contextmanager
    def read_connection(self):
        self.ensure_verified()
        reader = TursoRead(self.client)
        try:
            yield reader
        finally:
            reader.close()

    def hold(self, number_id, session_token, request_key):
        self.ensure_verified()
        owner = hashlib.sha256(session_token.encode("ascii")).hexdigest()
        claimed = self.client.execute(
            CLAIM, (owner, request_key, HOLD_MS, number_id, HOLD_MS, HOLD_MS)
        ).get
        if claimed is None:
            if self.client.execute("SELECT id FROM inventory WHERE id = ?", (number_id,)).get is None:
                raise UnknownNumber
            raise UnavailableNumber
        number, expiry = claimed
        return HoldResponse(id=number_id, number=number,
                            expires_at=datetime.fromtimestamp(expiry / 1000, timezone.utc))
