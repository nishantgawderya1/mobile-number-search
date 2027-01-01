"""Exact pattern search over static bitmaps and live SQLite holds."""

import base64
import binascii
import hashlib
import json
import time
from contextlib import contextmanager
from itertools import islice
from pathlib import Path
from queue import Empty, LifoQueue
from typing import Annotated, Literal

import apsw
from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator
from pyroaring import BitMap, FrozenBitMap

from .catalog import SCHEMA_VERSION, normalize_number

Pattern = Annotated[str, StringConstraints(
    strip_whitespace=True, to_upper=True, pattern=r"^[0-9Xx]{10,12}$",
)]
Scope = Literal["auto", "full"]
Availability = Literal["available", "unavailable", "all"]
Sort = Literal["number_asc", "number_desc", "availability", "pattern"]
EMPTY = FrozenBitMap()


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def connect(path: Path, *, write: bool = False) -> apsw.Connection:
    flags = apsw.SQLITE_OPEN_READWRITE if write else apsw.SQLITE_OPEN_READONLY
    connection = apsw.Connection(str(path), flags=flags)
    connection.set_busy_timeout(1000)
    if write:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA synchronous = FULL")
    return connection


class SearchRequest(BaseModel):
    patterns: list[Pattern] = Field(default_factory=lambda: ["XXXXXXXXXX"],
                                    min_length=1, max_length=10)
    scope: Scope = "auto"
    availability: Availability = "available"
    minimum: str | None = Field(default=None, max_length=13)
    maximum: str | None = Field(default=None, max_length=13)
    sort: Sort = "number_asc"
    limit: int = Field(default=25, ge=1, le=100)
    cursor: str | None = Field(default=None, max_length=240)
    include_total: bool = False

    @field_validator("minimum", "maximum")
    @classmethod
    def validate_bound(cls, value):
        return normalize_number(value) if value is not None else value

    @model_validator(mode="after")
    def check_bounds(self):
        if self.minimum is not None and self.maximum is not None:
            if int(self.minimum) > int(self.maximum):
                raise ValueError("minimum must be less than or equal to maximum")
        return self


class Match(BaseModel):
    id: int
    number: str
    available: bool


class SearchPage(BaseModel):
    results: list[Match]
    next_cursor: str | None
    total_results: int | None = None


class InvalidCursor(ValueError):
    pass


