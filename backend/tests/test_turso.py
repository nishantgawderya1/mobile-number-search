import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from threading import Barrier

import httpx
import pytest

from backend.catalog import build_catalog
from backend.holds import HOLD_MS, UnavailableNumber, UnknownNumber
from backend.search import connect
from backend.turso import BackendUnavailable, BatchedRead, RequestBatch, Rows, TursoBusy, TursoCatalog, TursoClient
from deploy.vercel.export_index import export


def test_atomic_cloud_hold_statement_can_race_and_retry(tmp_path):
    path = tmp_path / "inventory.sqlite"
    build_catalog(path, count=10)

    class LocalQueryClient:
        def execute(self, sql, args):
            with closing(connect(path, write=True)) as connection:
                return Rows(connection.execute(sql, args).fetchall())

        def pipeline(self, queries):
            return [self.execute(sql, args) for sql, args in queries]

    cloud = object.__new__(TursoCatalog)
    cloud.client = LocalQueryClient()
    cloud.generation = cloud.client.execute("SELECT generation FROM catalog", ()).get
    cloud.reader = BatchedRead(cloud.read_many)
    cloud.hold_batch = RequestBatch(cloud.claim_many)
    gate = Barrier(2, timeout=5)

    def claim(token):
        gate.wait()
        try:
            return asyncio.run(cloud.hold(2, token, "attempt"))
        except UnavailableNumber:
            return None

    users = ("0" * 64, "1" * 64)
    before = datetime.now(timezone.utc).timestamp() * 1000
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(claim, users))
    assert sum(hold is not None for hold in results) == 1
    winner = next(index for index, hold in enumerate(results) if hold is not None)
    assert results[winner].expires_at.timestamp() * 1000 - before == pytest.approx(HOLD_MS, abs=1000)
    assert asyncio.run(cloud.hold(2, users[winner], "attempt")) == results[winner]
    with pytest.raises(UnknownNumber):
        asyncio.run(cloud.hold(11, users[winner], "missing"))
    with pytest.raises(UnavailableNumber):
        asyncio.run(cloud.hold(1, users[winner], "unavailable"))

    with closing(connect(path, write=True)) as connection:
        connection.execute("UPDATE holds SET expires_ms = 0 WHERE number_id = 2")
    after_expiry = asyncio.run(cloud.hold(2, users[1 - winner], "new-attempt"))
    assert after_expiry.number == results[winner].number
    assert after_expiry.expires_at.timestamp() * 1000 > before

    duplicate = (3, "same-owner", "same-attempt")
    first, replay, conflict, other = cloud.claim_many((
        duplicate, duplicate, (3, "different-owner", "same-attempt"), (4, "same-owner", "different"),
    ))
    assert first and first == replay
    assert conflict is None
    assert other and other[0] != first[0]

    cloud.generation = "stale"
    assert cloud.claim_many(((7, "owner", "stale"),)) == [None]
    with pytest.raises(BackendUnavailable):
        asyncio.run(cloud.hold(7, users[0], "stale"))


def test_cloud_loads_bitmap_on_demand(tmp_path):
    path = tmp_path / "inventory.sqlite"
    index = tmp_path / "index.sqlite"
    build_catalog(path, count=25)
    export(path, index)
    with closing(TursoCatalog(index, "https://test.turso.io", "fixture")) as cloud:
        assert cloud.last_id == 25
        assert cloud.bitmaps == {}
        available = cloud.bitmap("status:1")
        assert len(available) == 22
        assert list(cloud.bitmaps) == ["status:1"]
        assert cloud.bitmap("status:1") is available


@pytest.mark.parametrize("failures,code,message,expected_attempts", [
    (1, "SQLITE_UNKNOWN", "Database connections limit exceeded, try to reduce concurrency", 2),
    (4, "SQLITE_UNKNOWN", "Database connections limit exceeded, try to reduce concurrency", 4),
    (1, "SQLITE_AUTH", "Not authorized", 1),
])
def test_turso_closes_each_stream_and_retries_only_contention(
    monkeypatch, failures, code, message, expected_attempts,
):
    monkeypatch.setattr("backend.turso.time.sleep", lambda _: None)
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        result = {"type": "ok", "response": {"result": {
            "rows": [[{"type": "integer", "value": "42"}]],
        }}}
        if len(requests) <= failures:
            result = {"type": "error", "error": {"code": code, "message": message}}
        return httpx.Response(200, json={"results": [result, {"type": "ok"}]})

    with closing(TursoClient("https://test.turso.io", "fixture")) as client:
        client.http.close()
        client.http = httpx.Client(transport=httpx.MockTransport(respond))
        if failures == 4:
            with pytest.raises(TursoBusy):
                client.execute("SELECT ?", (42,))
        elif code == "SQLITE_AUTH":
            with pytest.raises(BackendUnavailable):
                client.execute("SELECT ?", (42,))
        else:
            assert client.execute("SELECT ?", (42,)).get == 42

    assert len(requests) == expected_attempts
    for request in requests:
        assert "baton" not in request
        assert [step["type"] for step in request["requests"]] == ["execute", "close"]
        assert request["requests"][0]["stmt"]["sql"] == "SELECT ?"
