"""Offline acceptance. Deterministic doubles here, real models in evaluate_retrieval."""

import math
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.config.settings import Settings
from app.models.chunk import ChunkResult
from app.models.exceptions import FileTooLargeError, VectorStoreError
from app.rag.context_assembler import assemble_context
from app.repositories.chroma_repository import ChromaRepository
from app.services import retrieval as r
from app.services.chunking_service import passages
from app.services.document_service import DocumentService
from app.services.query_service import QueryService
from scripts.evaluate_retrieval import score

pytestmark = pytest.mark.integration


def settings(**kw):
    return Settings(_env_file=None, **kw)


def row(key, text, similarity=0.4):
    return ChunkResult(key, "doc", "source", 0, text, similarity, 2, "paragraph")


class Characters:
    def num_special_tokens_to_add(self):
        return 2

    def __call__(self, text, **kwargs):
        return {"offset_mapping": [(i, i + 1) for i in range(len(text))]}


model = SimpleNamespace(tokenizer=Characters(), max_seq_length=70)


@pytest.mark.parametrize("strategy", ["token", "structure"])
def test_boundaries(strategy):
    text = "Line 00043 45 kg. " * 60
    pieces = list(passages(text, "paragraph", settings(CHUNK_STRATEGY=strategy), model))
    assert len(pieces) > 1 and all(len(p) <= 68 for p in pieces)
    assert all("00043" in p for p in pieces[:-1])


def test_table():
    text = '["id","kg"]\n' + "\n".join(f'["00{i}","1.20"]' for i in range(12))
    s = settings(CHUNK_STRATEGY="structure")
    pieces = list(passages(text, "table", s, model))
    assert len(pieces) > 1 and all(p.startswith('["id","kg"]\n') for p in pieces)
    assert [line for p in pieces for line in p.splitlines()[1:]] == text.splitlines()[1:]
    with pytest.raises(FileTooLargeError):
        list(passages(text + "z" * 200, "table", s, model))


def test_lexical_math_and_ties():
    a, b, c = row("a", "AX-004"), row("b", "AX-040"), row("c", "ax-004")
    assert r.bm25("Ax-004", [c, b, a], 2) == [a, c]
    assert r.bm25("missing", [a], 1) == r.bm25("", [b], 1) == []
    assert r.terms("C++ 003 21.50 -$12.30") == ["c++", "003", "21.50", "-$12.30"]
    assert r.fuse([[a, a, b], [b, c], []], 10) == [(b, 1 / 12 + 1 / 11), (a, 1 / 11), (c, 1 / 12)]
    assert r.fuse([], 1) == []


def test_order_and_provenance():
    a, b = row("a", "a", 0.2), row("b", "b", 0.8)
    assert assemble_context([a, b], 0, preserve_order=True).chunks_used == [a, b]
    assert assemble_context([a, b], 0).chunks_used == [b, a]
    assert r.fuse([[a], [a, b]], 1)[0][0].page_number == 2


def test_gate():
    a, b = row("a", "code DX-07"), row("b", "pressure 14 bar")
    assert not r.select("DX-08 pressure", [a, b], 2, 0.4)
    assert r.select("DX-07 pressure", [a, a, b], 3, 0.5) == [a, b]
    assert not r.select("", [a], 5, 0)


@pytest.mark.parametrize(
    "key,value",
    [
        ("CHUNK_STRATEGY", "token"),
        ("SEARCH_MODE", "bm25"),
        ("RRF_K", 50),
        ("LOCAL_RERANKER", "tmp"),
        ("RERANK_MINIMUM", 0.7),
        ("LLM_MODEL_NAME", "other"),
        ("SEARCH_FLOOR", 0.56),
    ],
)
def test_fingerprint(key, value):
    s = settings()
    assert r.fingerprint(s) != r.fingerprint(s.model_copy(update={key: value}))


