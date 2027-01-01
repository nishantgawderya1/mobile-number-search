from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from threading import Barrier

import pytest

from backend.catalog import build_catalog
from backend.holds import HOLD_MS, UnavailableNumber, UnknownNumber
from backend.search import connect
from backend.turso import Rows, TursoCatalog


def test_atomic_cloud_hold_statement_can_race_and_retry(tmp_path):
    path = tmp_path / "inventory.sqlite"
    build_catalog(path, count=10)

    class LocalQueryClient:
        def execute(self, sql, args):
            with closing(connect(path, write=True)) as connection:
                return Rows(connection.execute(sql, args).fetchall())

    cloud = object.__new__(TursoCatalog)
    cloud.client = LocalQueryClient()
    cloud.checked = True
    gate = Barrier(2, timeout=5)

    def claim(token):
        gate.wait()
        try:
            return cloud.hold(2, token, "attempt")
        except UnavailableNumber:
            return None

    users = ("0" * 64, "1" * 64)
    before = datetime.now(timezone.utc).timestamp() * 1000
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(claim, users))
    assert sum(hold is not None for hold in results) == 1
    winner = next(index for index, hold in enumerate(results) if hold is not None)
    assert results[winner].expires_at.timestamp() * 1000 - before == pytest.approx(HOLD_MS, abs=1000)
    assert cloud.hold(2, users[winner], "attempt") == results[winner]
    with pytest.raises(UnknownNumber):
        cloud.hold(11, users[winner], "missing")
    with pytest.raises(UnavailableNumber):
        cloud.hold(1, users[winner], "unavailable")

    with closing(connect(path, write=True)) as connection:
        connection.execute("UPDATE holds SET expires_ms = 0 WHERE number_id = 2")
    after_expiry = cloud.hold(2, users[1 - winner], "new-attempt")
    assert after_expiry.number == results[winner].number
    assert after_expiry.expires_at.timestamp() * 1000 > before
