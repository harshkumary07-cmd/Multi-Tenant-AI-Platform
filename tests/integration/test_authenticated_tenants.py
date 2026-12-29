"""Real HTTP middleware, SQLite, Argon2id, CSV parser and Chroma. No network services."""

import secrets
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import MagicMock
from uuid import uuid4

import chromadb
import pytest
from chromadb.config import Settings as ChromaSettings

from app.config import dependencies
from app.services.auth_service import AuthError
from app.services.llm_service import LocalProvider
from app.vectorstore.client import get_or_create_collection
from main import app
from scripts.benchmark_api import MemoryCache
from scripts.manage_auth import inventory

pytestmark = [pytest.mark.integration, pytest.mark.isolation]


def test_two_tenants(client, monkeypatch):
    auth = app.state.auth
    settings = auth.settings
    name = "legacy_" + uuid4().hex
    monkeypatch.setattr(settings, "CHROMA_COLLECTION_NAME", name)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "local")
    db = chromadb.EphemeralClient(settings=ChromaSettings(anonymized_telemetry=False))
    vector = [1.0] + [0.0] * 383
    historical = get_or_create_collection(db, name)
    historical.add(
        ids=["old"],
        documents=["quarantined"],
        embeddings=[vector],
        metadatas=[{"user_id": "ridge"}],
    )
    before = historical.get()
    assert inventory(historical) == {
        "quarantined_chunks": 1,
        "legacy_identifiers": 1,
        "missing_owner": 0,
    }
    cache = MemoryCache()
    cache.values["query:ridge:old"] = "legacy"
    monkeypatch.setattr(dependencies, "get_chroma_client", lambda: db)
    monkeypatch.setattr(dependencies, "get_redis_client", lambda: cache)

    model = MagicMock()
    model.encode.side_effect = lambda texts, **kwargs: [vector for _ in texts]
    monkeypatch.setattr("app.services.embedding_service._model", model)
    accounts = {}
    for username in ("ridge", "island"):
        body = {"user_id": username, "password": secrets.token_urlsafe(24)}
        assert client.post("/user", json=body).status_code == 201
        login = client.post("/auth/login", json=body).json()
        accounts[username] = (
            login["tenant_id"],
            {"Authorization": "Bearer " + login["access_token"]},
        )
    a, ha = accounts["ridge"]
    b, hb = accounts["island"]
    assert a != b and a != "ridge"
    repo = dependencies.get_chroma_repository()
    assert repo.count_documents(a) == repo.count_documents(b) == 0

    def query(headers):
        return client.post(
            "/query", headers=headers, json={"query": "According to my file which station is open?"}
        )

    def upload(headers, label):
        return client.post(
            "/upload-doc",
            headers=headers,
            data={"file_type": "csv"},
            files={"file": (label + ".csv", f"notice\nThe {label} station is open all night.\n")},
        )

    assert query(ha).json()["route"] == "DIRECT"
    documents = {}
    for label, (_, headers) in accounts.items():
        result = upload(headers, label)
        assert result.status_code == 201 and result.json()["user_id"] == accounts[label][0]
        documents[label] = result.json()["document_id"]
        assert query(headers).json()["cache_hit"] is False
    with ThreadPoolExecutor(max_workers=2) as workers:
        responses = list(workers.map(query, [ha, hb] * 4))
    for label, response in zip(["ridge", "island"] * 4, responses, strict=True):
        data = response.json()
        assert data["cache_hit"] and data["route"] == "RETRIEVE"
        assert [s["source"] for s in data["sources"]] == [label + ".csv"]
    assert all(
        k.startswith(("query:v2:" + a + ":", "query:v2:" + b + ":")) or k == "query:ridge:old"
        for k in cache.values
    )
    assert cache.values["query:ridge:old"] == "legacy"
    assert repo.search_chunks(a, vector, 5)[0].text != repo.search_chunks(b, vector, 5)[0].text
    assert historical.get() == before

    service = dependencies.get_document_service()
    token = ha["Authorization"].split()[1]
    assert service.delete_owned(auth, token, documents["island"]) == 0
    with auth.repo.connection(write=True) as conn:
        conn.execute("UPDATE memberships SET role='editor' WHERE tenant_id=?", (a,))
    with pytest.raises(AuthError):
        service.delete_owned(auth, token, documents["ridge"])
    # A failed Redis SCAN leaves the old answer physically present after recovery.
    with monkeypatch.context() as outage:
        outage.setattr(cache, "scan", MagicMock(side_effect=ConnectionError("offline")))
        old = dict(cache.values)
        assert upload(ha, "updated").status_code == 201
        assert cache.values == old
        cache.scan.assert_called_once()
    assert query(ha).json()["cache_hit"] is False
    assert query(hb).json()["cache_hit"] is True
    with auth.repo.connection(write=True) as conn:
        conn.execute("UPDATE memberships SET role='owner' WHERE tenant_id=?", (a,))
    # A generation started against old documents must never fill the new cache.
    dependencies.get_cache_service().invalidate_user_cache(a)
    entered, resume = Event(), Event()
    generate = LocalProvider.generate

    def delayed(self, messages):
        entered.set()
        assert resume.wait(10)
        return generate(self, messages)

    with monkeypatch.context() as race, ThreadPoolExecutor(max_workers=1) as worker:
        race.setattr(LocalProvider, "generate", delayed)
        pending = worker.submit(query, ha)
        try:
            assert entered.wait(10)
            assert upload(ha, "concurrent").status_code == 201
        finally:
            resume.set()
        assert pending.result().status_code == 200
    assert not query(ha).json()["cache_hit"]
    assert query(ha).json()["cache_hit"] and query(hb).json()["cache_hit"]
    assert service.delete_owned(auth, token, documents["ridge"]) == 1
    assert repo.count_documents(b) == 1 and query(hb).json()["cache_hit"]
    assert query(ha).status_code == 200
    assert query(ha).json()["cache_hit"]
    assert client.post("/auth/logout", headers=ha).status_code == 204
    with monkeypatch.context() as guard:

        def forbidden(*args, **kwargs):
            pytest.fail("unauthorized work")

        guard.setattr(cache, "get", forbidden)
        guard.setattr(LocalProvider, "generate", forbidden)
        guard.setattr(model, "encode", forbidden)
        assert query(ha).status_code == 401
        assert query({**hb, "X-User-Id": a}).status_code == 403
        assert upload({**hb, "X-Tenant-Id": a}, "foreign").status_code == 403
        with auth.repo.connection(write=True) as conn:
            conn.execute("UPDATE memberships SET active=0 WHERE tenant_id=?", (b,))
        assert query(hb).status_code == 403
    with auth.repo.connection(write=True) as conn:
        conn.execute("UPDATE memberships SET active=1 WHERE tenant_id=?", (b,))
    assert query(hb).json()["cache_hit"]
    assert historical.get() == before


def test_equal_document_ids_and_wrong_writer(chroma_collection):
    from app.models.chunk import Chunk
    from app.repositories.chroma_repository import ChromaRepository
    from app.vectorstore.tenant import build_chunk_id

    repo = ChromaRepository(chroma_collection)
    for tenant in ("first", "second"):
        chunk = Chunk(
            chunk_id=build_chunk_id("same", 0),
            doc_id="same",
            user_id=tenant,
            source="same.csv",
            chunk_index=0,
            text=tenant,
            embedding=[1.0, 0.0],
        )
        with pytest.raises(ValueError, match="ownership"):
            repo.add_chunks("foreign", "same", [chunk])
        repo.add_chunks(tenant, "same", [chunk])
    assert repo.delete_document("first", "same") == 1
    assert repo.search_chunks("second", [1.0, 0.0], 1)[0].text == "second"
    assert repo.count_documents("first") == 0
