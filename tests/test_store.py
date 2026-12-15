import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier

import pytest

from dts.models import Deploy
from dts.store import Conflict, Store


@pytest.fixture
def store():
    store = Store()
    try:
        yield store
    finally:
        store.close()


def test_simultaneous_retries_store_one_row(store, deploy):
    event = Deploy(**deploy, dedup_id="batch-2")
    barrier = Barrier(8, timeout=5)

    def submit(_):
        barrier.wait()
        return store.create(event)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(submit, range(8)))
    assert sum(created for _, created in results) == 1
    assert len({uid for uid, _ in results}) == 1
    assert store.db.execute("SELECT count(*) FROM deploys").fetchone()[0] == 1


def test_conflicting_concurrent_deliveries_preserve_winner(store, deploy):
    barrier = Barrier(2, timeout=5)

    def submit(status):
        event = Deploy(**{**deploy, "status": status, "dedup_id": "same"})
        barrier.wait()
        try:
            uid, created = store.create(event)
        except Conflict:
            return None
        assert created
        return uid, status

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, ["success", "failure"]))
    assert results.count(None) == 1
    uid, winner = next(result for result in results if result)
    assert store.get(uid)["status"] == winner


def test_internal_time_must_be_utc(store, deploy):
    event = Deploy(**deploy).model_copy(update={"deployed_at": datetime(2025, 10, 10)})
    with pytest.raises(RuntimeError, match="normalized to UTC"):
        store.create(event)
    assert store.db.execute("SELECT count(*) FROM deploys").fetchone()[0] == 0


def test_missing_internal_uuid_cannot_insert(store, deploy, monkeypatch):
    monkeypatch.setattr("dts.store.uuid4", lambda: None)
    with pytest.raises(RuntimeError, match="server-generated UUID"):
        store.create(Deploy(**deploy))
    assert store.db.execute("SELECT count(*) FROM deploys").fetchone()[0] == 0


def test_failed_insert_rolls_back_and_releases_key(store, deploy):
    event = Deploy(**deploy, dedup_id="key-3")
    store.db.execute("""
        CREATE TRIGGER reject AFTER INSERT ON deploys
        BEGIN SELECT RAISE(FAIL, 'synthetic fault'); END
    """)
    with pytest.raises(sqlite3.IntegrityError, match="synthetic fault"):
        store.create(event)
    assert store.db.execute("SELECT count(*) FROM deploys").fetchone()[0] == 0
    store.db.execute("DROP TRIGGER reject")
    uid, created = store.create(event)
    assert created and store.get(uid)["dedup_id"] == "key-3"
