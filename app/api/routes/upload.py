"""
Document upload route.

POST /upload-doc -- upload a PDF, CSV, PNG or JPEG document for ingestion.

Synchronous: the full pipeline (parse → chunk → embed → store → cache invalidate)
completes before 201 is returned. A 201 means the document is immediately queryable.

HTTP codes:
    201 Created              -- document successfully ingested
    400 Bad Request          -- invalid file type, corrupt file, or empty document
    401 Unauthorized         -- missing or invalid bearer token
    413 Request Entity Too Large -- file exceeds MAX_UPLOAD_SIZE_MB
    422 Unprocessable Entity -- multipart form missing required fields
    500 Internal Server Error -- embedding failure
    503 Service Unavailable  -- ChromaDB unavailable
"""

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from starlette.concurrency import run_in_threadpool

from app.config.dependencies import get_current_user_id, get_document_service
from app.logging.logger import get_logger
from app.schemas.upload_response import UploadResponse
from app.services.document_service import DocumentService
from app.telemetry import mark, timed

logger = get_logger(__name__)
router = APIRouter()


@router.post(
    "",
    response_model=UploadResponse,
    status_code=201,
    summary="Upload a document for ingestion",
    description=(
        "Accepts PDF, CSV, PNG or JPEG. Synchronous: returns 201 only after all chunks "
        "are confirmed stored in ChromaDB. Cache is invalidated automatically."
    ),
)
async def upload_document(
    request: Request,
    file: UploadFile = File(..., description="PDF, CSV, PNG or JPEG file to ingest."),  # noqa: B008
    file_type: str = Form(..., description="Declared file type: pdf, csv, png or jpeg."),
    user_id: str = Depends(get_current_user_id),
    service: DocumentService = Depends(get_document_service),  # noqa: B008
) -> UploadResponse:
    """
    Upload and ingest a document into the vector store.

    Returns 201 Created with document metadata when ingestion completes.
    """
    form = await request.form()
    if "tenant_id" in form or "role" in form:
        raise HTTPException(403, "Access denied")
    limit = request.app.state.auth.settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    file_bytes = await file.read(limit + 1)
    if len(file_bytes) > limit:
        raise HTTPException(413, "Upload exceeds the configured file size limit")
    filename = file.filename or "upload"

    logger.info(
        "upload request received",
        extra={
            "event": "UPLOAD_REQUEST",
            "user_id": user_id,
            "size_bytes": len(file_bytes),
        },
    )

    with timed("ingestion_ms"):
        record = await run_in_threadpool(
            service.ingest,
            user_id=user_id,
            file_bytes=file_bytes,
            filename=filename,
            declared_type=file_type,
        )

    mark(
        type=record.file_type,
        extraction="duplicate"
        if record.duplicate
        else "partial"
        if record.warnings
        else "complete",
    )
    if not record.duplicate:
        mark(pages=record.page_count, chunks=record.chunks_stored, warnings=len(record.warnings))
    return UploadResponse(
        document_id=record.doc_id,
        user_id=record.user_id,
        filename=record.filename,
        file_type=record.file_type,
        chunks_stored=record.chunks_stored,
        status="complete",
        duplicate=record.duplicate,
        page_count=record.page_count,
        warnings=record.warnings,
        extraction_status="partial" if record.warnings else "complete",
        upload_timestamp=record.uploaded_at,
    )
