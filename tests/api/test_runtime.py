"""Synthetic accounts, real SQLite transactions and mocked inference transports."""

import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import Mock

import httpx
import pytest

from app.config.settings import Rate, Settings, TenantInference
from app.models.exceptions import LLMTimeoutError
from app.rag.parsers.pdf_parser import render
from app.repositories.auth_repository import AuthRepository
from app.runtime import Pool, deadline, remaining
from app.services.ledger import Ledger
from app.services.managed_provider import InferenceError
from app.services.orchestration import Limits
from app.telemetry import Store
from tests.api.test_analytics import event
from tests.integration.test_orchestration import cloud, completion, setup_service


def initialized(tmp_path, s):
    s.AUTH_DATABASE_PATH = str(tmp_path / "auth.db")
    repo = AuthRepository(s.AUTH_DATABASE_PATH)
    repo.initialize(create=True)
    ledger = Ledger(s)
    ledger.initialize()
    return ledger


def test_restart_race_and_contention(tmp_path):
    s = Settings(_env_file=None)
    book = initialized(tmp_path, s)
    p = TenantInference(requests=4)

    def attempt(i):
        try:
            Ledger(s).reserve("a", p)
            return "ok"
        except InferenceError as e:
            return e.code

    with ThreadPoolExecutor(6) as pool:
        outcomes = list(pool.map(attempt, range(24)))
    assert outcomes.count("ok") == 4 and outcomes.count("quota") == 20
    assert attempt(25) == "quota"
    with closing(book.connect()) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        db.execute("BEGIN IMMEDIATE")
        with pytest.raises(InferenceError, match="unavailable"):
            book.reserve("b", p)
    assert book.reserve("b", p)
    with closing(book.connect()) as db, db:
        db.execute("UPDATE inference_usage SET day=day-1")
    assert book.reserve("a", p)
    with closing(book.connect()) as db, db:
        db.execute("UPDATE inference_usage SET day=day+2")
    with pytest.raises(InferenceError, match="unavailable"):
        book.reserve("a", p)


@pytest.mark.parametrize("outcome", ["timeout", "reported", "unknown", "unpriced"])
def test_cloud_reservation(tmp_path, monkeypatch, outcome):
    s = cloud(daily_micro_usd=9250)
    p = s.TENANT_INFERENCE["left"]
    if outcome != "unpriced":
        s.PRICES_USD[p.deployment] = Rate(
            input_per_million=2,
            output_per_million=4,
            effective="2020-01-01",
            source="https://example.invalid/test",
        )
    book = initialized(tmp_path, s)
    response = completion()
    if outcome == "unknown":
        data = response.json()
        del data["usage"]
        response = httpx.Response(200, json=data)
    handler = Mock(return_value=response)
    if outcome == "timeout":
        handler.side_effect = httpx.ReadTimeout("fixture")
    service = setup_service(monkeypatch, s, handler)
    service.limits = Limits(book)
    if outcome in ("timeout", "unpriced"):
        with pytest.raises(
            InferenceError, match="timeout" if outcome == "timeout" else "forbidden"
        ):
            service.query("left", "Say hello", mode="general")
    else:
        service.query("left", "Say hello", mode="general")
    if outcome == "unpriced":
        handler.assert_not_called()
        return
    with closing(book.connect()) as db:
        key, reserved, charged = db.execute(
            "SELECT id,reserved,charged FROM inference_usage"
        ).fetchone()
    assert reserved == 9216
    if outcome == "reported":
        assert charged == 34
        book.settle(key, "left", p, 0)
        with closing(book.connect()) as db:
            assert db.execute("SELECT charged FROM inference_usage").fetchone()[0] == 34
        # Exactly 9250 microdollars is permitted after settling 34 + reserving 9216.
        assert Ledger(s).reserve("left", p)
    else:
        assert charged is None
        book.settle(key, "right", p, 0)
        with closing(book.connect()) as db:
            assert db.execute("SELECT charged FROM inference_usage").fetchone()[0] is None
    with pytest.raises(InferenceError, match="quota"):
        Ledger(s).reserve("left", p)
    handler.assert_called_once()


def test_fairness_and_persistent_gap(tmp_path):
    store = Store(tmp_path / "events.db")
    store.write("quiet", event())
    with sqlite3.connect(store.path) as db:
        db.executemany(
            "INSERT INTO events(tenant,workload,ts,body) VALUES(?,?,?,?)",
            [("busy", "application", time.time(), event().model_dump_json())] * 49999,
        )
    store.write("busy", event())
    assert store.report("busy", 24)["collection_gap"]
    assert not store.report("quiet", 24)["incomplete"]
    store.drop("quiet")
    store.write("busy", event())
    store.close()
    after = Store(store.path).report("quiet", 24)
    assert after["requests"] == 1 and after["incomplete"] and after["collection_gap"]


def test_deadline_and_slot_release():
    lease = []
    pool = Pool()
    assert pool.take(lease, "query", 1) and not pool.take(lease, "query", 1)
    pool.release(lease)
    assert not pool.active
    token = deadline.set(time.monotonic() + 0.1)
    try:
        assert 0 < remaining(30) <= 0.100001
        time.sleep(0.12)
        with pytest.raises(LLMTimeoutError):
            remaining(1)
    finally:
        deadline.reset(token)
    with pytest.raises(subprocess.TimeoutExpired):
        render([sys.executable, "-c", "import time;time.sleep(5)"], b"", 0.2)


def test_data_readiness_and_auth(client, auth_headers, monkeypatch):
    from app.api.routes import health

    monkeypatch.setattr(health, "get_chroma_client", lambda: Mock())
    cache = Mock()
    monkeypatch.setattr(health, "get_redis_client", lambda: cache)
    cache.ping.return_value = False
    assert client.get("/ready").json() == {"status": "degraded"}
    cache.ping.return_value = True
    assert client.get("/ready").json() == {"status": "ready"}
    monkeypatch.setattr(health, "get_chroma_client", Mock(side_effect=RuntimeError("secret")))
    assert client.get("/ready").json() == {"status": "unavailable"}
    assert client.get("/health").status_code == 200
    assert client.post("/query", headers=auth_headers, content=b"a" * 65537).status_code == 413


def test_upload_requires_multipart_after_auth(client, auth_headers):
    assert client.post("/upload-doc", data={"x": "y"}).status_code == 401
    r = client.post("/upload-doc", headers=auth_headers, data={"x": "y"})
    assert r.status_code == 422 and r.json()["error_code"] == "INVALID_INPUT"


def test_tenant_mutation_and_total_admission():
    from app.runtime import admit

    pool = Pool()
    leases = []
    scope = {"atlas_pool": pool, "atlas_leases": leases, "path": "/upload-doc", "method": "POST"}
    assert admit(scope, "left")
    refused = dict(scope, atlas_leases=[])
    assert not admit(refused, "left")
    pool.release(refused["atlas_leases"])
    assert admit(scope, "right")
    scope["path"] = "/query"
    assert all(admit(scope, "left") for _ in range(3))
    assert not admit(scope, "left")
    pool.release(leases)
    assert not pool.active
