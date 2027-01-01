"""Build an immutable inventory and its search index in the same SQLite file."""

import argparse
import csv
import os
import random
import re
import tempfile
from collections import defaultdict
from itertools import groupby
from pathlib import Path
from uuid import uuid4

import apsw
from pyroaring import BitMap

NUMBER = re.compile(r"[0-9]{10,12}")
SCHEMA_VERSION = 1
BATCH_SIZE = 8192
HOLD_EXPIRATION_INDEX = "CREATE INDEX IF NOT EXISTS holds_expiration ON holds (expires_ms)"
SCHEMA = f"""
CREATE TABLE catalog (
    version INTEGER NOT NULL,
    generation TEXT NOT NULL
);
CREATE TABLE inventory (
    id INTEGER PRIMARY KEY,
    number TEXT NOT NULL UNIQUE,
    numeric_value INTEGER NOT NULL,
    available INTEGER NOT NULL CHECK (available IN (0, 1))
);
CREATE INDEX inventory_numeric ON inventory (numeric_value);
CREATE TABLE bitmaps (
    name TEXT PRIMARY KEY,
    data BLOB NOT NULL
) WITHOUT ROWID;
CREATE TABLE holds (
    number_id INTEGER PRIMARY KEY REFERENCES inventory(id),
    owner TEXT NOT NULL,
    request_key TEXT NOT NULL,
    expires_ms INTEGER NOT NULL
);
{HOLD_EXPIRATION_INDEX};
"""


def normalize_number(value: str) -> str:
    number = value.strip().removeprefix("+")
    if not NUMBER.fullmatch(number):
        raise ValueError("Expected 10–12 ASCII digits, optionally prefixed with +")
    return number


def synthetic_rows(count: int):
    """Distribute sample data across all lengths and a broad numeric range."""
    if not 1 <= count <= 9_000_000:
        raise ValueError("Synthetic inventory size must be between 1 and 9000000")
    randomizer = random.Random(42)
    for offset, length in enumerate((10, 11, 12)):
        start = 0 if length == 10 else 10 ** (length - 1)
        width = 10**length - start
        size = (count + 2 - offset) // 3
        for index in range(size):
            low = start + index * width // size
            high = start + (index + 1) * width // size
            number = str(randomizer.randrange(low, high)).zfill(length)
            yield number, int(number), int(index % 20 != 0)


def import_rows(connection, source: Path, default_country_code: str | None):
    connection.execute("""
        CREATE TEMP TABLE incoming (
            number TEXT PRIMARY KEY, numeric_value INTEGER, available INTEGER
        ) WITHOUT ROWID
    """)
    with source.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if not {"number", "available"}.issubset(reader.fieldnames or ()):
            raise ValueError("CSV headers must include number and available")

        def rows():
            for row in reader:
                try:
                    raw = (row["number"] or "").strip()
                    number = normalize_number(raw)
                    if default_country_code and len(number) == 10 and not raw.startswith("+"):
                        number = default_country_code + number
                    available = (row["available"] or "").strip()
                    if available not in {"0", "1"}:
                        raise ValueError("available must be 0 or 1")
                except ValueError as error:
                    raise ValueError(f"CSV line {reader.line_num}: {error}") from error
                yield number, int(number), int(available)

        try:
            connection.executemany("INSERT INTO incoming VALUES (?, ?, ?)", rows())
        except apsw.ConstraintError as error:
            raise ValueError(f"Duplicate canonical number on CSV line {reader.line_num}") from error
    yield from connection.execute("""
        SELECT number, numeric_value, available
        FROM incoming ORDER BY numeric_value, length(number), number
    """)


def write_inventory(connection, rows):
    bitmaps = defaultdict(BitMap)
    digits_by_position = [[bitmaps[f"digit:{pos}:{digit}"].add for digit in range(10)]
                          for pos in range(12)]
    batch = []
    count = 0
    for count, (number, numeric, available) in enumerate(rows, start=1):
        batch.append((count, number, numeric, available))
        bitmaps[f"length:{len(number)}"].add(count)
        bitmaps[f"status:{available}"].add(count)
        longest = max(sum(1 for _ in run) for _, run in groupby(number))
        bitmaps[f"run:{longest}"].add(count)
        for position, digit in enumerate(reversed(number)):
            digits_by_position[position][ord(digit) - ord("0")](count)
        if len(batch) == BATCH_SIZE:
            connection.executemany("INSERT INTO inventory VALUES (?, ?, ?, ?)", batch)
            batch.clear()
    if not count:
        raise ValueError("Inventory must contain at least one number")
    connection.executemany("INSERT INTO inventory VALUES (?, ?, ?, ?)", batch)
    for bitmap in bitmaps.values():
        bitmap.run_optimize()
    connection.executemany(
        "INSERT INTO bitmaps VALUES (?, ?)",
        ((name, bitmap.serialize()) for name, bitmap in bitmaps.items()),
    )
    return count


def build_catalog(target: Path, *, count=None, source=None, default_country_code=None):
    if (count is None) == (source is None):
        raise ValueError("Choose either a synthetic count or a CSV file")
    if default_country_code and (
        source is None or not re.fullmatch(r"[1-9][0-9]?", default_country_code)
    ):
        raise ValueError("A CSV default country code must be one or two digits, starting with 1–9")
    target = target.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(f"Catalog already exists: {target}")
    with tempfile.TemporaryDirectory(prefix="catalog-", dir=target.parent) as folder:
        temporary = Path(folder) / "inventory.sqlite"
        connection = apsw.Connection(str(temporary))
        try:
            connection.execute("PRAGMA journal_mode = DELETE")
            connection.execute("PRAGMA synchronous = OFF")
            connection.execute("PRAGMA temp_store = FILE")
            with connection:
                connection.execute(SCHEMA)
                connection.execute("INSERT INTO catalog VALUES (?, ?)", (SCHEMA_VERSION, uuid4().hex))
                rows = (synthetic_rows(count) if source is None
                        else import_rows(connection, source, default_country_code))
                total = write_inventory(connection, rows)
                connection.execute("ANALYZE")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("PRAGMA journal_mode = WAL").get
        finally:
            connection.close()
        # Publish without replacing any existing inventory or its holds.
        os.link(temporary, target)
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/demo.sqlite"))
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--synthetic", type=int)
    inputs.add_argument("--csv", type=Path)
    parser.add_argument("--default-country-code")
    args = parser.parse_args()
    try:
        total = build_catalog(
            args.db, count=args.synthetic, source=args.csv,
            default_country_code=args.default_country_code,
        )
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print(f"Indexed {total:,} numbers in {args.db}")


if __name__ == "__main__":
    main()
