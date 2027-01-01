import csv
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import apsw
import pytest
from fastapi.testclient import TestClient

from backend import holds, search
from backend.catalog import build_catalog
from backend.main import create_app

NUMBERS = [
    ("0012300000", 1), ("00012300000", 1), ("129876512345", 1),
    ("9876512345", 1), ("19999999999", 1), ("0999999999", 0),
    ("9876500000", 1), ("919876500000", 1), ("1234500000", 0),
    ("00909090909", 1), ("111111111111", 1), ("55555512345", 0),
]


def make_catalog(folder: Path, numbers=NUMBERS, *, country_code=None):
    source = folder / "inventory.csv"
    with source.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(("number", "available"))
        writer.writerows(numbers)
    path = folder / "inventory.sqlite"
    build_catalog(path, source=source, default_country_code=country_code)
    return path


@pytest.fixture
def database(tmp_path):
    return make_catalog(tmp_path)


@pytest.fixture
def client(database):
    with TestClient(create_app(database)) as api:
        yield api


def fetch(api, **query):
    response = api.post("/search", json=query)
    assert response.status_code == 200, response.text
    return response.json()


def pages(api, *, expected_total=None, **query):
    cursor = None
    results = []
    while True:
        page = fetch(api, **query, cursor=cursor, include_total=expected_total is not None)
        assert page["total_results"] == expected_total
        results.extend(item["number"] for item in page["results"])
        cursor = page["next_cursor"]
        if cursor is None:
            return results
        assert len(results) <= len(NUMBERS)


@pytest.mark.parametrize("scope", ["auto", "full"])
@pytest.mark.parametrize("ordering", ["number_asc", "number_desc", "availability", "pattern"])
@pytest.mark.parametrize("availability", ["available", "unavailable", "all"])
def test_pages_match_reference(client, scope, ordering, availability):
    patterns = ["xxxxx00000", "XXXXXXXXXXX", "XXXXXXXXXXXX", "98765XXXXX"]
    low, high = "00012300000", "919876500000"
    number_key = lambda number: (int(number), len(number))
    matched = []
    for number, available in NUMBERS:
        if availability != "all" and available != (availability == "available"):
            continue
        if not int(low) <= int(number) <= int(high):
            continue
        for pattern in patterns:
            candidate = number[-10:] if scope == "auto" and len(pattern) == 10 else number
            if re.fullmatch(pattern.upper().replace("X", "[0-9]"), candidate):
                matched.append((number, available))
                break
    if ordering == "availability":
        matched.sort(key=lambda item: (-item[1], *number_key(item[0])))
    elif ordering == "pattern":
        matched.sort(key=lambda item: (
            -max(len(run) for run, _ in re.findall(r"(([0-9])\2*)", item[0])),
            *number_key(item[0]),
        ))
    else:
        matched.sort(key=lambda item: number_key(item[0]), reverse=ordering == "number_desc")
    assert pages(client, patterns=patterns, scope=scope, availability=availability,
                 minimum=low, maximum=high, sort=ordering, limit=2, expected_total=len(matched)) == [
        number for number, _ in matched
    ]


def test_pattern_lengths_and_empty_page(client):
    assert pages(client, patterns=["x9x9x9x9x9x"]) == ["19999999999"]
    assert pages(client, patterns=["9876500000", "919876500000"]) == [
        "9876500000", "919876500000"
    ]
    assert pages(client, patterns=["9876500000"], scope="full") == ["9876500000"]
    assert pages(client, patterns=["0000000000"], expected_total=0) == []
    assert pages(client, minimum="999999999999", expected_total=0) == []


@pytest.mark.parametrize("query", [
    {"patterns": ["XXXXXXXXX"]}, {"patterns": ["XXXXXXXXXXXXX"]}, {"patterns": []},
    {"patterns": ["XXXXXXXXX%"]}, {"patterns": ["XXXXXXXXX１"]},
    {"minimum": "9999999999", "maximum": "0000000000"}, {"limit": 0}, {"cursor": "!"},
])
def test_invalid_queries(client, query):
    assert client.post("/search", json=query).status_code == 422


def test_cursor_cannot_be_reused_with_other_filters(client):
    first = fetch(client, limit=1)
    assert first["next_cursor"]
    assert fetch(client, limit=1, cursor=first["next_cursor"], include_total=True)["total_results"] == 9
    assert client.post("/search", json={
        "cursor": first["next_cursor"], "sort": "number_desc"
    }).status_code == 422


def test_import_rejects_duplicate_country_code_alias(tmp_path):
    with pytest.raises(ValueError, match="Duplicate canonical number"):
        make_catalog(tmp_path, [("9876500000", 1), ("+919876500000", 1)], country_code="91")
    assert not (tmp_path / "inventory.sqlite").exists()


