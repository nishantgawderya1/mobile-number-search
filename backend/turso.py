"""Server-side Turso access for the Vercel deployment."""

import asyncio
import hashlib
import logging
import random
import time
from concurrent.futures import Future
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import urlsplit

import httpx
from pyroaring import FrozenBitMap

from .catalog import SCHEMA_VERSION
from .holds import HOLD_MS, HoldResponse, UnavailableNumber, UnknownNumber
from .search import EMPTY, SearchIndex, connect

logger = logging.getLogger(__name__)

CLAIM = f"""
WITH requested(number_id, owner, request_key) AS (VALUES {{values}})
INSERT INTO holds (number_id, owner, request_key, expires_ms)
SELECT i.id, r.owner, r.request_key, CAST(unixepoch('subsec') * 1000 AS INTEGER) + {HOLD_MS}
FROM requested AS r JOIN inventory AS i ON i.id = r.number_id
WHERE i.available = 1
  AND EXISTS (SELECT 1 FROM catalog WHERE version = ? AND generation = ?)
ON CONFLICT (number_id) DO UPDATE SET
    owner = excluded.owner,
    request_key = excluded.request_key,
    expires_ms = CASE
        WHEN holds.expires_ms <= excluded.expires_ms - {HOLD_MS} THEN excluded.expires_ms
        ELSE holds.expires_ms
    END
WHERE holds.expires_ms <= excluded.expires_ms - {HOLD_MS}
    OR (holds.owner = excluded.owner AND holds.request_key = excluded.request_key)
RETURNING number_id, owner, request_key,
          (SELECT number FROM inventory WHERE id = holds.number_id), expires_ms
"""


class BackendUnavailable(Exception):
    """Turso could not serve the request."""


class TursoBusy(BackendUnavailable):
    """A connection or writer slot was unavailable before the statement ran."""


class RequestBatch:
    """Collect overlapping requests within one warm function instance."""

    def __init__(self, perform):
        self.perform = perform
        self.lock = Lock()
        self.pending = []
        self.running = False

    def enqueue(self, *args):
        future = Future()
        with self.lock:
            self.pending.append((args, future))
            if not self.running:
                self.running = True
                Thread(target=self.drain, daemon=True).start()
        return future

    def submit(self, *args):
        return self.enqueue(*args).result()

    async def submit_async(self, *args):
        return await asyncio.wrap_future(self.enqueue(*args))

    def drain(self):
        while True:
            time.sleep(0.018)
            with self.lock:
                batch, self.pending = self.pending[:16], self.pending[16:]
            batch = [(args, future) for args, future in batch if future.set_running_or_notify_cancel()]
            if batch:
                arguments, futures = zip(*batch, strict=True)
                try:
                    results = self.perform(arguments)
                    if len(results) != len(futures):
                        raise BackendUnavailable
                except Exception as error:
                    for future in futures:
                        future.set_exception(error)
                else:
                    for future, result in zip(futures, results, strict=True):
                        future.set_result(result)
            with self.lock:
                if not self.pending:
                    self.running = False
                    return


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
            timeout=httpx.Timeout(8.0, connect=3.0, pool=0.75),
            limits=httpx.Limits(max_connections=12, max_keepalive_connections=12),
            follow_redirects=False, trust_env=False,
        )

    def close(self):
        self.http.close()

    def execute_once(self, queries):
        requests = [statement(sql, args) for sql, args in queries] + [{"type": "close"}]
        try:
            reply = self.http.post(self.endpoint, json={"requests": requests})
            reply.raise_for_status()
            payload = reply.json()
            if len(payload["results"]) != len(requests):
                raise ValueError("Unexpected result count")
            return [self.rows(item) for item in payload["results"][:-1]]
        except httpx.PoolTimeout as error:
            raise TursoBusy from error
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            logger.warning("Turso request failed (%s)", type(error).__name__)
            raise BackendUnavailable from error

    @staticmethod
    def rows(result):
        try:
            if result["type"] == "error":
                failure = result["error"]
                code = failure.get("code", "unknown")
                if (code in {"SQLITE_BUSY", "SQLITE_LOCKED"}
                        or "database connections limit exceeded" in failure.get("message", "").lower()):
                    raise TursoBusy
                logger.warning("Turso SQL failed (%s)", code)
                raise BackendUnavailable
            return Rows(tuple(decode(value) for value in row)
                        for row in result["response"]["result"]["rows"])
        except (ValueError, KeyError, TypeError) as error:
            raise BackendUnavailable from error

    def pipeline(self, queries):
        for delay in (0.025, 0.060, 0.120):
            try:
                return self.execute_once(queries)
            except TursoBusy:
                time.sleep(delay * random.uniform(0.8, 1.2))
        try:
            return self.execute_once(queries)
        except TursoBusy:
            logger.warning("Turso connection or writer capacity remained exhausted after retries")
            raise

    def execute(self, sql, args=()):
        return self.pipeline([(sql, args)])[0]


