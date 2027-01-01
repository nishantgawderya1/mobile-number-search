"""Export the immutable catalog index for a matching Turso import."""

import argparse
from contextlib import closing
from pathlib import Path

import apsw


def export(source: Path, destination: Path):
    if destination.exists():
        raise FileExistsError(destination)
    with closing(apsw.Connection(str(source), flags=apsw.SQLITE_OPEN_READONLY)) as catalog:
        with closing(apsw.Connection(str(destination))) as output:
            with catalog, output:
                output.execute("CREATE TABLE catalog (version INTEGER, generation TEXT)")
                output.execute("CREATE TABLE bitmaps (name TEXT PRIMARY KEY, data BLOB) WITHOUT ROWID")
                output.execute("CREATE TABLE inventory_info (last_id INTEGER)")
                output.execute("INSERT INTO catalog VALUES (?, ?)", catalog.execute(
                    "SELECT version, generation FROM catalog"
                ).get)
                output.executemany("INSERT INTO bitmaps VALUES (?, ?)", catalog.execute(
                    "SELECT name, data FROM bitmaps"
                ))
                output.execute("INSERT INTO inventory_info VALUES (?)", (catalog.execute(
                    "SELECT MAX(id) FROM inventory"
                ).get,))
            if output.execute("PRAGMA quick_check").get != "ok":
                raise ValueError("Exported index did not pass the integrity check")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("destination", type=Path)
    arguments = parser.parse_args()
    export(arguments.catalog, arguments.destination)
