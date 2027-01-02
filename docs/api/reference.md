# API Reference

Base URL: `http://localhost:8000`

Send `Authorization: Bearer <access_token>` for every protected request. Never send
`X-User-Id` or `X-Tenant-Id`. Requests with these headers and a valid bearer are denied.
Identity or role parameters cannot select a workspace. A legacy body/form `user_id` is ignored.
Explicit tenant or role fields on query and upload are rejected. Liveness, readiness, login, enabled registration and allowlisted workspace assets are public. API documentation is development-only.

## Error Response Envelope

Authentication and domain failures use this envelope. FastAPI request validation can return `detail`.
```json
{
  "error_code": "SCREAMING_SNAKE_CASE_EXCEPTION_NAME",
  "message": "Human-readable description of the error."
}
```

## Endpoints

### GET /health
Public process liveness. Docker checks /ready for dependency readiness.

**Response 200:**
```json
{"status": "ok", "env": "development", "version": "0.1.0"}
```

---

### POST /user

Registration is disabled by default (403) and prohibited in production. Local operators can
use `python -m scripts.manage_auth provision alice` after initializing the database.
For enabled registration and login, send a JSON body with a known Content-Length of at most
8192 bytes. Do not use chunked transfer for these two requests.

```json
{"user_id":"alice","password":"<a unique secret entered privately>"}
```

Login names are case-insensitive, 1 to 64 ASCII letters, digits, underscores or hyphens.
Passwords accept 15 to 128 characters. Registration returns 201 with `user_id` (login name),
`created_at` and `message`. Duplicate names return 409. Invalid input returns 422.
Each provisioned account owns a fresh tenant. Registration cannot recover historical documents.

### POST /auth/login

Use the same two fields. A 200 response contains `access_token`, `token_type` (bearer),
`expires_in` (absolute lifetime in seconds) and `tenant_id`. Keep the token in memory.
Inactivity can end the session sooner. Authorization is checked even for cached queries.

### POST /auth/logout

Send the bearer header. A 204 response confirms deletion of this session. Sign in again
after expiry. Other sessions remain independent.

| Status | Meaning |
|---|---|
| 401 | Generic login failure or missing, invalid, expired or revoked credentials |
| 403 | Registration disabled, conflicting scope, inactive membership or insufficient role |
| 413 | Credential request length unavailable or too large |
| 429 | Throttled, wait for the configured window |
| 503 | Identity or throttle storage unavailable, or password worker capacity reached |

All roles can query. Upload requires editor or owner. Logs require owner.
Deletion requires an owner session. Upload and logs retain the response key `user_id`
for the generated tenant ID. Treat document IDs as opaque strings.

---

### POST /upload-doc
Ingest a document. Synchronous: 201 means all chunks are stored and queryable.

**Request:** `multipart/form-data`
- `file` (required): PDF or CSV file binary
- `file_type` (required): `"pdf"` or `"csv"`

**Response 201:**
```json
{
  "document_id": "doc_a1b2c3d4",
  "user_id": "tnt_<generated>",
  "filename": "q3-report.pdf",
  "file_type": "pdf",
  "chunks_stored": 47,
  "status": "complete",
  "upload_timestamp": "2024-06-01T12:00:00+00:00"
}
```

**Errors:**
| Code | Condition |
|---|---|
| 400 | Invalid file type, corrupt file, empty document, CSV parse error |
| 413 | File exceeds `MAX_UPLOAD_SIZE_MB` (default 50MB) |
| 500 | Embedding model failure |
| 503 | ChromaDB unavailable |

---

### POST /query
Submit a natural language query.

**Request:**
```json
{
  "query": "What were the Q3 revenue figures?",
  "top_k": 5
}
```
- `query`: 1–2000 characters (required)
- `top_k`: 1–20 (optional, overrides `RETRIEVAL_TOP_K` setting)

**Managed query options**

`mode` accepts `document`, `auto` or `general`. Explicit mode or
`local_only: true` activates managed routing. Omit both to retain compatibility
where server and tenant settings allow it. Only explicit general mode permits
managed DIRECT. It sends the question without retrieved evidence, returns
`general` and cannot be used with a grounded-only ANSWER_MODE. A general
question can itself contain private text. Keep local_only true for such input.
Clients cannot set providers, URLs, models, keys, budgets or permissions.

```json
{"query":"What is Solar voltage?","mode":"document","local_only":true}
```

