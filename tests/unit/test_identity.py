import secrets
import sqlite3
from unittest.mock import Mock

import pytest
from pydantic import SecretStr, ValidationError

from app.cache.cache_service import CacheService, build_query_cache_key
from app.config.settings import Settings, validate_startup_config
from app.models.exceptions import ConfigurationError
from app.services import auth_service
from app.services.auth_service import AuthError, AuthService
from scripts.benchmark_api import MemoryCache


def settings(tmp_path, **changes):
    options = dict(
        AUTH_DATABASE_PATH=str(tmp_path / "auth.sqlite3"),
        APP_ENV="production",
        LOG_LEVEL="INFO",
        LLM_API_KEY=SecretStr(secrets.token_urlsafe(16)),
    )
    options.update(changes)
    return Settings(_env_file=None, **options)


@pytest.mark.parametrize(
    "change",
    [
        {"AUTH_DATABASE_PATH": ":memory:"},
        {"OLLAMA_BASE_URL": "https://example.org/?token=placeholder"},
        {"AUTH_DATABASE_PATH": "local.db"},
        {"AUTH_REGISTRATION_ENABLED": True},
        {"CORS_ORIGINS": ["*"]},
        {"CORS_ORIGINS": ["http://example.org"]},
        {"AUTH_IDLE_TIMEOUT_SECONDS": 3601},
        {"AUTH_LOGIN_RATE_LIMIT": 0},
        {"AUTH_LOGIN_WINDOW_SECONDS": 0},
        {"AUTH_SESSION_TTL_SECONDS": 0},
    ],
)
def test_production_refuses_unsafe_config(tmp_path, change):
    with pytest.raises((ConfigurationError, ValidationError)):
        validate_startup_config(settings(tmp_path, **change))


def test_existing_database_required_and_versioned(tmp_path):
    s = settings(tmp_path)
    validate_startup_config(s)
    auth = AuthService(s)
    with pytest.raises(sqlite3.Error):
        auth.repo.initialize(create=False)
    assert not auth.repo.path.exists()
    auth.repo.initialize(create=True)
    password = secrets.token_urlsafe(24)
    ctx = auth.provision("admin", password)
    token, tenant = auth.login("admin", password, "local")
    restarted = AuthService(s)
    restarted.repo.initialize(create=False)
    assert restarted.authorize(token, "query") == ctx and tenant == ctx.tenant_id
    with auth.repo.connection(write=True) as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE memberships SET role='superuser'")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO memberships VALUES(?,?,?,1)", ("orphan", tenant, "owner"))
        db.execute("PRAGMA user_version=2")
    with pytest.raises(sqlite3.DatabaseError):
        restarted.repo.initialize(create=True)


def test_clock_and_throttle(tmp_path, monkeypatch):
    auth = AuthService(
        settings(tmp_path, AUTH_IDLE_TIMEOUT_SECONDS=30, AUTH_SESSION_TTL_SECONDS=60)
    )
    auth.repo.initialize(create=True)
    password = secrets.token_urlsafe(24)
    auth.provision("clock", password)
    clock = Mock()
    monkeypatch.setattr(auth_service, "time", clock)
    clock.time.return_value = 1000
    token, _ = auth.login("clock", password, "local")
    for now in (1029, 1058):
        clock.time.return_value = now
        auth.authorize(token, "query")
    clock.time.return_value = 1060
    with pytest.raises(AuthError):
        auth.authorize(token, "query")
    token, _ = auth.login("clock", password, "local")
    clock.time.return_value = 1090
    with pytest.raises(AuthError):
        auth.authorize(token, "query")


def test_bounded_hash_workers():
    with auth_service._HASH_SLOTS, auth_service._HASH_SLOTS, pytest.raises(AuthError) as exc:
        auth_service.password_work(secrets.token_urlsafe(24))
    assert exc.value.status == 503


def test_cache_legacy_namespace_is_unreachable():
    memory = MemoryCache()
    key = build_query_cache_key("test", "q")
    legacy = key.replace("query:v2:", "query:")
    assert legacy != key
    memory.values[legacy] = "legacy"
    cache = CacheService(memory, 30, 10)
    assert cache.get("test", "q") is None
    assert cache.invalidate_user_cache("test") == 0 and memory.values == {legacy: "legacy"}


def test_registration_disabled_and_explicit_cors(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    import main

    s = settings(tmp_path, CORS_ORIGINS=["https://app.example.org"])
    assert not s.AUTH_REGISTRATION_ENABLED
    monkeypatch.setattr(main, "settings", s)
    application = main.create_app()
    auth = AuthService(s)
    auth.repo.initialize(create=True)
    application.state.auth = auth
    client = TestClient(application)
    assert client.post("/user").status_code == 403
    assert client.get("/openapi.json").status_code != 200
    headers = {
        "Origin": "https://app.example.org",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "Authorization",
    }
    assert client.options("/query", headers=headers).status_code == 200
    assert client.post("/query", headers=headers).status_code == 401
    headers["Origin"] = "https://other.example.org"
    assert client.options("/query", headers=headers).status_code == 400


def test_operator_provisioning_uses_prompt_and_separate_tenant(tmp_path, monkeypatch, capsys):
    from scripts import manage_auth

    options = settings(tmp_path)
    password = secrets.token_urlsafe(24)
    monkeypatch.setattr(manage_auth, "get_settings", lambda: options)
    monkeypatch.setattr("sys.argv", ["manage_auth", "init"])
    manage_auth.main()
    monkeypatch.setattr("sys.argv", ["manage_auth", "provision", "operator"])
    monkeypatch.setattr(manage_auth.getpass, "getpass", lambda prompt: password)
    manage_auth.main()
    auth = AuthService(options)
    token, tenant = auth.login("operator", password, "local")
    assert tenant != "operator" and auth.authorize(token, "logs").role == "owner"
    output = capsys.readouterr()
    assert password not in output.out + output.err


def test_inventory_dry_run_reads_only_metadata(monkeypatch, capsys):
    import chromadb

    from scripts import manage_auth

    mock = Mock()
    mock.get.return_value = {"ids": [], "metadatas": []}
    remote = Mock()
    remote.get_collection.return_value = mock
    monkeypatch.setattr(chromadb, "HttpClient", lambda **kwargs: remote)
    monkeypatch.setattr("sys.argv", ["manage_auth", "dry-run"])
    manage_auth.main()
    assert len(remote.method_calls) == 1 and remote.method_calls[0][0] == "get_collection"
    mock.get.assert_called_once_with(limit=500, offset=0, include=["metadatas"])
    assert "quarantined_chunks" in capsys.readouterr().out
