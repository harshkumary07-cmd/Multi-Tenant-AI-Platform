from unittest.mock import MagicMock

import pytest

from app.cache.cache_service import CacheService
from app.repositories.chroma_repository import ChromaRepository
from app.services.cached_query_service import CachedQueryService
from tests.unit.test_cache_layer import make_query_result


@pytest.mark.isolation
def test_cache_misdelivery_and_wrong_writer(unique_user_id):
    client = MagicMock()
    cache = CacheService(client, 60, 5)
    other = unique_user_id + "_b"
    result = make_query_result(user_id=unique_user_id)
    cache.set_result(unique_user_id, "q", result)
    client.get.return_value = client.setex.call_args.args[-1]
    assert cache.get(unique_user_id, "q").cache_hit
    assert cache.get(other, "q") is None
    cache.set_result(other, "q", result)
    client.setex.assert_called_once()


@pytest.mark.isolation
@pytest.mark.parametrize("meta", [None, {}, {"doc_id": "d"}, {"user_id": "other", "doc_id": "d"}])
def test_untrusted_vector_result(meta, unique_user_id):
    collection = MagicMock()
    collection.count.return_value = 1
    collection.query.return_value = dict(
        ids=[["c"]], documents=[["foreign"]], metadatas=[[meta]], distances=[[0.0]]
    )
    collection.get.return_value = {"metadatas": [meta]}
    repo = ChromaRepository(collection)
    assert repo.search_chunks(unique_user_id, [1.0], 1) == []
    assert repo.count_documents(unique_user_id) == 0


def test_override_cannot_read_or_poison_default_cache(unique_user_id):
    cache, routed = MagicMock(), MagicMock()
    service = CachedQueryService(routed_service=routed, cache_service=cache)
    assert service.query(unique_user_id, "q", top_k=3) is routed.query.return_value
    cache.get.assert_not_called()
    cache.set_result.assert_not_called()
