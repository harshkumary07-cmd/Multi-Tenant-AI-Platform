"""
ChromaDB repository -- all vector database operations.

This is the only file that reads from and writes to ChromaDB.
No other module accesses the ChromaDB collection directly.

Tenant isolation contract:
    Every public method requires user_id as a non-optional parameter
    with no default value. This structural enforcement means it is
    impossible to call any method without a user_id -- a TypeError
    fires at call time if the argument is omitted.

    Every read operation applies: where={"user_id": {"$eq": user_id}}
    Every write operation includes user_id in chunk metadata.
    Every delete requires BOTH user_id AND doc_id.

Public methods (exactly four):
    add_chunks(user_id, doc_id, chunks)          -> None
    search_chunks(user_id, query_embedding, top_k) -> list[ChunkResult]
    delete_document(user_id, doc_id)             -> int
    count_documents(user_id)                     -> int

Error handling:
    All ChromaDB exceptions are caught and re-raised as VectorStoreError.
    Callers never see chromadb-specific exceptions.
"""

import hashlib
import json
from datetime import datetime
from typing import Any

from chromadb import Collection

from app.logging.logger import get_logger
from app.models.chunk import Chunk, ChunkResult
from app.models.document import DocumentRecord
from app.models.exceptions import VectorStoreError
from app.vectorstore.tenant import (
    CHUNK_INDEX_FIELD,
    DOC_ID_FIELD,
    SOURCE_FIELD,
    USER_ID_FIELD,
    build_chunk_metadata,
)

logger = get_logger(__name__)

WRITE_BATCH_SIZE = 100


