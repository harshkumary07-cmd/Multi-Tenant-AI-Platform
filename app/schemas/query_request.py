"""
Query request schema.

Pydantic model for the POST /query request body.
Validated at the API boundary before QueryService receives the query.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class QueryRequest(BaseModel):
    """
    Request body for POST /query.

    The user_id is NOT part of this schema. It is always read from
    request.state.auth.tenant_id (set by TenantContextMiddleware),
    never from the request body. Including user_id in the body would
    allow a client to attempt to query another user's documents.

    Attributes:
        query:  The natural language question. 1-2000 characters.
        top_k:  Optional override for the number of chunks to retrieve.
                If not set, falls back to settings.RETRIEVAL_TOP_K.
                Range: 1-20.
    """

    mode: Literal["auto", "document", "general"] | None = None
    local_only: bool = Field(default=False, strict=True)
    query: Annotated[str, Field(min_length=1, max_length=2000)] = Field(
        description="Natural language query. 1-2000 characters.",
    )

    @model_validator(mode="before")
    @classmethod
    def reject_scope(cls, data: object) -> object:
        if isinstance(data, dict) and {
            "provider",
            "model",
            "deployment",
            "cloud",
            "cloud_enabled",
            "budget",
            "base_url",
            "api_key",
        }.intersection(data):
            raise ValueError("Provider policy is server-managed")
        if isinstance(data, dict) and ("tenant_id" in data or "role" in data):
            raise ValueError("Scope cannot be supplied by the client")
        return data

    @field_validator("query")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Query must contain non-whitespace characters")
        return value

    top_k: Annotated[int, Field(ge=1, le=20)] | None = Field(
        default=None,
        description=(
            "Optional: number of chunks to retrieve. "
            "Overrides settings.RETRIEVAL_TOP_K if set. Range: 1-20."
        ),
    )
