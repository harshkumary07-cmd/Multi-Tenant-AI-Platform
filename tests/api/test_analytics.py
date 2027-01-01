"""Real middleware, identity and SQLite. Core vector services substituted by client fixture."""

import secrets
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.telemetry import Event, Store, Trace, aggregate, current, distribution, mark
from main import app

PATHS = ["/logs", "/analytics", "/analytics/export", "/analytics/metrics", "/analytics/evaluations"]


def event(**labels):
    return Event(
        correlation="req_" + uuid4().hex,
        operation="query",
        status=200,
        labels=labels,
        values={"request_ms": 2.5},
    )


def test_percentiles_and_denominators():
    assert distribution([]) == {"n": 0}
    assert distribution([4, 1, 2, 3]) == dict(n=4, min=1, max=4, mean=2.5, p50=2.5, p95=4, p99=4)
    assert distribution(list(range(1, 101)))["p95"] == 95
    rows = [(99, event(lookup=k).model_dump()) for k in ("hit", "miss", "miss", "error", "bypass")]
    data = aggregate(rows, 100, 3600)
    assert data["hit_rate"] == 1 / 3 and data["cache_n"] == 3
    assert data["counts"]["cost"] == {"unknown": 5} and "tokens" not in data["totals"]
    assert sum(data["volume"]) == 5 and data["latency"]["query_ms"]["n"] == 5
    assert aggregate([], 100, 3600)["hit_rate"] is None


def test_allowlist_and_accounting():
    marker = secrets.token_hex(20)
    with pytest.raises(ValidationError):
        event(model=marker)
    with pytest.raises(ValidationError):
        event(filename=marker)
    t = Trace()
    token = current.set(t)
    try:
        mark(model=marker, query=marker, answer=marker, request_ms=float("inf"), estimated_usd=-1)
    finally:
        current.reset(token)
    assert t.labels == {"model": "other", "answer": "other"} and t.values == {}
    paid = event(usage="reported", provider="openai").model_dump()
    paid["values"].update(tokens=50, estimated_usd=0.0001)
    samples = [paid, event(usage="none").model_dump(), event(usage="unknown").model_dump()]
    r = aggregate([(10, x) for x in samples], 11, 3600)
    assert r["counts"]["cost"] == dict(estimated=1, no_cloud=1, unknown=1)
    assert r["totals"] == {"reported_tokens": 50, "estimated_usd": 0.0001}


def test_restart_window_retention_and_cap(tmp_path):
    path = tmp_path / "events.sqlite3"
    store = Store(path, days=2)
    store.write("one", event())
    with sqlite3.connect(path) as db:
        db.execute("UPDATE events SET ts=ts-4000")
    assert store.report("one", 1)["requests"] == 0
    assert Store(path).report("one", 24)["requests"] == 1
    assert Store(path, workload="synthetic").report("one", 24)["requests"] == 0
    with sqlite3.connect(path) as db:
        db.execute("UPDATE events SET ts=ts-200000")
        db.executemany(
            "INSERT INTO events(tenant,workload,ts,body) VALUES(?,?,?,?)",
            [("one", "application", time.time(), event().model_dump_json())] * 5001,
        )
    r = Store(path, days=2).report("one", 24)
    assert r["truncated"] and r["requests"] == 5000
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 5001


def test_concurrent_writes_and_contention(tmp_path):
    store = Store(tmp_path / "observations.db")
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda _: store.write("one", event()), range(40)))
    r = store.report("one", 1)
    assert r["requests"] > 0 and r["requests"] + r["drops_since_start"] == 40
    with sqlite3.connect(store.path) as db:
        db.execute("BEGIN IMMEDIATE")
        store.write("one", event())
    assert store.report("one", 1)["drops_since_start"] == r["drops_since_start"] + 1


@pytest.mark.parametrize("path", PATHS)
def test_boundary(client, auth_headers, path):
    assert client.get(path).status_code == 401
    assert client.get(path + "?tenant_id=foreign", headers=auth_headers).status_code == 403
    r = client.get(path, headers=auth_headers)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    with app.state.auth.repo.connection(write=True) as db:
        db.execute("UPDATE memberships SET role='editor'")
    assert client.get(path, headers=auth_headers).status_code == 403
    with app.state.auth.repo.connection(write=True) as db:
        db.execute("UPDATE memberships SET role='viewer'")
    assert client.get(path, headers=auth_headers).status_code == 403
    with app.state.auth.repo.connection(write=True) as db:
        db.execute("UPDATE memberships SET active=0")
    assert client.get(path, headers=auth_headers).status_code == 403
    with app.state.auth.repo.connection(write=True) as db:
        db.execute("UPDATE sessions SET issued=1,expires=2")
    assert client.get(path, headers=auth_headers).status_code == 401