Managed responses add `execution` with intent, path, optional provider,
model and revision, fallback category, usage_source (none, reported,
estimate or unknown), requests, generation_ms and nullable estimated_usd.
Null execution denotes compatibility mode. Consult token_usage and cache_hit
alongside these fields. A failed call with unknown usage can show zero token
counters. A zero counter is not evidence of zero billing. For summaries,
`ranked_highlights` orders server-selected facts. Always display partial status.
HTTP 403 covers forbidden inference, 422 invalid policy overrides or oversized
context, 429 exhausted request quota or upstream throttling, 502 invalid
generation, 503 unavailable providers or open circuits and 504 deadlines.
A permitted document fallback can return 200 with an explicit fallback category.

**Answer policy**

The server selects `ANSWER_MODE`. Requests cannot override it. The existing fields
remain available. Both grounded modes use RETRIEVE even for general-looking queries.
They support short keyed facts, for example `What is the voltage of VX-006?`
against `VX-006 voltage is 48 V.`. Use the following additional response fields.

| Field | Meaning |
| --- | --- |
| answer_status | Legacy DIRECT returns `general`, legacy RETRIEVE returns `unverified`. Grounded outcomes are `answered`, `partial`, `conflicting`, `insufficient` and `ambiguous`. |
| citations | Per-claim evidence, empty outside supported grounded facts. Each entry contains `evidence_id`, `doc_id`, `source`, `chunk_id`, nullable `page_number`, `element_kind`, `method`, `table_header`, `warnings`, exact `quote` and canonical `claim`. |
| missing_information | Unmatched question components where identifiable. Conflicts take precedence over partial status. |
| verification | `none`, `extract`, `validated_copy`, `invalid_output_extract` or `budget_extract`. The last two use server extracts without caching. |

For example, `VX-006 / voltage: 48 V [E1]` links to the claim and source span
in the E1 citation of this response only. A partial answer presents known facts.
A conflict lists alternatives with their own citations. Display status and missing
parts with the answer. Render source text as untrusted plain text. The legacy
`sources` list is document-level and does not verify generated prose.
Grounded `chunks_used` counts supporting passages. Token usage is zero when
generation is skipped. Insufficient or ambiguous evidence returns HTTP 200
with a null answer and reason. Authentication and authorization failures remain
401 and 403. Provider and storage failures remain errors.

**Response 200 (legacy answer, selected fields):**
```json
{
  "query": "What were the Q3 revenue figures?",
  "answer": "Q3 revenue was $2.4B, a 34% increase year-over-year. [Source: q3-report.pdf, chunk 3]",
  "sources": [
    {
      "doc_id": "doc_a1b2c3d4",
      "source": "q3-report.pdf",
      "chunk_count": 2,
      "top_score": 0.91
    }
  ],
  "route": "RETRIEVE",
  "chunks_retrieved": 5,
  "chunks_used": 2,
  "token_usage": {
    "prompt_tokens": 820,
    "completion_tokens": 64,
    "total_tokens": 884
  },
  "latency_ms": 1240,
  "no_result_reason": null,
  "cache_hit": false,
  "timestamp": "2024-06-01T12:00:00+00:00"
}
```

**Response 200 (no result):**
```json
{
  "answer": null,
  "sources": [],
  "no_result_reason": "No chunks met the confidence threshold of 0.25. Examined 5 candidate chunks.",
  "cache_hit": false,
  ...
}
```

**Errors:**
| Code | Condition |
|---|---|
| 422 | Empty query, top_k out of range |
| 502 | LLM provider returned an error |
| 503 | ChromaDB unavailable |
| 504 | LLM provider timed out |

---

### GET /auth/me and GET /documents

Authenticated identity and scoped document listings are available to all
three active roles. The workspace never accepts a caller-selected tenant.

### DELETE /documents

The owner supplies the query parameter `document_id` in the form `doc_`
followed by 32 lowercase hexadecimal characters. The operation uses the
authenticated tenant. A successful response has status 204.

### GET /ready

Public dependency status. Ready and degraded return 200. Unavailable returns
503. No credentials or database exception details are returned.

### GET /logs and analytics

Owners can view the retained 24-hour operational summary in `/logs`.
It includes request counts and latency, cache statistics, route decisions,
documents and errors. An empty sample does not imply zero latency.

Use `/analytics`, `/analytics/export` and `/analytics/metrics` for the
owner's selected window (hours 1, 24, 168 or 720). Incomplete samples,
retention and drops matter. `/analytics/evaluations` reads compatible
operator-published offline summaries. These are separate from live traffic.
See [analytics](../analytics.md) for definitions.
