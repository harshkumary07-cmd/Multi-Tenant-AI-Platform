"""
Document ingestion service.

Orchestrates the complete synchronous ingestion pipeline:
    validate → parse → chunk → embed → store → invalidate cache

This service is the single entry point for document upload processing.
Route handlers (Module 9) call ingest() and return its result as the
HTTP 201 response. The service never touches HTTP directly.

Pipeline stages:
    1. validate_upload()   -- file size, declared type, magic bytes
    2. parse()             -- extract text via document parsers
    3. chunk_text()        -- split text into Chunk objects
    4. embed_chunks()      -- attach embedding vectors to chunks
    5. repository.add_chunks() -- write to ChromaDB in batches
    6. cache invalidation  -- clear user's cached query results (Module 8)

Partial write cleanup:
    If any stage after ChromaDB writes have begun raises an exception,
    repository.delete_document() is called to remove any partial data.
    This ensures the ChromaDB collection never contains orphaned chunks
    from a failed ingestion.

    The cleanup itself runs in a try/except -- a cleanup failure is
    logged at ERROR level but the original exception is still re-raised.
    An operator must manually verify and clean orphaned chunks if the
    cleanup step fails.

Dependency injection:
    DocumentService accepts ChromaRepository as a constructor argument.
    This makes it independently testable -- tests inject a mock repository
    without needing a running ChromaDB instance.
"""

import csv
import hashlib
import io
import json
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING, Literal

from app.config.settings import Settings
from app.logging.logger import get_logger
from app.logging.timing import LatencyTracker
from app.models.chunk import Chunk
from app.models.document import DocumentRecord
from app.models.exceptions import (
    CorruptFileError,
    EmptyDocumentError,
    FileTooLargeError,
    InvalidFileTypeError,
)
from app.rag.parsers.csv_parser import parse_csv
from app.rag.parsers.pdf_parser import Extraction, parse_pdf
from app.repositories.chroma_repository import ChromaRepository
from app.runtime import remaining
from app.services.auth_service import AuthService
from app.services.chunking_service import chunk_text, passages
from app.services.embedding_service import embed_chunks, get_embedding_model
from app.telemetry import mark, timed
from app.vectorstore.tenant import build_chunk_id

if TYPE_CHECKING:
    from app.cache.cache_service import CacheService

logger = get_logger(__name__)

ALLOWED_TYPES: frozenset[str] = frozenset({"pdf", "csv", "png", "jpeg"})
_LOCKS = [threading.Lock() for _ in range(64)]
_WORK = threading.BoundedSemaphore(2)

# PDF magic bytes used for secondary validation
_PDF_MAGIC = b"%PDF-"


def _generate_doc_id() -> str:
    """Generate a unique document identifier. Format: 'doc_<32hex>'."""
    return f"doc_{uuid.uuid4().hex}"