def test_private_canary_export_and_tenant_isolation(client, auth_headers, caplog):
    marker = secrets.token_hex(22)
    credentials = {"user_id": "other" + marker[:8], "password": marker}
    assert client.post("/user", json=credentials).status_code == 201
    other = {
        "Authorization": "Bearer "
        + client.post("/auth/login", json=credentials).json()["access_token"]
    }
    tenant = client.get("/auth/me", headers=auth_headers).json()["tenant_id"]
    store = app.state.telemetry
    store.write(tenant, event(lookup="hit"))
    for query in ("hours=999", "hours=1&hours=24", "model=" + marker, "hours=-1"):
        assert client.get("/analytics?" + query, headers=auth_headers).status_code == 422
    assert client.get("/analytics/export", headers=other).json()["requests"] == 0
    r = client.get("/analytics/export", headers=auth_headers)
    assert r.json()["requests"] == 1 and r.json()["hit_rate"] == 1
    scrape = client.get("/analytics/metrics", headers=auth_headers).text
    assert 'operation="query"' in scrape and tenant not in scrape
    assert marker not in caplog.text + r.text + scrape
    assert marker.encode() not in store.path.read_bytes()
    assert client.post("/auth/logout", headers=auth_headers).status_code == 204
    for path in PATHS:
        assert client.get(path, headers=auth_headers).status_code == 401


def test_outage_is_safe(client, auth_headers, tmp_path, monkeypatch):
    broken = Store(tmp_path / "missing" / "db")
    monkeypatch.setattr(app.state, "telemetry", broken)
    assert client.get("/analytics", headers=auth_headers).status_code == 503
    assert client.get("/auth/me", headers=auth_headers).status_code == 200
    assert client.post("/auth/logout", headers=auth_headers).status_code == 204
    assert sum(broken.drops.values()) == 1


def test_evicted_scope_and_incomplete_exports(client, auth_headers):
    tenant = client.get("/auth/me", headers=auth_headers).json()["tenant_id"]
    store = app.state.telemetry
    store.write(tenant, event())
    with sqlite3.connect(store.path) as db:
        db.execute(
            """WITH RECURSIVE seq(i) AS (
            SELECT 1 UNION ALL SELECT i+1 FROM seq WHERE i<49999)
            INSERT INTO events(tenant,workload,ts,body) SELECT 'other',?,?,? FROM seq""",
            (store.workload, time.time(), event().model_dump_json()),
        )
    store.write("other", event())
    with sqlite3.connect(store.path) as db:
        assert db.execute("SELECT count(*) FROM events").fetchone()[0] == 50000
    other = store.report("other", 24)
    assert other["truncated"] and other["incomplete"] and not other["retention_limited"]
    for path in ("/analytics", "/analytics/export"):
        data = client.get(path, headers=auth_headers).json()
        assert data["incomplete"] and data["retention_limited"] and data["requests"] == 0
    assert (
        "atlas_window_incomplete 1" in client.get("/analytics/metrics", headers=auth_headers).text
    )
    assert "Incomplete" in client.get("/logs", headers=auth_headers).json()["note"]
    assert Store(store.path).report(tenant, 24)["retention_limited"]


def test_inclusive_window_and_clock_boundaries(tmp_path, monkeypatch):
    store = Store(tmp_path / "events.db", days=1)
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    with sqlite3.connect(store.path) as db:
        db.executemany(
            "INSERT INTO events(tenant,workload,ts,body) VALUES('t','application',?,?)",
            [(now + delta, event().model_dump_json()) for delta in (-3601, -3600, -3300, 0, 1)],
        )
    data = store.report("t", 1)
    assert data["requests"] == 3 and data["volume"] == [1, 1] + [0] * 9 + [1]
    assert not data["incomplete"] and store.report("t", 168)["retention_limited"]


def test_collection_failure_preserves_workflows(client, auth_headers, tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    from app.config.dependencies import get_cached_query_service, get_chroma_repository
    from app.repositories.chroma_repository import ChromaRepository
    from tests.api.test_query_route import _make_query_result, _mock_service

    store = Store(tmp_path / "missing" / "events.db")
    monkeypatch.setattr(app.state, "telemetry", store)
    collection = MagicMock()
    collection.get.return_value = {"ids": [], "metadatas": []}
    monkeypatch.setitem(
        app.dependency_overrides, get_chroma_repository, lambda: ChromaRepository(collection)
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        get_cached_query_service,
        lambda: _mock_service(_make_query_result()),
    )
    assert client.get("/documents", headers=auth_headers).status_code == 200
    assert (
        client.post("/query", headers=auth_headers, json={"query": "Revenue?"}).status_code == 200
    )
    assert sum(store.drops.values()) == 2
