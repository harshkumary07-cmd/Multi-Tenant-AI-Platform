"""Read-only session, bounded tenant inventory and owner deletion."""

import json
import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel

from app.config.dependencies import get_chroma_repository, get_current_user_id, get_document_service
from app.middleware.tenant_context import auth_failure
from app.repositories.chroma_repository import ChromaRepository
from app.services.auth_service import AuthError
from app.services.document_service import DocumentService

router = APIRouter(dependencies=[Depends(get_current_user_id)])


class Session(BaseModel):
    user_id: str
    tenant_id: str
    role: str
    max_upload_mb: int
    general_enabled: bool


@router.get("/auth/me")
def session(request: Request) -> Session:
    ctx = request.state.auth
    settings = request.app.state.auth.settings
    return Session(
        user_id=ctx.user_id,
        tenant_id=ctx.tenant_id,
        role=ctx.role,
        max_upload_mb=settings.MAX_UPLOAD_SIZE_MB,
        general_enabled=settings.ANSWER_MODE == "legacy",
    )


class Document(BaseModel):
    document_id: str
    filename: str
    file_type: str | None
    page_count: int | None
    total_chunks: int | None
    uploaded_at: str | None
    warnings: list[str]


@router.get("/documents")
def documents(
    tenant: Annotated[str, Depends(get_current_user_id)],
    repository: Annotated[ChromaRepository, Depends(get_chroma_repository)],
    offset: Annotated[int, Query(ge=0, le=1000000)] = 0,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[Document]:
    return [
        Document(
            document_id=m["doc_id"],
            filename=m["source"][:512],
            file_type=m.get("file_type"),
            page_count=m.get("page_count"),
            total_chunks=m.get("total_chunks"),
            uploaded_at=m.get("uploaded_at"),
            warnings=[w[:256] for w in json.loads(m.get("warnings", "[]"))[:20]],
        )
        for m in repository.document_page(tenant, offset, limit)
    ]


@router.delete("/documents", status_code=204)
def delete(
    request: Request,
    document_id: Annotated[str, Query(pattern=r"^doc_[a-f0-9]{32}$")],
    repository: Annotated[ChromaRepository, Depends(get_chroma_repository)],
    service: Annotated[DocumentService, Depends(get_document_service)],
) -> Response:
    try:
        count = service.delete_owned(
            request.app.state.auth, request.headers["authorization"][7:], document_id
        )
    except AuthError as exc:
        return auth_failure(exc.status)
    except sqlite3.Error:
        return auth_failure(503)
    if not count:
        raise HTTPException(404, "Document unavailable")
    repository.verify_deleted(request.state.auth.tenant_id, document_id)
    return Response(status_code=204)
