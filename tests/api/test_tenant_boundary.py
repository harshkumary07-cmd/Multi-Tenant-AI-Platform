from unittest.mock import MagicMock

import pytest

from app.config.dependencies import get_cached_query_service, get_document_service
from main import app
from tests.unit.test_cache_layer import make_query_result


@pytest.mark.isolation
@pytest.mark.parametrize("value", ["*", "a:b", "a?", "[ab]", "a" * 65, "a b"])
def test_invalid_identifier(client, value):
    assert client.get("/logs", headers={"X-User-Id": value}).status_code == 401


@pytest.mark.isolation
def test_duplicate_headers(client):
    assert client.get("/logs", headers=[("X-User-Id", "a"), ("X-User-Id", "b")]).status_code == 401


@pytest.mark.isolation
def test_header_scope_only(client, unique_user_id, monkeypatch):
    service = MagicMock()
    service.query.return_value = make_query_result(user_id=unique_user_id)
    monkeypatch.setitem(app.dependency_overrides, get_cached_query_service, lambda: service)
    headers = {"X-User-Id": unique_user_id}
    other = unique_user_id + "_other"
    assert client.post("/query", headers=headers, json={"query": "  "}).status_code == 422
    assert (
        client.post("/query", headers=headers, json={"query": "q", "user_id": other}).status_code
        == 200
    )
    assert service.query.call_args.kwargs["user_id"] == unique_user_id
    upload = MagicMock()
    monkeypatch.setitem(app.dependency_overrides, get_document_service, lambda: upload)
    from app.models.exceptions import EmptyDocumentError

    upload.ingest.side_effect = EmptyDocumentError("empty")
    response = client.post(
        "/upload-doc",
        headers=headers,
        files={"file": ("test.csv", b"column")},
        data={"file_type": "csv", "user_id": other},
    )
    assert response.status_code == 400
    assert upload.ingest.call_args.kwargs["user_id"] == unique_user_id


def test_known_p0_unverified_header_selects_another_tenant(client, unique_user_id):
    """Characterize impersonation separately from the isolation gate until identity is verified."""
    for claimed in (unique_user_id, unique_user_id + "_other"):
        response = client.get("/logs", headers={"X-User-Id": claimed})
        assert response.status_code == 200
        assert response.json()["user_id"] == claimed