def validate_upload(
    file_bytes: bytes,
    filename: str,
    declared_type: str,
    max_size_mb: int,
) -> Literal["pdf", "csv", "png", "jpeg"]:
    """
    Validate an uploaded file before parsing begins.

    Checks file size, declared type, and magic bytes. Returns the
    validated file type on success.

    Args:
        file_bytes:    Raw file bytes.
        filename:      Original filename.
        declared_type: Type declared in the form field (PDF, CSV, PNG or JPEG).
        max_size_mb:   Maximum allowed file size in megabytes.

    Returns:
        Literal["pdf", "csv","png","jpeg"]: The validated file type.

    Raises:
        FileTooLargeError:    If file_bytes exceeds max_size_mb.
        InvalidFileTypeError: If declared_type is unsupported,
                              or if the file's magic bytes contradict
                              the declared type.
    """
    # Size check first -- avoids reading large files into memory for type checks
    max_bytes = max_size_mb * 1024 * 1024
    if len(file_bytes) > max_bytes:
        raise FileTooLargeError(
            f"'{filename}' is {len(file_bytes) / (1024*1024):.1f}MB which exceeds "
            f"the {max_size_mb}MB limit. "
            "Split the file into smaller parts and upload each separately."
        )

    # Type check
    if not file_bytes:
        raise EmptyDocumentError("Empty upload")
    if (
        not filename
        or filename in {".", ".."}
        or len(filename) > 255
        or PureWindowsPath(filename).name != filename
        or ":" in filename
        or any(ord(c) < 32 for c in filename)
    ):
        raise InvalidFileTypeError("Unsafe filename")
    declared_lower = declared_type.lower()
    if declared_lower == "jpg":
        declared_lower = "jpeg"
    if declared_lower not in ALLOWED_TYPES:
        raise InvalidFileTypeError("File type not supported. Accepted types: pdf, csv, png, jpeg.")
    ext = PureWindowsPath(filename).suffix.lower()
    if ext and ext != "." + declared_lower and not (declared_lower == "jpeg" and ext == ".jpg"):
        raise InvalidFileTypeError("Mismatched extension")
    signatures = {"pdf": _PDF_MAGIC, "png": b"\x89PNG\r\n\x1a\n", "jpeg": b"\xff\xd8\xff"}
    detected = next((k for k, v in signatures.items() if file_bytes.startswith(v)), "csv")
    if detected != declared_lower or (
        detected == "csv" and file_bytes.startswith((b"PK\x03\x04", b"GIF8", b"MZ\x90"))
    ):
        raise InvalidFileTypeError("File magic bytes mismatch")
    return declared_lower  # type: ignore[return-value]