class ChromaRepository:
    """
    Tenant-isolated ChromaDB data access layer.

    All four public methods require user_id as a mandatory first argument.
    No method has a default value for user_id.
    """

    def __init__(self, collection: Collection, model: str = "all-MiniLM-L6-v2") -> None:
        self._collection = collection
        self._model = model

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    def add_chunks(
        self,
        user_id: str,
        doc_id: str,
        chunks: list[Chunk],
    ) -> None:
        """
        Store embedded chunks in ChromaDB in batches.

        All chunks must have embeddings populated.
        Not atomic -- caller must call delete_document() on failure.

        Raises:
            ValueError:       If any chunk has an empty embedding vector.
            VectorStoreError: If ChromaDB raises any exception.
        """
        if not chunks:
            logger.debug(
                "add_chunks called with empty list -- no-op",
                extra={"user_id": user_id, "doc_id": doc_id},
            )
            return

        for chunk in chunks:
            if chunk.user_id != user_id or chunk.doc_id != doc_id:
                raise ValueError("Chunk ownership mismatch")
            if not chunk.has_embedding():
                raise ValueError(
                    f"Chunk {chunk.chunk_id} has no embedding vector. "
                    "Call embedding_service.embed() before add_chunks()."
                )

        total = len(chunks)
        stored = 0

        try:
            # List visibility is keyed to chunk zero. Publish that batch last.
            for batch_start in reversed(range(0, total, WRITE_BATCH_SIZE)):
                batch = chunks[batch_start : batch_start + WRITE_BATCH_SIZE]

                self._collection.add(
                    ids=[f"{user_id}:{c.chunk_id}" for c in batch],
                    embeddings=[c.embedding for c in batch],  # type: ignore[arg-type]
                    documents=[c.text for c in batch],
                    metadatas=[  # type: ignore[arg-type]
                        {
                            **c.provenance,
                            **build_chunk_metadata(
                                user_id=user_id,
                                doc_id=doc_id,
                                chunk_index=c.chunk_index,
                                source=c.source,
                            ),
                        }
                        for c in batch
                    ],
                )
                stored += len(batch)

        except Exception as exc:
            raise VectorStoreError(f"Failed to store chunks for doc_id='{doc_id}': {exc}") from exc

        logger.info(
            "chunks stored",
            extra={
                "event": "CHUNKS_STORED",
                "user_id": user_id,
                "doc_id": doc_id,
                "chunks_stored": stored,
            },
        )

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def search_chunks(
        self,
        user_id: str,
        query_embedding: list[float],
        top_k: int,
    ) -> list[ChunkResult]:
        """
        Search for the top_k most similar chunks for this user.

        The user_id filter is applied before distance computation.

        Returns:
            list[ChunkResult]: Chunks sorted by similarity score descending.
                               Empty list if the collection has no vectors.

        Raises:
            VectorStoreError: If ChromaDB raises any exception.
        """
        try:
            total_count = self._collection.count()
            if total_count == 0:
                return []

            raw: dict[str, Any] = self._collection.query(  # type: ignore[assignment]
                query_embeddings=[query_embedding],  # type: ignore[arg-type]
                n_results=min(top_k, total_count),
                where={USER_ID_FIELD: {"$eq": user_id}},  # type: ignore[arg-type]
                include=["documents", "metadatas", "distances"],
            )

        except Exception as exc:
            raise VectorStoreError(
                f"Similarity search failed for user_id='{user_id}': {exc}"
            ) from exc

        chunk_results: list[ChunkResult] = []

        ids: list[str] = (raw.get("ids") or [[]])[0]
        documents: list[str] = (raw.get("documents") or [[]])[0]
        metadatas: list[dict[str, Any]] = (raw.get("metadatas") or [[]])[0]
        distances: list[float] = (raw.get("distances") or [[]])[0]

        for chunk_id, text, metadata, distance in zip(
            ids, documents, metadatas, distances, strict=False
        ):
            if (
                not metadata
                or metadata.get(USER_ID_FIELD) != user_id
                or not metadata.get(DOC_ID_FIELD)
            ):
                continue
            if metadata.get("embedding_model", "all-MiniLM-L6-v2") != self._model:
                raise VectorStoreError("Incompatible embedding model in collection")
            score = float(1.0 - distance)
            chunk_results.append(
                ChunkResult(
                    chunk_id=str(chunk_id).removeprefix(f"{user_id}:"),
                    doc_id=str(metadata.get(DOC_ID_FIELD, "")),
                    source=str(metadata.get(SOURCE_FIELD, "")),
                    chunk_index=int(metadata.get(CHUNK_INDEX_FIELD, 0)),
                    text=str(text),
                    score=score,
                    page_number=int(metadata["page_number"]) if "page_number" in metadata else None,
                    owner=user_id,
                    table_rows=metadata.get("table_rows"),
                    strategy=metadata.get("chunk_strategy"),
                    method=metadata.get("method"),
                    warnings=str(metadata.get("warnings", "[]")),
                    element_kind=str(metadata["element_kind"])
                    if "element_kind" in metadata
                    else None,
                )
            )

        logger.debug(
            "similarity search complete",
            extra={
                "event": "SIMILARITY_SEARCH",
                "user_id": user_id,
                "top_k": top_k,
                "results_returned": len(chunk_results),
                "top_score": round(chunk_results[0].score, 4) if chunk_results else None,
            },
        )

        return chunk_results

    # ------------------------------------------------------------------
    # Delete
    # ------------------------------------------------------------------

    def delete_document(
        self,
        user_id: str,
        doc_id: str,
    ) -> int:
        """
        Delete all chunks for the given user + document.

        A doc_id from another user's namespace silently returns 0.

        Returns:
            int: Number of chunks deleted. 0 if none found.

        Raises:
            VectorStoreError: If ChromaDB raises any exception.
        """
        try:
            existing: dict[str, Any] = self._collection.get(  # type: ignore[assignment]
                where={  # type: ignore[arg-type]
                    "$and": [
                        {USER_ID_FIELD: {"$eq": user_id}},
                        {DOC_ID_FIELD: {"$eq": doc_id}},
                    ]
                },
                include=[],
            )
            chunk_ids: list[str] = existing.get("ids", [])

            if not chunk_ids:
                return 0

            self._collection.delete(
                ids=chunk_ids,
                where={
                    "$and": [{USER_ID_FIELD: {"$eq": user_id}}, {DOC_ID_FIELD: {"$eq": doc_id}}]
                },
            )
            count = len(chunk_ids)

            logger.info(
                "document deleted",
                extra={
                    "event": "DOCUMENT_DELETED",
                    "user_id": user_id,
                    "doc_id": doc_id,
                    "chunks_deleted": count,
                },
            )
            return count

        except Exception as exc:
            raise VectorStoreError(
                f"Failed to delete doc_id='{doc_id}' for user_id='{user_id}': {exc}"
            ) from exc

    # ------------------------------------------------------------------
    # Count
    # ------------------------------------------------------------------

    def find_duplicate(self, user_id: str, fingerprint: str) -> DocumentRecord | None:
        """A complete set under this tenant is required, even after interrupted writes."""
        try:
            raw = self._collection.get(
                where={
                    "$and": [
                        {USER_ID_FIELD: {"$eq": user_id}},
                        {"fingerprint": {"$eq": fingerprint}},
                    ]
                },
                include=["metadatas"],
            )
            groups: dict[str, list[dict[str, Any]]] = {}
            for meta in raw["metadatas"] or []:
                if meta.get(USER_ID_FIELD) != user_id or meta.get("fingerprint") != fingerprint:
                    raise ValueError("Unexpected owner")
                groups.setdefault(str(meta[DOC_ID_FIELD]), []).append(meta)
            for doc_id, group in groups.items():
                item = group[0]
                if len(group) == item["total_chunks"] and {
                    m[CHUNK_INDEX_FIELD] for m in group
                } == set(range(len(group))):
                    return DocumentRecord(
                        doc_id,
                        user_id,
                        item[SOURCE_FIELD],
                        item["file_type"],
                        len(group),
                        duplicate=True,
                        page_count=int(item["page_count"]),
                        warnings=json.loads(item["warnings"]),
                        uploaded_at=datetime.fromisoformat(item["uploaded_at"]),
                    )
            return None
        except Exception as exc:
            raise VectorStoreError("Duplicate lookup failed") from exc

    def lexical_snapshot(self, user_id: str, vector: list[float], model: str) -> list[ChunkResult]:
        """Bounded read on cache miss. Never compute statistics across tenants."""
        try:
            raw = self._collection.get(
                where={USER_ID_FIELD: {"$eq": user_id}},
                limit=1025,
                include=["documents", "metadatas", "embeddings"],
            )
            if len(raw["ids"]) > 1024:
                raise ValueError("Tenant exceeds lexical budget")
            out = []
            for key, text, m, v in zip(
                raw["ids"], raw["documents"], raw["metadatas"], raw["embeddings"], strict=True
            ):
                if (
                    not key.startswith(user_id + ":")
                    or m[USER_ID_FIELD] != user_id
                    or not isinstance(m[DOC_ID_FIELD], str)
                    or not m[DOC_ID_FIELD].strip()
                    or not isinstance(m[SOURCE_FIELD], str)
                    or not m[SOURCE_FIELD].strip()
                    or not isinstance(m[CHUNK_INDEX_FIELD], int)
                    or isinstance(m[CHUNK_INDEX_FIELD], bool)
                    or m[CHUNK_INDEX_FIELD] < 0
                    or not isinstance(text, str)
                    or not text.strip()
                    or m.get("embedding_model", "all-MiniLM-L6-v2") != model
                    or len(v) != len(vector)
                ):
                    raise ValueError("Incompatible snapshot")
                score = sum(float(a) * b for a, b in zip(v, vector, strict=True))
                out.append(
                    ChunkResult(
                        key.removeprefix(user_id + ":"),
                        m[DOC_ID_FIELD],
                        m[SOURCE_FIELD],
                        int(m[CHUNK_INDEX_FIELD]),
                        text,
                        max(-1.0, min(1.0, score)),
                        m.get("page_number"),
                        m.get("element_kind"),
                        table_rows=m.get("table_rows"),
                        strategy=m.get("chunk_strategy"),
                        owner=user_id,
                        method=m.get("method"),
                        warnings=str(m.get("warnings", "[]")),
                    )
                )
            return out
        except Exception as exc:
            raise VectorStoreError("Tenant lexical snapshot unavailable") from exc

    def document_revision(self, user_id: str) -> str:
        """Fingerprint immutable chunk IDs. Uploads always allocate fresh document IDs."""
        try:
            rows = self._collection.get(where={USER_ID_FIELD: {"$eq": user_id}}, include=[])
            ids = sorted(rows["ids"])
            if any(not key.startswith(user_id + ":") for key in ids):
                raise ValueError("Unexpected chunk owner")
            return hashlib.sha256("\0".join(ids).encode()).hexdigest()
        except Exception as exc:
            raise VectorStoreError("Unable to verify document revision") from exc

    def verify_deleted(self, tenant: str, doc_id: str) -> None:
        """A successful client call alone does not prove all chunks were removed."""
        try:
            remaining = self._collection.get(
                where={"$and": [{USER_ID_FIELD: {"$eq": tenant}}, {DOC_ID_FIELD: {"$eq": doc_id}}]},
                limit=1,
                include=[],
            )
            if remaining["ids"] == []:
                return
        except Exception:
            raise VectorStoreError("Deletion verification unavailable") from None
        raise VectorStoreError("Document deletion incomplete")

    def document_page(self, tenant: str, offset: int, limit: int) -> list[dict[str, Any]]:
        """Only chunk zero represents a document. Never read text or legacy collections."""
        try:
            result = self._collection.get(
                where={"$and": [{USER_ID_FIELD: {"$eq": tenant}}, {CHUNK_INDEX_FIELD: {"$eq": 0}}]},
                offset=offset,
                limit=limit,
                include=["metadatas"],
            )
            page = []
            for key, meta in zip(result["ids"], result["metadatas"] or [], strict=True):
                if (
                    not meta
                    or meta.get(USER_ID_FIELD) != tenant
                    or key != f"{tenant}:{meta[DOC_ID_FIELD]}_chunk_000"
                ):
                    raise ValueError
                page.append(dict(meta))
            return page
        except Exception:
            raise VectorStoreError("Document listing unavailable") from None

    def count_documents(self, user_id: str) -> int:
        """
        Count distinct documents stored for this user.

        Used by Router Agent to decide DIRECT vs RETRIEVE.

        Returns:
            int: Number of distinct doc_id values. 0 if none.

        Raises:
            VectorStoreError: If ChromaDB raises any exception.
        """
        try:
            result: dict[str, Any] = self._collection.get(  # type: ignore[assignment]
                where={USER_ID_FIELD: {"$eq": user_id}},  # type: ignore[arg-type]
                include=["metadatas"],
            )
            metadatas: list[dict[str, Any]] = result.get("metadatas") or []
            doc_ids = {
                str(m.get(DOC_ID_FIELD, ""))
                for m in metadatas
                if m and m.get(USER_ID_FIELD) == user_id and m.get(DOC_ID_FIELD)
            }
            count = len(doc_ids)

            logger.debug(
                "document count",
                extra={"user_id": user_id, "document_count": count},
            )
            return count

        except Exception as exc:
            raise VectorStoreError(
                f"Failed to count documents for user_id='{user_id}': {exc}"
            ) from exc
