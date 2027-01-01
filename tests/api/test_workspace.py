"""Verify the HTTP authorization boundary with temporary SQLite identities."""

import sqlite3
from unittest.mock import MagicMock

import pytest

from app.config.dependencies import get_chroma_repository, get_document_service
from app.repositories.chroma_repository import ChromaRepository
from app.services.auth_service import AuthError
from main import app

DOC = "doc_" + "a" * 32


@pytest.mark.parametrize("path", ["/auth/me", "/documents", "/workspace/documents"])
def test_private(client, path):
    assert client.get(path).status_code == 401


def test_me_does_not_keep_idle_session_alive(client, auth_headers):
    auth = app.state.auth
    with auth.repo.connection(write=True) as db:
        db.execute("UPDATE sessions SET last_seen=last_seen-10")
        before = db.execute("SELECT last_seen FROM sessions").fetchone()[0]
    result = client.get("/auth/me", headers=auth_headers)
    assert result.headers["cache-control"] == "no-store"
    assert result.json()["role"] == "owner"
    assert set(result.json()) == {
        "role",
        "tenant_id",
        "user_id",
        "max_upload_mb",
        "general_enabled",
    }
    with auth.repo.connection(write=True) as db:
        assert db.execute("SELECT last_seen FROM sessions").fetchone()[0] == before
        db.execute("UPDATE sessions SET last_seen=0")
    assert client.get("/auth/me", headers=auth_headers).status_code == 401


def test_bounded_inventory(client, auth_headers, monkeypatch):
    tenant = client.get("/auth/me", headers=auth_headers).json()["tenant_id"]
    collection = MagicMock()
    repo = ChromaRepository(collection)
    monkeypatch.setitem(app.dependency_overrides, get_chroma_repository, lambda: repo)
    for query in ["limit=51", "offset=-1", "limit=0"]:
        assert client.get("/documents?" + query, headers=auth_headers).status_code == 422
    assert client.get("/documents?tenant_id=other", headers=auth_headers).status_code == 403
    collection.get.assert_not_called()
    meta = {"user_id": tenant, "source": "x.csv", "doc_id": DOC, "fingerprint": "private"}
    collection.get.return_value = {"ids": [tenant + ":" + DOC + "_chunk_000"], "metadatas": [meta]}
    r = client.get("/documents?limit=2&offset=3", headers=auth_headers)
    assert r.json()[0]["filename"] == "x.csv"
    assert "private" not in r.text
    collection.get.assert_called_once_with(
        where={"$and": [{"user_id": {"$eq": tenant}}, {"chunk_index": {"$eq": 0}}]},
        limit=2,
        offset=3,
        include=["metadatas"],
    )
    meta.update(user_id="foreign", source="private")
    denied = client.get("/documents", headers=auth_headers)
    assert denied.status_code == 503 and "private" not in denied.text


def test_deletion_permissions(client, auth_headers, monkeypatch):
    collection = MagicMock()
    collection.get.return_value = {"ids": []}
    monkeypatch.setitem(
        app.dependency_overrides, get_chroma_repository, lambda: ChromaRepository(collection)
    )
    service = MagicMock()
    monkeypatch.setitem(app.dependency_overrides, get_document_service, lambda: service)
    url = "/documents?document_id=" + DOC
    assert client.delete(url).status_code == 401
    assert client.delete("/documents?document_id=bad", headers=auth_headers).status_code == 422
    for role in ("viewer", "editor", "owner"):
        with app.state.auth.repo.connection(write=True) as db:
            db.execute("UPDATE memberships SET role=?", (role,))
        if role != "owner":
            assert client.delete(url, headers=auth_headers).status_code == 403
            service.delete_owned.assert_not_called()
    service.delete_owned.return_value = 0
    assert client.delete(url, headers=auth_headers).status_code == 404
    service.delete_owned.return_value = 2
    collection.get.return_value = {"ids": ["remaining"]}
    assert client.delete(url, headers=auth_headers).status_code == 503
    tenant = client.get("/auth/me", headers=auth_headers).json()["tenant_id"]
    collection.get.assert_called_once_with(
        where={"$and": [{"user_id": {"$eq": tenant}}, {"doc_id": {"$eq": DOC}}]},
        limit=1,
        include=[],
    )
    collection.get.side_effect = RuntimeError("private")
    failure = client.delete(url, headers=auth_headers)
    assert failure.status_code == 503 and "private" not in failure.text
    collection.get.side_effect = None
    collection.get.return_value = {"ids": []}
    assert client.delete(url, headers=auth_headers).status_code == 204
    assert service.delete_owned.call_args.args == (
        app.state.auth,
        auth_headers["Authorization"][7:],
        DOC,
    )
    assert client.post("/auth/logout", headers=auth_headers).status_code == 204
    assert client.delete(url, headers=auth_headers).status_code == 401


def test_shell_headers_and_asset_boundary(client):
    page = client.get("/workspace/")
    assert page.status_code in {200, 404}  # Optional production build
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert page.headers["x-content-type-options"] == "nosniff"
    assert page.headers["referrer-policy"] == "no-referrer"
    for path in ("assets/key.env", "assets/index.js.map", "assets/sub/index.js", "index.html"):
        assert client.get("/workspace/" + path).status_code == 401


@pytest.mark.parametrize("error,status", [(AuthError(403), 403), (sqlite3.Error("private"), 503)])
def test_delete_second_authorization_fails_closed(client, auth_headers, monkeypatch, error, status):
    collection = MagicMock()
    collection.get.return_value = {"ids": []}
    monkeypatch.setitem(
        app.dependency_overrides, get_chroma_repository, lambda: ChromaRepository(collection)
    )
    service = MagicMock()
    service.delete_owned.side_effect = error
    monkeypatch.setitem(app.dependency_overrides, get_document_service, lambda: service)
    r = client.delete("/documents?document_id=" + DOC, headers=auth_headers)
    assert r.status_code == status
    assert "private" not in r.text


def test_membership_revoked_before_inventory(client, auth_headers, monkeypatch):
    repo = MagicMock()
    monkeypatch.setitem(app.dependency_overrides, get_chroma_repository, lambda: repo)
    with app.state.auth.repo.connection(write=True) as db:
        db.execute("UPDATE memberships SET active=0")
    for path in ("/auth/me", "/documents"):
        assert client.get(path, headers=auth_headers).status_code == 403
    assert client.delete("/documents?document_id=" + DOC, headers=auth_headers).status_code == 403
    repo.document_page.assert_not_called()
