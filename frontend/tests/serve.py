"""Serve the built app against isolated deterministic browser-test data."""

import csv
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from backend.catalog import build_catalog
from backend.main import create_app

with TemporaryDirectory(prefix="number-search-e2e-") as directory:
    root = Path(directory)
    source = root / "inventory.csv"
    with source.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(("number", "available"))
        writer.writerows((f"98765000{suffix:02}", 1) for suffix in range(1, 19))
        writer.writerows([
            ("9876500019", 0), ("129876500020", 1), ("19999999999", 1), ("0012300000", 1),
        ])
    database = root / "inventory.sqlite"
    build_catalog(database, source=source)
    uvicorn.run(create_app(database), host="127.0.0.1", port=8137, access_log=False)
