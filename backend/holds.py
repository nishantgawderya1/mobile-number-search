"""Transaction boundary for five-minute holds."""

import hashlib
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel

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


def hold_number(database: Path, number_id: int, session_token: str, request_key: str):
    owner = hashlib.sha256(session_token.encode("ascii")).hexdigest()
    with closing(connect(database, write=True)) as connection:
        # Serialize the eligibility check and write across threads and processes.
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
