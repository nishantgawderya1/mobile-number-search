"""Transaction boundary for five-minute holds."""

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

import apsw

from pydantic import BaseModel

from .catalog import HOLD_EXPIRATION_INDEX
from .search import connect, now_ms

HOLD_MS = 300_000


class UnknownNumber(LookupError):
    pass


class UnavailableNumber(ValueError):
    pass


class HoldResponse(BaseModel):
    id: int
    number: str
    expires_at: datetime


class HoldStore:
    def __init__(self, database: Path):
        self.connection = connect(database, write=True)
        try:
            self.connection.execute(HOLD_EXPIRATION_INDEX)
        except BaseException:
            self.connection.close()
            raise
        self.lock = Lock()

    def close(self):
        self.connection.close()

    def hold(self, number_id: int, session_token: str, request_key: str):
        if not self.lock.acquire(timeout=1):
            raise apsw.BusyError("Hold writer is busy")
        try:
            return hold_number(self.connection, number_id, session_token, request_key)
        finally:
            self.lock.release()


def hold_number(connection, number_id: int, session_token: str, request_key: str):
    owner = hashlib.sha256(session_token.encode("ascii")).hexdigest()
    # SQLite protects this transaction across processes as well as threads.
    connection.execute("BEGIN IMMEDIATE")
    try:
        timestamp = now_ms()
        inventory = connection.execute(
            "SELECT number, available FROM inventory WHERE id = ?", (number_id,)
        ).get
        if inventory is None:
            raise UnknownNumber
        number, available = inventory
        active = connection.execute("""
            SELECT owner, request_key, expires_ms FROM holds
            WHERE number_id = ? AND expires_ms > ?
        """, (number_id, timestamp)).get
        if active is not None and active[:2] == (owner, request_key):
            expiry = active[2]
        elif not available or active is not None:
            raise UnavailableNumber
        else:
            expiry = timestamp + HOLD_MS
            connection.execute("""
                INSERT INTO holds (number_id, owner, request_key, expires_ms)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (number_id) DO UPDATE SET
                    owner = excluded.owner,
                    request_key = excluded.request_key,
                    expires_ms = excluded.expires_ms
            """, (number_id, owner, request_key, expiry))
        connection.execute("COMMIT")
    except BaseException:
        if not connection.get_autocommit():
            connection.execute("ROLLBACK")
        raise
    return HoldResponse(id=number_id, number=number,
                        expires_at=datetime.fromtimestamp(expiry / 1000, timezone.utc))
