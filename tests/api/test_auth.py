"""Exercise real identity storage, middleware, sessions and permission changes."""

import secrets
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import MagicMock

import pytest
from argon2 import PasswordHasher

from app.config.dependencies import get_cached_query_service, get_document_service
from app.services.auth_service import AuthError, digest
from main import app

pytestmark = pytest.mark.isolation


def credentials():
    return {"user_id": "local-user", "password": secrets.token_urlsafe(24)}


def test_registration_login_storage_and_redaction(client, monkeypatch, caplog, capsys):
    auth = app.state.auth
    body = credentials()
    monkeypatch.setattr(auth.settings, "AUTH_REGISTRATION_ENABLED", False)
    assert client.post("/user", json=body).status_code == 403
    monkeypatch.setattr(auth.settings, "AUTH_REGISTRATION_ENABLED", True)
    assert client.post("/user", json=body).status_code == 201
    assert client.post("/user", json={**body, "user_id": "LOCAL-USER"}).status_code == 409
    bad = client.post("/user", json={**body, "role": "owner"})
    assert bad.status_code == 422
    login = client.post("/auth/login", json=body)
    assert login.status_code == 200 and login.headers["cache-control"] == "no-store"
    token = login.json()["access_token"]
    assert len(token) == 43
    with auth.repo.connection() as db:
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert db.execute("PRAGMA user_version").fetchone()[0] == 1
        encoded = db.execute("SELECT password_hash FROM users").fetchone()[0]
        assert encoded.startswith("$argon2id$") and PasswordHasher().verify(
            encoded, body["password"]
        )
        assert db.execute("SELECT digest FROM sessions").fetchone()[0] == digest(token)
        dump = " ".join(db.iterdump())
    wrong = client.post("/auth/login", json=credentials())
    unknown = client.post("/auth/login", json={**body, "user_id": "unknown"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert client.get("/logs", headers={"Authorization": "Bearer " + token}).status_code == 200
    out = capsys.readouterr()
    observed = dump + bad.text + wrong.text + unknown.text + caplog.text + out.out + out.err
    assert token not in observed and body["password"] not in observed


@pytest.mark.parametrize("length", [0, 14, 129, 512])
def test_password_length(client, length):
    assert (
        client.post("/user", json={"user_id": "abc", "password": "A" * length}).status_code == 422
    )


def test_throttle_ignores_proxy_headers(client, monkeypatch):
    settings = app.state.auth.settings
    monkeypatch.setattr(settings, "AUTH_LOGIN_RATE_LIMIT", 2)
    for i, status in enumerate([401, 401, 429]):
        body = {**credentials(), "user_id": "Name" if i == 1 else "name"}
        assert (
            client.post(
                "/auth/login", json=body, headers={"X-Forwarded-For": f"192.0.2.{i}"}
            ).status_code
            == status
        )
    with app.state.auth.repo.connection(write=True) as db:
        db.execute("UPDATE attempts SET until_at=0")
    assert client.post("/auth/login", json=body).status_code == 401


def test_concurrent_login_reserves_budget_before_hashing(client, monkeypatch):
    auth = app.state.auth
    monkeypatch.setattr(auth.settings, "AUTH_LOGIN_RATE_LIMIT", 2)
    start = Barrier(8, timeout=15)

    def attempt(i):
        body = {**credentials(), "user_id": "Name" if i % 2 else "name"}
        start.wait()
        return client.post("/auth/login", json=body).status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sorted(pool.map(attempt, range(8))) == [401] * 2 + [429] * 6
    with auth.repo.connection() as db:
        assert [r[0] for r in db.execute("SELECT hits FROM attempts")] == [2, 2]
        assert not db.execute("SELECT 1 FROM sessions").fetchone()


def test_duplicate_malformed_and_missing_credentials(client, auth_headers):
    good = auth_headers["Authorization"]
    for value in ["", "bearer", "Basic abc", good + " ", good + ", " + good, "Bearer " + "z" * 43]:
        result = client.get("/logs", headers={"Authorization": value})
        assert result.status_code == 401 and result.headers["www-authenticate"] == "Bearer"
    assert (
        client.get("/logs", headers=[("Authorization", good), ("authorization", good)]).status_code
        == 401
    )
    assert client.get("/logs", params={"access_token": "invalid"}).status_code == 401


@pytest.mark.parametrize(
    ("statement", "status"),
    [
        ("UPDATE users SET active=0", 401),
        ("UPDATE tenants SET active=0", 403),
        ("UPDATE memberships SET active=0", 403),
        ("DELETE FROM memberships", 401),
        ("UPDATE sessions SET last_seen=0", 401),
        ("UPDATE sessions SET issued=1, expires=2", 401),
        ("DELETE FROM sessions", 401),
    ],
)
def test_authority_rechecked_before_services(client, auth_headers, monkeypatch, statement, status):
    with app.state.auth.repo.connection(write=True) as db:
        db.execute(statement)

    def forbidden():
        pytest.fail("service dependency resolved before authorization")

    for factory in (get_cached_query_service, get_document_service):
        monkeypatch.setitem(app.dependency_overrides, factory, forbidden)
    assert (
        client.post("/query", headers=auth_headers, json={"query": "Define a star"}).status_code
        == status
    )
    assert (
        client.post("/upload-doc", headers=auth_headers, content=b"invalid multipart").status_code
        == status
    )


def test_logout_only_revokes_one_session(client):
    body = credentials()
    assert client.post("/user", json=body).status_code == 201

    def login():
        return {
            "Authorization": "Bearer "
            + client.post("/auth/login", json=body).json()["access_token"]
        }

    a, b = login(), login()
    assert a != b
    assert client.post("/auth/logout", headers=a).status_code == 204
    assert client.get("/logs", headers=a).status_code == 401
    assert client.get("/logs", headers=b).status_code == 200


def test_failure_closed(client, auth_headers, monkeypatch, tmp_path):
    path = tmp_path / "missing.sqlite3"
    monkeypatch.setattr(app.state.auth.repo, "path", path)
    assert client.get("/logs", headers=auth_headers).status_code == 503
    assert client.post("/auth/login", json=credentials()).status_code == 503
    assert not path.exists()


def test_atomic_provision(client):
    auth = app.state.auth
    with auth.repo.connection(write=True) as db:
        db.execute(
            "CREATE TRIGGER reject BEFORE INSERT ON memberships BEGIN SELECT RAISE(ABORT,'rollback'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        auth.provision("new", secrets.token_urlsafe(24))
    with auth.repo.connection() as db:
        assert not db.execute("SELECT * FROM users").fetchall()
        assert not db.execute("SELECT * FROM tenants").fetchall()


def test_role_changes_and_body_scope(client, auth_headers, monkeypatch):
    auth = app.state.auth
    token = auth_headers["Authorization"].split()[1]
    doc = MagicMock()
    query = MagicMock()
    monkeypatch.setitem(app.dependency_overrides, get_document_service, lambda: doc)
    monkeypatch.setitem(app.dependency_overrides, get_cached_query_service, lambda: query)
    for role in ("viewer", "editor"):
        with auth.repo.connection(write=True) as db:
            db.execute("UPDATE memberships SET role=?", (role,))
        assert auth.authorize(token, "query").role == role
        assert client.get("/logs", headers=auth_headers).status_code == 403
        with pytest.raises(AuthError) as exc:
            auth.authorize(token, "delete")
        assert exc.value.status == 403
        assert client.post("/upload-doc", headers=auth_headers).status_code == (
            403 if role == "viewer" else 422
        )
    assert auth.authorize(token, "upload").role == "editor"
    assert (
        client.post(
            "/query", headers=auth_headers, json={"query": "hello", "tenant_id": "other"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/upload-doc",
            headers=auth_headers,
            data={"file_type": "csv", "tenant_id": "other"},
            files={"file": ("x.csv", b"text")},
        ).status_code
        == 403
    )
    doc.ingest.assert_not_called()
    query.query.assert_not_called()


def test_no_body_read_for_unauthorized_upload(client, auth_headers, monkeypatch):
    from starlette.requests import Request

    def reject(*args, **kwargs):
        pytest.fail("unauthorized multipart parsing")

    monkeypatch.setattr(Request, "form", reject)
    with app.state.auth.repo.connection(write=True) as db:
        db.execute("UPDATE memberships SET role='viewer'")
    for headers, status in (({}, 401), (auth_headers, 403)):
        assert (
            client.post("/upload-doc", headers=headers, files={"file": ("x.csv", b"x")}).status_code
            == status
        )


def test_credential_body_cap(client):
    for path in ("/user", "/auth/login"):
        response = client.post(path, json={"user_id": "a", "password": "x" * 10000})
        assert response.status_code == 413


def test_throttle_store_failure_prevents_hashing(client, monkeypatch):
    with app.state.auth.repo.connection(write=True) as db:
        db.execute("DROP TABLE attempts")

    def forbidden(*args):
        pytest.fail("unthrottled password work")

    monkeypatch.setattr("app.services.auth_service.password_work", forbidden)
    assert client.post("/auth/login", json=credentials()).status_code == 503
    assert client.post("/user", json=credentials()).status_code == 503


def test_peer_budget_applies_across_names(client, monkeypatch):
    monkeypatch.setattr(app.state.auth.settings, "AUTH_LOGIN_RATE_LIMIT", 1)
    for i in range(11):
        result = client.post(
            "/auth/login",
            json={**credentials(), "user_id": f"name{i}"},
            headers={"Forwarded": f"for=192.0.2.{i}", "X-Forwarded-For": f"192.0.2.{i}"},
        )
        assert result.status_code == (401 if i < 10 else 429)