def cursor_signature(query: SearchRequest, generation: str) -> str:
    criteria = query.model_dump(exclude={"cursor", "limit", "include_total"})
    criteria["patterns"] = sorted(set(query.patterns))
    encoded = json.dumps([generation, criteria], sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()[:24]


def parse_cursor(cursor, signature, group_count, last_id):
    if cursor is None:
        return 0, None
    try:
        token = base64.b64decode(cursor.encode("ascii"), altchars=b"-_", validate=True)
        fingerprint, group, anchor = json.loads(token)
        if fingerprint != signature or type(group) is not int or type(anchor) is not int:
            raise ValueError
        if not (0 <= group < group_count and 1 <= anchor <= last_id):
            raise ValueError
    except (ValueError, UnicodeError, TypeError, binascii.Error) as error:
        raise InvalidCursor("Invalid cursor or changed search criteria") from error
    return group, anchor


def candidate_ids(bitmap, low, high, descending):
    if low > high:
        return
    if not descending:
        for value in bitmap.iter_equal_or_larger(low):
            if value > high:
                break
            yield value
        return
    start = bitmap.rank(low - 1)
    end = bitmap.rank(high)
    while end > start:
        batch_start = max(start, end - 128)
        batch = islice(bitmap.iter_equal_or_larger(bitmap[batch_start]), end - batch_start)
        yield from reversed(list(batch))
        end = batch_start


class SearchIndex:
    def __init__(self, database: Path):
        self.load_catalog(database, "SELECT MAX(id) FROM inventory")
        self.readers = LifoQueue()
        try:
            for _ in range(8):
                self.readers.put(connect(database))
        except BaseException:
            self.close()
            raise

    def load_catalog(self, database: Path, size_query: str):
        connection = connect(database)
        try:
            version, self.generation = connection.execute(
                "SELECT version, generation FROM catalog"
            ).get
            if version != SCHEMA_VERSION:
                raise ValueError(f"Unsupported catalog version: {version}")
            self.bitmaps = {
                key: FrozenBitMap.deserialize(data)
                for key, data in connection.execute("SELECT name, data FROM bitmaps")
            }
            self.last_id = connection.execute(size_query).get
        finally:
            connection.close()

    @contextmanager
    def read_connection(self):
        try:
            connection = self.readers.get(timeout=1)
        except Empty as error:
            raise apsw.BusyError("Search connection pool is busy") from error
        try:
            with connection:
                yield connection
        finally:
            self.readers.put_nowait(connection)

    def close(self):
        while not self.readers.empty():
            self.readers.get_nowait().close()

    def bitmap(self, key):
        return self.bitmaps.get(key, EMPTY)

    def matches(self, pattern, scope):
        constraints = [
            self.bitmap(f"digit:{position}:{digit}")
            for position, digit in enumerate(reversed(pattern)) if digit != "X"
        ]
        if scope == "full" or len(pattern) != 10:
            constraints.append(self.bitmap(f"length:{len(pattern)}"))
        if not constraints:
            # A ten-position all-wildcard pattern covers the entire inventory in auto mode.
            return None
        constraints.sort(key=len)
        if len(constraints) == 1:
            return constraints[0]
        return FrozenBitMap.intersection(*constraints)

    def groups(self, query):
        if query.sort == "availability":
            return [self.bitmap("status:1"), self.bitmap("status:0")]
        if query.sort == "pattern":
            return [self.bitmap(f"run:{run}") for run in range(12, 0, -1)]
        return [None]

    def search(self, query: SearchRequest):
        groups = self.groups(query)
        signature = cursor_signature(query, self.generation)
        group_start, anchor = parse_cursor(query.cursor, signature, len(groups), self.last_id)
        matches = [self.matches(pattern, query.scope) for pattern in set(query.patterns)]
        if any(match is None for match in matches):
            candidates = None
        else:
            candidates = FrozenBitMap.union(*matches) if len(matches) > 1 else matches[0]
        if query.availability != "all":
            status = self.bitmap("status:1" if query.availability == "available" else "status:0")
            candidates = status if candidates is None else candidates & status
        descending = query.sort == "number_desc"
        results = []
        with self.read_connection() as connection:
            low, high = self.bounds(connection, query)
            cutoff = now_ms()
            for group_index in range(group_start, len(groups)):
                group = groups[group_index]
                bitmap = candidates
                if group is not None:
                    bitmap = group if bitmap is None else bitmap & group
                minimum, maximum = low, high
                if group_index == group_start and anchor is not None:
                    if descending:
                        maximum = min(maximum, anchor - 1)
                    else:
                        minimum = max(minimum, anchor + 1)
                if bitmap is None:
                    ids = iter(range(maximum, minimum - 1, -1) if descending
                               else range(minimum, maximum + 1))
                else:
                    ids = candidate_ids(bitmap, minimum, maximum, descending)
                for row in self.visible_rows(connection, ids, cutoff, query.limit + 1):
                    if len(results) == query.limit:
                        token = json.dumps([signature, last_group, results[-1].id],
                                           separators=(",", ":")).encode()
                        return SearchPage(
                            results=results,
                            next_cursor=base64.urlsafe_b64encode(token).decode(),
                            total_results=self.count_results(connection, query, candidates, low, high, cutoff)
                            if query.include_total else None,
                        )
                    results.append(Match(id=row[0], number=row[1], available=bool(row[2])))
                    last_group = group_index
            total = None
            if query.include_total:
                # An exhausted first page already contains every visible match.
                total = len(results) if query.cursor is None else self.count_results(
                    connection, query, candidates, low, high, cutoff,
                )
        return SearchPage(results=results, next_cursor=None, total_results=total)

    @staticmethod
    def count_results(connection, query, candidates, low, high, cutoff):
        if low > high:
            return 0
        total = high - low + 1 if candidates is None else candidates.range_cardinality(low, high + 1)
        if not total or query.availability == "unavailable":
            return total

        active = "h.expires_ms > ? AND h.number_id BETWEEN ? AND ?"
        params = (cutoff, low, high)
        if query.scope == "auto" and "XXXXXXXXXX" in query.patterns:
            return total - connection.execute(f"""
                SELECT COUNT(*) FROM holds AS h INDEXED BY holds_expiration WHERE {active}
            """, params).get

        # Only live holds need a number lookup. The bitmap already counts the inventory matches.
        patterns = [
            ("*" if query.scope == "auto" and len(pattern) == 10 else "") + pattern.replace("X", "?")
            for pattern in dict.fromkeys(query.patterns)
        ]
        alternatives = " OR ".join("i.number GLOB ?" for _ in patterns)
        return total - connection.execute(f"""
            SELECT COUNT(*)
            FROM holds AS h INDEXED BY holds_expiration
            CROSS JOIN inventory AS i ON i.id = h.number_id
            WHERE {active} AND ({alternatives})
        """, (*params, *patterns)).get

    def bounds(self, connection, query):
        low, high = 1, self.last_id
        if query.minimum is not None:
            low = connection.execute("""
                SELECT id FROM inventory WHERE numeric_value >= ?
                ORDER BY numeric_value, id LIMIT 1
            """, (int(query.minimum),)).get or (high + 1)
        if query.maximum is not None:
            high = connection.execute("""
                SELECT id FROM inventory WHERE numeric_value <= ?
                ORDER BY numeric_value DESC, id DESC LIMIT 1
            """, (int(query.maximum),)).get or 0
        return low, high

    @staticmethod
    def visible_rows(connection, ids, cutoff, batch_size):
        while batch := list(islice(ids, batch_size)):
            placeholders = ",".join("?" for _ in batch)
            # Only the placeholder count is constructed here. Values are always bound.
            rows = connection.execute(f"""
                SELECT i.id, i.number, i.available
                FROM inventory AS i
                LEFT JOIN holds AS h ON h.number_id = i.id AND h.expires_ms > ?
                WHERE i.id IN ({placeholders}) AND h.number_id IS NULL
            """, (cutoff, *batch))
            visible = {row[0]: row for row in rows}
            for number_id in batch:
                if number_id in visible:
                    yield visible[number_id]
            if len(visible) < len(batch):
                batch_size = max(batch_size, 128)
