"""Real CSV parsing, splitting and in-memory storage with deterministic vectors."""

import pytest

from app.config.settings import Settings
from app.repositories.chroma_repository import ChromaRepository
from app.services.document_service import DocumentService


@pytest.mark.integration
def test_modified_uploads_are_distinct(chroma_collection, unique_user_id, monkeypatch):
    def embed(chunks, batch_size):
        for chunk in chunks:
            chunk.embedding = [1.0] + [0.0] * 383
        return chunks

    monkeypatch.setattr("app.services.document_service.embed_chunks", embed)
    repo = ChromaRepository(chroma_collection)
    service = DocumentService(repo, Settings())
    payload = b"manual\nRecord radio inspections before leaving the station."
    first = service.ingest(unique_user_id, payload, "radio.csv", "csv")
    repeated = service.ingest(unique_user_id, payload, "radio.csv", "csv")
    assert repeated.duplicate and repeated.doc_id == first.doc_id
    second = service.ingest(unique_user_id, payload + b" Updated.", "radio.csv", "csv")
    assert first.doc_id != second.doc_id
    assert repo.count_documents(unique_user_id) == 2
    assert repo.delete_document(unique_user_id, first.doc_id) == first.chunks_stored
    assert repo.count_documents(unique_user_id) == 1