def hold_headers(api, key):
    token = api.post("/sessions").json()["token"]
    return {"Authorization": f"Bearer {token}", "Idempotency-Key": key}


def test_two_users_only_one_hold_and_expiry_survives_restart(database, monkeypatch):
    timestamp = 1_800_000_000_000
    monkeypatch.setattr(search, "now_ms", lambda: timestamp)
    monkeypatch.setattr(holds, "now_ms", lambda: timestamp)

    with TestClient(create_app(database)) as first, TestClient(create_app(database)) as second:
        exact = {"patterns": ["9876500000"], "scope": "full", "include_total": True}
        initial = fetch(first, **exact)
        assert initial["total_results"] == 1
        target = initial["results"][0]
        totals = [
            ({"availability": "available"}, 9, 8),
            ({"availability": "all"}, 12, 11),
            ({"availability": "unavailable"}, 3, 3),
            ({"patterns": ["XXXXX00000", "98765XXXXX"], "minimum": "9876500000", "maximum": "919876500000"}, 4, 3),
            ({"patterns": ["XXXXX00000", "98765XXXXX"], "minimum": "9876500000", "scope": "full"}, 2, 1),
            ({"patterns": ["XXXXXXXXXXXX"], "scope": "full"}, 3, 3),
        ]
        for filters, before, _ in totals:
            assert fetch(first, **filters, limit=1, include_total=True)["total_results"] == before
        url = f"/numbers/{target['id']}/hold"
        users = [hold_headers(first, "user-a"), hold_headers(second, "user-b")]
        gate = Barrier(2, timeout=5)

        def select(client, headers):
            gate.wait()
            return client.post(url, headers=headers)

        with ThreadPoolExecutor(max_workers=2) as threads:
            calls = [threads.submit(select, api, headers)
                     for api, headers in zip((first, second), users, strict=True)]
            replies = [call.result(timeout=10) for call in calls]
        assert sorted(reply.status_code for reply in replies) == [200, 409]
        winner = next(index for index, reply in enumerate(replies) if reply.status_code == 200)
        assert first.post(url, headers=users[winner]).json() == replies[winner].json()
        assert first.post(url, headers={}).status_code in (401, 403)
        assert fetch(second, **exact, availability="all") == {
            "results": [], "next_cursor": None, "total_results": 0,
        }
        for filters, _, during in totals:
            assert fetch(second, **filters, limit=1, include_total=True)["total_results"] == during

    with TestClient(create_app(database)) as restarted:
        timestamp += 299_999
        assert not fetch(restarted, patterns=["9876500000"], scope="full")["results"]
        timestamp += 1
        assert fetch(restarted, **exact) == {
            "results": [target], "next_cursor": None, "total_results": 1,
        }
        for filters, before, _ in totals:
            assert fetch(restarted, **filters, limit=1, include_total=True)["total_results"] == before
        retry = restarted.post(url, headers=users[1 - winner])
        assert retry.status_code == 200
        assert retry.json()["expires_at"] != replies[winner].json()["expires_at"]


def test_sqlite_queries_use_indexes(database):
    with apsw.Connection(str(database)) as connection:
        range_plan = connection.execute("""
            EXPLAIN QUERY PLAN SELECT id FROM inventory
            WHERE numeric_value >= ? ORDER BY numeric_value, id LIMIT 1
        """, (1,)).fetchall()
        page_plan = connection.execute("""
            EXPLAIN QUERY PLAN SELECT i.id, i.number, i.available
            FROM inventory i LEFT JOIN holds h ON h.number_id = i.id AND h.expires_ms > ?
            WHERE i.id IN (?, ?) AND h.number_id IS NULL
        """, (0, 1, 2)).fetchall()
        count_plan = connection.execute("""
            EXPLAIN QUERY PLAN SELECT COUNT(*)
            FROM holds AS h INDEXED BY holds_expiration
            CROSS JOIN inventory AS i ON i.id = h.number_id
            WHERE h.expires_ms > ? AND h.number_id BETWEEN ? AND ? AND i.number GLOB ?
        """, (0, 1, 12, "*?????12345")).fetchall()
    assert any("SEARCH" in row[3] and "inventory_numeric" in row[3] for row in range_plan)
    assert sum("SEARCH" in row[3] and "PRIMARY KEY" in row[3] for row in page_plan) == 2
    assert any("SEARCH" in row[3] and "holds_expiration" in row[3] for row in count_plan)
    assert any("SEARCH i USING INTEGER PRIMARY KEY" in row[3] for row in count_plan)