def test_optional_reranker(monkeypatch):
    rows = [row("a", "apple"), row("b", "banana")]
    fake = Mock()
    fake.tokenizer.model_max_length = 512
    fake.tokenizer.return_value = {"input_ids": [1, 2]}
    fake.predict.return_value = [0.2, 0.7]
    monkeypatch.setattr(r, "_encoder", lambda _: fake)
    assert r.rerank("fruit", rows, "model") == rows[::-1]
    assert r.rerank("fruit", rows, "model", 0.8) == []
    fake.predict.side_effect = RuntimeError()
    assert r.rerank("fruit", rows, "model") == rows
    with pytest.raises(VectorStoreError):
        r.rerank("fruit", rows, "model", 0.1)


def test_metrics():
    a, b = row("a", "first"), row("b", "second")
    m = score("doc", ["first", "second"], [a, a, b], 3)
    assert m["recall"] == m["complete"] == 1 and m["precision"] == 2 / 3
    assert m["ndcg"] == (1 + 1 / math.log2(4)) / 2
    assert score("doc", ["first"], [], 1)["reject"] == 1
    assert score("doc", [], [a], 1) == {"negative_accept": 1}


@pytest.mark.parametrize("mode", ["dense", "bm25", "hybrid"])
def test_live_snapshot_lifecycle(mode, chroma_collection, monkeypatch):
    v = [1.0] + [0.0] * 383

    def embed(chunks, batch_size):
        for c in chunks:
            c.embedding = v

    monkeypatch.setattr("app.services.document_service.embed_chunks", embed)
    monkeypatch.setattr("app.services.document_service.get_embedding_model", lambda: model)
    repo = ChromaRepository(chroma_collection)
    s = settings(SEARCH_MODE=mode, CHUNK_STRATEGY="structure")
    service = DocumentService(repo, s)

    def upload(owner, value):
        return service.ingest(owner, ("manual\nRelay code " + value + ".").encode(), "x.csv", "csv")

    def read():
        return r.retrieve(ChromaRepository(chroma_collection), "left", "relay", v, s, 5)

    first = upload("left", "001")
    rev = repo.document_revision("left")
    assert upload("left", "001").duplicate
    assert not upload("right", "001").duplicate
    upload("right", "003")
    assert repo.document_revision("left") == rev
    with ThreadPoolExecutor(2) as pool:
        job = pool.submit(upload, "left", "002")
        assert all(x.doc_id != first.doc_id or "001" in x.text for x in read())
        updated = job.result()
    assert {x.doc_id for x in read()} == {first.doc_id, updated.doc_id}
    assert repo.document_revision("left") != rev
    repo.delete_document("left", first.doc_id)
    assert [x.doc_id for x in read()] == [updated.doc_id]
    assert read()[0].page_number == 1


def test_no_evidence(monkeypatch):
    monkeypatch.setattr("app.services.query_service.embed_single", lambda _: [1.0])
    repo = Mock()
    repo.search_chunks.return_value = [row("a", "some text", 0.1)]
    llm = Mock()
    service = QueryService(repo, llm, settings(SEARCH_MODE="dense", SEARCH_FLOOR=0.5))
    assert service.query("alpha", "missing").answer is None
    llm.generate.assert_not_called()


def test_snapshot_rejects_foreign():
    db = Mock()
    db.get.return_value = dict(
        ids=["b:key"], documents=["foreign"], metadatas=[{"user_id": "b"}], embeddings=[[1.0]]
    )
    with pytest.raises(VectorStoreError):
        ChromaRepository(db).lexical_snapshot("a", [1.0], "all-MiniLM-L6-v2")


def test_legacy_and_mismatched_model():
    db = Mock()
    meta = {"user_id": "a", "doc_id": "x"}
    db.count.return_value = 1
    db.query.return_value = dict(
        ids=[["a:key"]], documents=[["legacy"]], metadatas=[[meta]], distances=[[0.3]]
    )
    repo = ChromaRepository(db)
    assert repo.search_chunks("a", [1.0], 1)[0].score == pytest.approx(0.7)
    meta["embedding_model"] = "foreign-model"
    with pytest.raises(VectorStoreError):
        repo.search_chunks("a", [1.0], 1)