class BatchedRead:
    def __init__(self, perform):
        self.batch = RequestBatch(perform)

    def execute(self, sql, args=()):
        return self.batch.submit(sql, args)


class TursoCatalog(SearchIndex):
    def __init__(self, index: Path, url, token):
        started = time.perf_counter()
        self.index = connect(index)
        version, self.generation = self.index.execute("SELECT version, generation FROM catalog").get
        if version != SCHEMA_VERSION:
            self.index.close()
            raise ValueError(f"Unsupported catalog version: {version}")
        self.last_id = self.index.execute("SELECT last_id FROM inventory_info").get
        self.bitmaps = {}
        self.bitmap_lock = Lock()
        self.client = TursoClient(url, token)
        self.reader = BatchedRead(self.read_many)
        self.hold_batch = RequestBatch(self.claim_many)
        logger.info("Loaded cloud catalog metadata in %.1f ms; bitmaps loaded on demand",
                    (time.perf_counter() - started) * 1000)

    def close(self):
        self.client.close()
        self.index.close()

    def bitmap(self, key):
        cached = self.bitmaps.get(key)
        if cached is not None:
            return cached
        with self.bitmap_lock:
            if key not in self.bitmaps:
                data = self.index.execute("SELECT data FROM bitmaps WHERE name = ?", (key,)).get
                self.bitmaps[key] = FrozenBitMap.deserialize(data) if data else EMPTY
            return self.bitmaps[key]

    def verify(self):
        values = self.client.execute("""
            SELECT version, generation, (SELECT MAX(id) FROM inventory)
            FROM catalog
        """).get
        if values != (SCHEMA_VERSION, self.generation, self.last_id):
            logger.error("Turso inventory and deployed index do not match")
            raise BackendUnavailable

    def read_many(self, queries):
        identity, *pages = self.client.pipeline([
            ("SELECT version, generation FROM catalog", ()), *queries,
        ])
        if identity.get != (SCHEMA_VERSION, self.generation):
            logger.error("Turso inventory and deployed index do not match")
            raise BackendUnavailable
        return pages

    @contextmanager
    def read_connection(self):
        # Catalog bounds are immutable. Each result batch checks holds in one
        # live statement whose stream closes before the response is returned.
        yield self.reader

    def claim_many(self, attempts):
        identities = dict.fromkeys(attempts)
        values = ", ".join("(?, ?, ?)" for _ in identities)
        params = tuple(value for key in identities for value in key)
        claimed = self.client.execute(CLAIM.format(values=values),
                                      (*params, SCHEMA_VERSION, self.generation))
        matched = {(number_id, owner, request_key): (number, expiry)
                   for number_id, owner, request_key, number, expiry in claimed}
        return [matched.get(identity) for identity in attempts]

    async def hold(self, number_id, session_token, request_key):
        owner = hashlib.sha256(session_token.encode("ascii")).hexdigest()
        claimed = await self.hold_batch.submit_async(number_id, owner, request_key)
        if claimed is None:
            found = await self.reader.batch.submit_async("SELECT id FROM inventory WHERE id = ?", (number_id,))
            if found.get is None:
                raise UnknownNumber
            raise UnavailableNumber
        number, expiry = claimed
        return HoldResponse(id=number_id, number=number,
                            expires_at=datetime.fromtimestamp(expiry / 1000, timezone.utc))