class DocumentService:
    """
    Orchestrates the document ingestion pipeline.

    Accepts raw file bytes and produces a DocumentRecord after all chunks
    are confirmed stored in ChromaDB.

    Args:
        repository:    ChromaRepository instance for vector storage.
        settings:      Application settings for chunk size, model name, etc.
        cache_service: Optional CacheService. When provided, all cached query
                       results for the uploading user are invalidated after
                       successful ingestion so subsequent queries use the
                       freshly stored content. When absent, invalidation is
                       skipped silently (backward compatible with M1-M7 tests).
    """

    def __init__(
        self,
        repository: ChromaRepository,
        settings: Settings,
        cache_service: "CacheService | None" = None,
    ) -> None:
        self._repository = repository
        self._settings = settings
        self._cache_service = cache_service

    def delete_owned(self, auth: AuthService, token: str, doc_id: str) -> int:
        """Internal owner-only deletion. Rollback remains scoped to the new upload."""
        tenant_id = auth.authorize(token, "delete").tenant_id
        deleted = self._repository.delete_document(tenant_id, doc_id)
        if deleted and self._cache_service is not None:
            self._cache_service.invalidate_user_cache(tenant_id)
        return deleted

    def ingest(
        self,
        user_id: str,
        file_bytes: bytes,
        filename: str,
        declared_type: str,
    ) -> DocumentRecord:
        """
        Run the complete ingestion pipeline for an uploaded file.

        Synchronous: returns only after all chunks are stored in ChromaDB.
        On any failure after writes have begun, attempts to clean up
        partial writes via delete_document().

        Args:
            user_id:       Tenant identifier.
            file_bytes:    Raw bytes of the uploaded file.
            filename:      Original filename.
            declared_type: File type declared by the client (PDF, CSV, PNG or JPEG).

        Returns:
            DocumentRecord: Completed ingestion result with doc_id and
                            chunks_stored count.

        Raises:
            FileTooLargeError:    File exceeds configured size limit.
            InvalidFileTypeError: Unsupported or mismatched file type.
            CorruptFileError:     Parser cannot read the file.
            EmptyDocumentError:   No usable text after parsing/chunking.
            EmbeddingFailedError: Embedding model raised an error.
            VectorStoreError:     ChromaDB write failed.
        """
        file_type = validate_upload(
            file_bytes, filename, declared_type, self._settings.MAX_UPLOAD_SIZE_MB
        )
        fingerprint = hashlib.sha256(file_bytes).hexdigest()
        stripe = hash((user_id, fingerprint)) % len(_LOCKS)
        with _LOCKS[stripe], _WORK:
            existing = self._repository.find_duplicate(user_id, fingerprint)
            if isinstance(existing, DocumentRecord):
                return existing
            return self._store(user_id, file_bytes, filename, file_type, fingerprint)

    def _store(
        self,
        user_id: str,
        file_bytes: bytes,
        filename: str,
        file_type: Literal["pdf", "csv", "png", "jpeg"],
        fingerprint: str,
    ) -> DocumentRecord:
        tracker = LatencyTracker()
        doc_id = _generate_doc_id()
        writes_started = False

        logger.info(
            "ingestion started",
            extra={
                "event": "INGESTION_START",
                "user_id": user_id,
                "doc_id": doc_id,
                "file_size_bytes": len(file_bytes),
            },
        )

        try:
            # ----------------------------------------------------------
            # Stage 1: Validate
            # ----------------------------------------------------------
            tracker.checkpoint("validate")

            # ----------------------------------------------------------
            # Stage 2: Parse
            # ----------------------------------------------------------
            units: list[tuple[str, dict[str, str | int | float]]] = []
            warnings: list[str] = []
            page_count = 1
            limits = self._settings if isinstance(self._settings, Settings) else Settings()
            if file_type == "csv":
                if len(file_bytes) > limits.MAX_EXTRACTED_CHARS * 4:
                    raise FileTooLargeError("CSV byte limit exceeded")
                try:
                    count = 0
                    width = 0
                    for row in csv.reader(io.StringIO(file_bytes.decode("latin-1"), newline="")):
                        if not row:
                            continue
                        width = width or len(row)
                        if len(row) > width:
                            raise CorruptFileError("CSV row exceeds header width")
                        count += width
                        if count > limits.MAX_TABLE_CELLS:
                            raise FileTooLargeError("CSV cell budget exceeded")
                except csv.Error:
                    raise CorruptFileError("Invalid CSV") from None
                mark(layout="csv", type="csv")
                with timed("extraction_ms"):
                    value = parse_csv(file_bytes, filename, limits.MAX_EXTRACTED_CHARS)
                if len(value) > limits.MAX_EXTRACTED_CHARS:
                    raise FileTooLargeError("Text budget exceeded")
                units.append((value, {"page_number": 1, "element_kind": "rows", "method": "csv"}))
            else:
                mark(type=file_type)
                with timed("extraction_ms"):
                    parsed = parse_pdf(file_bytes, filename, limits, file_type)
                if isinstance(parsed, Extraction):
                    methods = {page.method for page in parsed.pages}
                    mark(
                        layout="image"
                        if file_type != "pdf"
                        else "digital"
                        if methods == {"native"}
                        else "scanned"
                        if methods == {"ocr"}
                        else "mixed"
                    )
                    durations = [page.ocr_ms for page in parsed.pages if page.ocr_ms is not None]
                    if durations:
                        mark(ocr_ms=sum(durations))
                    warnings = parsed.warnings
                    page_count = len(parsed.pages)
                    for page in parsed.pages:
                        for index, e in enumerate(page.elements):
                            meta: dict[str, str | int | float] = {
                                "page_number": page.number,
                                "element_index": index,
                                "element_kind": e.kind,
                                "method": page.method,
                            }
                            if page.confidence is not None:
                                meta["ocr_mean_confidence"] = page.confidence
                            if e.box:
                                meta["bbox"] = json.dumps(e.box)
                            if e.rows:
                                meta["table_rows"] = len(e.rows)
                            units.append((e.text, meta))
                else:
                    units.append(
                        (
                            parsed,
                            {"page_number": 1, "method": "native", "element_kind": "paragraph"},
                        )
                    )
            tracker.checkpoint("parse")
            chunks: list[Chunk] = []
            parts: Iterator[Chunk]
            for text, metadata in units:
                if limits.CHUNK_STRATEGY != "fixed":
                    parts = (
                        Chunk("", doc_id, user_id, filename, 0, value)
                        for value in passages(
                            text, str(metadata["element_kind"]), limits, get_embedding_model()
                        )
                    )
                else:
                    parts = iter(
                        chunk_text(
                            text,
                            doc_id,
                            user_id,
                            filename,
                            self._settings.CHUNK_SIZE_TOKENS,
                            self._settings.CHUNK_OVERLAP_TOKENS,
                            min_length=1,
                        )
                    )
                for chunk in parts:
                    chunk.chunk_index = len(chunks)
                    chunk.chunk_id = build_chunk_id(doc_id, len(chunks))
                    chunk.provenance = metadata.copy()
                    chunks.append(chunk)
                    if len(chunks) > 4096:
                        raise FileTooLargeError("Chunk budget exceeded")
            if not chunks:
                raise EmptyDocumentError("No usable chunks")
            uploaded = datetime.now(UTC)
            for chunk in chunks:
                chunk.provenance.update(
                    {
                        "fingerprint": fingerprint,
                        "file_type": file_type,
                        "parser": "adaptive-v1",
                        "index_schema": 2,
                        "chunk_strategy": limits.CHUNK_STRATEGY,
                        "chunk_config": f"v1:{limits.CHUNK_SIZE_TOKENS}:{limits.CHUNK_OVERLAP_TOKENS}:{limits.PASSAGE_TOKENS}:{limits.PASSAGE_OVERLAP}",
                        "embedding_model": limits.EMBEDDING_MODEL_NAME,
                        "page_count": page_count,
                        "total_chunks": len(chunks),
                        "warnings": json.dumps(warnings),
                        "uploaded_at": uploaded.isoformat(),
                    }
                )
            tracker.checkpoint("chunk")

            # ----------------------------------------------------------
            # Stage 4: Embed
            # ----------------------------------------------------------
            remaining(120)
            with timed("embedding_ms"):
                embed_chunks(chunks, batch_size=self._settings.EMBEDDING_BATCH_SIZE)
            remaining(120)
            tracker.checkpoint("embed")

            # ----------------------------------------------------------
            # Stage 5: Store
            # ----------------------------------------------------------
            writes_started = True
            with timed("index_ms"):
                self._repository.add_chunks(
                    user_id=user_id,
                    doc_id=doc_id,
                    chunks=chunks,
                )
            tracker.checkpoint("store")

            # ----------------------------------------------------------
            # Stage 6: Cache invalidation (Module 8 wires this)
            # ----------------------------------------------------------
            # ----------------------------------------------------------
            # Stage 6: Cache invalidation
            # ----------------------------------------------------------
            # Invalidate all cached query results for this user so that
            # subsequent queries reflect the newly ingested document.
            # Skipped silently when no cache_service is configured.
            if self._cache_service is not None:
                self._cache_service.invalidate_user_cache(user_id)
            tracker.checkpoint("cache_invalidate")

        except (
            FileTooLargeError,
            InvalidFileTypeError,
            CorruptFileError,
            EmptyDocumentError,
        ):
            # User errors -- do not attempt cleanup (no writes occurred
            # for type/parse errors; chunking fails before writes start)
            raise

        except Exception:
            # Any failure after writes_started requires partial cleanup
            if writes_started:
                logger.error(
                    "ingestion failed after writes started -- cleaning up",
                    extra={
                        "event": "INGESTION_CLEANUP",
                        "user_id": user_id,
                        "doc_id": doc_id,
                    },
                )
                try:
                    deleted = self._repository.delete_document(user_id, doc_id)
                    logger.info(
                        "partial write cleanup complete",
                        extra={
                            "user_id": user_id,
                            "doc_id": doc_id,
                            "chunks_cleaned": deleted,
                        },
                    )
                except Exception as cleanup_exc:
                    logger.error(
                        "partial write cleanup FAILED -- manual intervention required",
                        extra={
                            "user_id": user_id,
                            "doc_id": doc_id,
                            "cleanup_error": type(cleanup_exc).__name__,
                        },
                    )
            raise

        chunks_stored = len(chunks)

        logger.info(
            "ingestion complete",
            extra={
                "event": "INGESTION_COMPLETE",
                "user_id": user_id,
                "doc_id": doc_id,
                "file_type": file_type,
                "chunks_stored": chunks_stored,
                **tracker.to_log_fields(),
            },
        )

        return DocumentRecord(
            doc_id=doc_id,
            user_id=user_id,
            filename=filename,
            file_type=file_type,
            chunks_stored=chunks_stored,
            page_count=page_count,
            warnings=warnings,
            uploaded_at=uploaded,
        )