def test_oversized_context_no_llm(monkeypatch):
    monkeypatch.setattr("app.services.query_service.embed_single", lambda _: [1.0])
    repo = Mock()
    repo.search_chunks.return_value = [row("a", "x" * 9000)]
    provider = Mock()
    result = QueryService(repo, provider, settings()).query("a", "lookup")
    assert result.answer is None
    provider.generate.assert_not_called()


def test_guard_explicit_identifier():
    repo = Mock()
    repo.search_chunks.return_value = [row("a", "balance AX-007", 0.95)]
    s = settings(SEARCH_MODE="dense", SEARCH_FLOOR=0.25)
    assert r.retrieve(repo, "alpha", "balance AX-008", [1.0], s, 5) == []
    assert r.retrieve(repo, "alpha", "balance AX-007", [1.0], s, 5)


@pytest.mark.parametrize("floor", [0.0, 0.9])
def test_degraded_response_never_cached(floor, monkeypatch):
    from app.services.cached_query_service import CachedQueryService
    from app.services.llm_service import LocalProvider

    monkeypatch.setattr("app.services.query_service.embed_single", lambda _: [1.0])
    repo = Mock()
    repo.search_chunks.return_value = [row("a", "pump rating", 0.65)]
    s = settings(SEARCH_MODE="dense", SEARCH_FLOOR=floor, LOCAL_RERANKER="test")
    model = Mock()
    model.tokenizer.model_max_length = 512
    model.tokenizer.return_value = {"input_ids": [1, 2]}
    model.predict.side_effect = [RuntimeError("offline"), [0.85]]
    monkeypatch.setattr(r, "_encoder", lambda _: model)
    cache = Mock()
    cache.get.return_value = None
    service = CachedQueryService(QueryService(repo, LocalProvider("local", "", 5), s), cache)
    first = service.query("alpha", "pump")
    assert not first.cacheable and (first.answer is None) == bool(floor)
    cache.set_result.assert_not_called()
    recovered = service.query("alpha", "pump")
    assert recovered.cacheable and model.predict.call_count == 2
    cache.set_result.assert_called_once_with("alpha", "pump", recovered)


def test_lexical_limit_and_metadata():
    db = Mock()
    repo = ChromaRepository(db)

    def read():
        return repo.lexical_snapshot("tenant", [1.0], "all-MiniLM-L6-v2")

    meta = dict(user_id="tenant", source="file", doc_id="d", chunk_index=0)
    db.get.return_value = dict(
        ids=[f"tenant:{i}" for i in range(1024)],
        metadatas=[meta] * 1024,
        documents=["evidence"] * 1024,
        embeddings=[[1.0]] * 1024,
    )
    assert len(read()) == 1024
    assert db.get.call_args.kwargs["limit"] == 1025
    assert db.get.call_args.kwargs["where"] == {"user_id": {"$eq": "tenant"}}
    for values in db.get.return_value.values():
        values.append(values[0])
    with pytest.raises(VectorStoreError):
        read()
    for values in db.get.return_value.values():
        values.pop()
    for bad in [
        dict(source=None),
        dict(doc_id=" "),
        dict(chunk_index=-1),
        dict(user_id="other"),
        dict(embedding_model="other"),
    ]:
        db.get.return_value["metadatas"][0] = {**meta, **bad}
        with pytest.raises(VectorStoreError):
            read()


def test_unapproved_snapshot_rejected(tmp_path):
    for name in (
        "config.json",
        "model.safetensors",
        "special_tokens_map.json",
        "tokenizer.json",
        "tokenizer_config.json",
        "vocab.txt",
    ):
        (tmp_path / name).write_bytes(b"invalid")
    with pytest.raises(ValueError, match="revision"):
        r._encoder(str(tmp_path))
