# Multi-Tenant AI Platform

[Milestone 09 single-instance deployment, recovery and measurements](docs/operations.md)

[Atlas analytics, evaluation results and reproduction guide](docs/analytics.md)

[Launch the Atlas workspace on Windows](docs/workspace.md) for authenticated document queries, evidence inspection and account settings.

> A multi-tenant RAG (Retrieval-Augmented Generation) platform built as the
> capstone assignment for an Advanced AI/ML Engineering course. Multiple isolated
> users can upload PDF, CSV, PNG and JPEG documents, then query them through a natural
> language interface powered by a smart routing agent and a configurable LLM backend.
>
> Verified locally with Docker Compose. Production readiness remains unverified.
> See [runtime results and limitations](#12-local-infrastructure-and-recovery-milestone-02b).

[![Python 3.11](https://img.shields.io/badge/python-3.11-blue.svg)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.111-009688.svg)](https://fastapi.tiangolo.com)
[![ChromaDB](https://img.shields.io/badge/ChromaDB-0.5.3-purple.svg)](https://www.trychroma.com)
[![Redis](https://img.shields.io/badge/Redis-7-red.svg)](https://redis.io)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## Table of Contents

1. [Assignment Objective](#1-assignment-objective)
2. [Problem Statement](#2-problem-statement)
3. [Solution Architecture](#3-solution-architecture)
4. [Key Features](#4-key-features)
5. [System Architecture](#5-system-architecture)
6. [RAG Pipeline Workflow](#6-rag-pipeline-workflow)
7. [Multi-Tenant Design](#7-multi-tenant-design)
8. [AI Agent Routing Logic](#8-ai-agent-routing-logic)
9. [Technology Stack](#9-technology-stack)
10. [Project Structure](#10-project-structure)
11. [Installation — Local Setup](#11-installation--local-setup)
12. [Local infrastructure and recovery](#12-local-infrastructure-and-recovery-milestone-02b)
13. [Environment Variables](#13-environment-variables)
14. [API Endpoints](#14-api-endpoints)
15. [Example Use Cases](#15-example-use-cases)
16. [Testing and Validation](#16-testing-and-validation)
17. [Screenshots](#17-screenshots)
18. [Results Achieved](#18-results-achieved)
19. [Limitations](#19-limitations)
20. [Future Enhancements](#20-future-enhancements)
21. [Author](#21-author)

---

## 1. Assignment Objective

**Course:** Advanced AI/ML Engineering  
**Task:** Build a Production-Ready Multi-Tenant AI Platform (RAG + Agent + API + Scaling)

The assignment required building a complete end-to-end system that demonstrates mastery of:

- Retrieval-Augmented Generation (RAG) pipelines
- Multi-tenant data isolation at the architecture level
- AI agent decision-making (retrieval vs. direct LLM response)
- Production API design with FastAPI
- Caching, logging, monitoring, and Docker-based deployment
- Bonus: multi-LLM support and cost/token tracking

---

## 2. Problem Statement

Large Language Models have a fundamental limitation: they can only answer from
their training data. Users cannot ask an LLM about a private document it has never
seen. The naive workaround — pasting the entire document into a prompt — breaks
down for anything larger than a few pages and leaks one user's data to another.

This platform solves three problems simultaneously:

1. **Knowledge gap** — Users can upload their own documents and query them with
   natural language, receiving answers grounded in their actual files rather than
   general LLM knowledge.

2. **Tenant isolation** — In a shared system, user A must never see user B's
   documents or query results. Isolation must be enforced at the data layer,
   not just the UI layer.

3. **Intelligent routing** — Not every question requires a vector database lookup.
   A rule-based routing agent avoids unnecessary retrieval for general-knowledge
   questions, reducing latency and cost.

---

## 3. Solution Architecture

The solution is a three-service Docker stack (FastAPI app, ChromaDB, Redis) with
a layered RAG pipeline inside the application:

```
User Request
    ↓
FastAPI (middleware: tenant validation, logging, error handling)
    ↓
CachedQueryService  ←→  Redis (cache)
    ↓
RoutedQueryService
    ↓
RouterAgent (5-rule deterministic decision)
    ↓ RETRIEVE                    ↓ DIRECT
QueryService                 LLMProvider.generate()
    ↓
embed → search → assemble → LLM → response
```

Every component is wired through FastAPI dependency injection. No service
creates its own dependencies — all infrastructure objects (ChromaDB client,
Redis pool, embedding model) are singletons initialised once at startup.

---

## 4. Key Features

| Feature | Status | Notes |
|---------|--------|-------|
| Multi-tenant user isolation | Implemented | SQLite sessions and role checks |
| PDF document ingestion | ✅ Implemented | pdfplumber parser |
| CSV document ingestion | ✅ Implemented | pandas parser |
| Text chunking with overlap | ✅ Implemented | LangChain RecursiveCharacterTextSplitter |
| Vector embeddings | ✅ Implemented | sentence-transformers all-MiniLM-L6-v2 |
| ChromaDB vector storage | ✅ Implemented | Cosine distance, persistent |
| Semantic similarity search | ✅ Implemented | Tenant-scoped per query |
| Context assembly + budget | ✅ Implemented | 2000-token budget, threshold filtering |
| AI Router Agent | ✅ Implemented | 5 deterministic rules |
| RAG query pipeline | ✅ Implemented | embed → retrieve → assemble → prompt → LLM |
| Managed cloud adapters | Contract tested | OpenAI, Anthropic and Gemini. Live inference unverified. |
| Ollama local LLM support | ✅ Implemented | Any model pulled via `ollama pull` |
| Redis query caching | ✅ Implemented | Per-user TTL, auto-invalidation on upload |
| Token usage tracking | ✅ Implemented | prompt + completion + total per response |
| Structured JSON logging | ✅ Implemented | request_id, user_id, latency on every log |
| FastAPI REST API | ✅ Implemented | /upload-doc, /query, /user, /logs, /health |
| Docker Compose deployment | ✅ Implemented | Three-service stack with health checks |
| Input validation | ✅ Implemented | Pydantic v2 schemas throughout |
| Domain exception hierarchy | ✅ Implemented | Maps cleanly to HTTP status codes |
| Anthropic LLM integration | ⚠️ Partial | Code present, package not in requirements |
| Async document ingestion | ❌ Not implemented | Upload is synchronous |
| Metrics persistence (GET /logs) | ❌ Stub only | Returns placeholder zeros |
| Exact token counting (tiktoken) | ❌ Not implemented | Character approximation used |

---

## 5. System Architecture

### High-Level Architecture Diagram

```mermaid
graph TB
    subgraph Client["Client Layer"]
        U[User / HTTP Client]
    end

    subgraph Docker["Docker Compose Stack"]
        subgraph App["FastAPI Application :8000"]
            MW1[TenantContextMiddleware]
            MW2[RequestLoggerMiddleware]
            MW3[ErrorHandlerMiddleware]

            subgraph Routes["API Routes"]
                R1[POST /upload-doc]
                R2[POST /query]
                R3[POST /user]
                R4[GET /health]
                R5[GET /logs]
            end

            subgraph Services["Service Layer"]
                DS[DocumentService]
                CQS[CachedQueryService]
                RQS[RoutedQueryService]
                QS[QueryService]
                RA[RouterAgent]
            end

            subgraph RAG["RAG Pipeline"]
                EMB[EmbeddingService<br/>all-MiniLM-L6-v2]
                CA[ContextAssembler]
                PB[PromptBuilder]
            end

            subgraph LLM["LLM Providers"]
                OAI[OpenAIProvider]
                OLL[OllamaProvider]
                LOC[LocalProvider]
            end
        end

        subgraph Chroma["ChromaDB :8000"]
            COL[documents collection<br/>cosine distance]
        end

        subgraph Cache["Redis :6379"]
            RC[Query Result Cache<br/>TTL: 30min]
        end
    end

    subgraph External["External Services"]
        OAPI[OpenAI API]
        OLLAMA[Ollama<br/>host machine]
    end

    U -->|bearer token| MW1
    MW1 --> MW2 --> MW3
    MW3 --> Routes

    R1 --> DS --> EMB --> COL
    R2 --> CQS --> RC
    CQS --> RQS --> RA
    RA -->|RETRIEVE| QS --> EMB
    QS --> COL
    QS --> CA --> PB
    PB --> LLM
    OAI --> OAPI
    OLL --> OLLAMA
    RA -->|DIRECT| LLM
```

### Deployment Diagram

```mermaid
graph LR
    subgraph Host["Host Machine"]
        subgraph DC["Docker Compose Network: ai-platform-net"]
            A["app<br/>:8000<br/>Compose project image"]
            C["chromadb<br/>:8000 internal<br/>chromadb/chroma:0.5.3"]
            R["redis<br/>:6379<br/>redis:7-alpine"]

            A -->|"HTTP :8000"| C
            A -->|"TCP :6379"| R
        end

        subgraph Volumes["Named Volumes"]
            V1[(chroma-data)]
            V2[(redis-data)]
            V3[(uploads)]
        end

        OL["Ollama<br/>:11434<br/>host machine"]

        C --- V1
        R --- V2
        A --- V3
        A -->|"host.docker.internal:11434"| OL
    end

    subgraph Ports["Exposed Ports"]
        P1["localhost:8000 → app"]
    end
```

---

## 6. RAG Pipeline Workflow

### Document Ingestion Flow

```mermaid
flowchart TD
    A([POST /upload-doc<br/>PDF, CSV, PNG or JPEG file]) --> B{File validation}
    B -->|too large| ERR1[413 FileTooLargeError]
    B -->|wrong type| ERR2[400 InvalidFileTypeError]
    B -->|valid| C[Parse document]

    C --> D{File type?}
    D -->|PDF or image| E[Page layout and selective local OCR]
    D -->|CSV| F[pandas<br/>row → text conversion]

    E --> G[RecursiveCharacterTextSplitter<br/>512 characters, 50 overlap]
    F --> G

    G -->|empty result| ERR3[400 EmptyDocumentError]
    G -->|chunks| H[sentence-transformers<br/>all-MiniLM-L6-v2<br/>batch encode → 384-dim vectors]

    H --> I[ChromaDB collection.add<br/>ids, embeddings, documents, metadatas<br/>user_id in every metadata record]

    I --> J[Redis cache invalidation<br/>delete query:v2:tenant_id:* keys]

    J --> K([201 UploadResponse<br/>doc_id, chunks_stored, status])
```

### Query Processing Flow

```mermaid
flowchart TD
    A([POST /query<br/>query text + optional top_k]) --> B[CachedQueryService<br/>check Redis only without top_k]

    B -->|cache HIT| Z([200 QueryResult<br/>cache_hit: true])
    B -->|cache MISS| C[RoutedQueryService<br/>RouterAgent.decide]

    C --> D{Routing decision<br/>5 rules}

    D -->|DIRECT<br/>no docs / general question| E[build_direct_messages<br/>no context block]
    D -->|RETRIEVE<br/>docs present + doc signal| F[QueryService]

    E --> LLM

    F --> G[embed_single<br/>query → 384-dim vector]
    G --> H[ChromaDB query<br/>where: user_id = X<br/>top_k results]
    H --> I[assemble_context<br/>threshold filter → sort → budget]

    I -->|all below threshold| J([200 QueryResult<br/>answer: null<br/>no_result_reason set])

    I -->|context assembled| K[build_messages<br/>system prompt + CONTEXT tags + query]
    K --> LLM[LLMProvider.generate<br/>OpenAI / Ollama / Local]

    LLM --> L[QueryResult<br/>answer, sources, tokens, latency]
    L --> M[Write to Redis only without top_k<br/>TTL: 30 min]
    M --> Z2([200 QueryResult<br/>cache_hit: false])
```

### Request Flow Diagram

```mermaid
sequenceDiagram
    participant C as Client
    participant MW as Middleware Stack
    participant API as Route Handler
    participant Cache as Redis Cache
    participant Router as RouterAgent
    participant QS as QueryService
    participant Chroma as ChromaDB
    participant EMB as EmbeddingModel
    participant LLM as LLM Provider

    C->>MW: POST /query {query}<br/>Authorization: Bearer $TOKEN
    MW->>MW: TenantContextMiddleware<br/>verify session and role, set request.state.auth
    MW->>MW: RequestLoggerMiddleware<br/>assign request_id, start timer
    MW->>API: dispatch

    API->>Cache: GET query:v2:tenant_id:sha256(query)
    alt Cache HIT
        Cache-->>API: cached QueryResult
        API-->>C: 200 {cache_hit: true, ...}
    else Cache MISS
        Cache-->>API: null

        API->>Router: decide(user_id, query_text)
        Router->>Chroma: count_documents(tenant_id)
        Chroma-->>Router: n documents

        alt DIRECT route
            Router-->>API: RouteDecision(DIRECT)
            API->>LLM: generate(direct_messages)
            LLM-->>API: LLMResponse
        else RETRIEVE route
            Router-->>API: RouteDecision(RETRIEVE)
            API->>EMB: embed_single(query_text)
            EMB-->>API: [384 floats]
            API->>Chroma: query(embedding, where={user_id: tenant_id})
            Chroma-->>API: top_k ChunkResults
            API->>API: assemble_context(chunks, threshold)
            API->>LLM: generate(messages_with_context)
            LLM-->>API: LLMResponse
        end

        API->>Cache: SET query:v2:tenant_id:sha256(query) TTL=1800s
        API-->>C: 200 {answer, sources, route, tokens, latency}
    end
```

---

## 7. Multi-Tenant Design

Protected requests require an opaque bearer token. Before parsing uploads or accessing
the answer cache, the server resolves its digest in SQLite, verifies account, session,
tenant and membership, and checks the current role. Supplying an identity header cannot
grant access. The API rejects legacy identity headers on protected requests.

| Operation | Viewer | Editor | Owner |
|---|---|---|---|
| Query, including DIRECT and cache hits, or log out | Yes | Yes | Yes |
| Upload PDF, CSV, PNG or JPEG | No | Yes | Yes |
| View placeholder metrics or authorize internal deletion | No | No | Yes |

One account starts with a new personal tenant. All authorized readers of a tenant
share its documents. Storage and response fields historically named `user_id` on
uploads and logs hold the verified tenant ID. The login name is never an ownership key.

See the [API reference](docs/api/reference.md) and [security design and migration notes](docs/architecture/overview.md#milestone-02a).

---

## 8. AI Agent Routing Logic

The `RouterAgent` implements a deterministic five-rule decision tree. No LLM call
is made during routing. Latency includes fetching tenant metadata to count
documents and matching query text. Routing was not timed separately.

```mermaid
flowchart TD
    START([RouterAgent.decide<br/>user_id, query_text]) --> R1

    R1{Rule 1<br/>count_documents == 0?}
    R1 -->|Yes| D1([DIRECT<br/>reason: no_documents])
    R1 -->|No| R2

    R2{Rule 2<br/>filename pattern in query?<br/>*.pdf or *.csv}
    R2 -->|Yes| RET2([RETRIEVE<br/>reason: filename_signal])
    R2 -->|No| R3

    R3{Rule 3<br/>strong RETRIEVE keyword?<br/>summarise · from my document<br/>according to · as per · etc.}
    R3 -->|Yes| RET3([RETRIEVE<br/>reason: retrieve_keyword])
    R3 -->|No| R4

    R4{Rule 4<br/>strong DIRECT keyword?<br/>what is · define · explain<br/>how does · who was · etc.}
    R4 -->|Yes| D4([DIRECT<br/>reason: direct_keyword])
    R4 -->|No| R5

    R5([RETRIEVE default<br/>reason: ambiguous_default<br/>documents present → prefer retrieval])
```

**Design rationale (from ADR-003):** When the signal is ambiguous and documents
are present, the agent defaults to RETRIEVE. A false RETRIEVE costs ~1 second of
extra latency. A false DIRECT may produce an answer that contradicts the user's
own documents. Correctness is worth more than marginal speed.

---

## 9. Technology Stack

### Core Framework

| Component | Library | Version | Purpose |
|-----------|---------|---------|---------|
| API framework | FastAPI | 0.111.0 | REST API, dependency injection, OpenAPI docs |
| ASGI server | Uvicorn (standard) | 0.29.0 | Production-grade async server |
| Data validation | Pydantic v2 | 2.7.4 | Request/response schema validation |
| Settings | pydantic-settings | 2.2.1 | Type-safe environment variable loading |
| HTTP client | httpx | 0.27.0 | Ollama API calls, test client |

### AI / ML

| Component | Library | Version | Purpose |
|-----------|---------|---------|---------|
| Embeddings | sentence-transformers | 3.0.1 | all-MiniLM-L6-v2 — 384-dim vectors, CPU-capable |
| Text splitting | langchain-text-splitters | 0.2.2 | RecursiveCharacterTextSplitter |
| LLM (cloud) | openai | 1.30.0 | gpt-4o and compatible models |
| LLM (local) | Ollama (HTTP) | any | mistral, llama3, codellama via local server |
| Vector database | ChromaDB | 0.5.3 | Persistent cosine-distance similarity search |

### Infrastructure

| Component | Library / Image | Version | Purpose |
|-----------|----------------|---------|---------|
| Cache | redis | 5.0.4 (client) | Query result caching, cache invalidation |
| Redis server | redis (Docker) | 7-alpine | LRU eviction, AOF persistence |
| File upload | python-multipart | 0.0.9 | multipart/form-data parsing |
| Env loading | python-dotenv | 1.0.1 | .env file support in development |

### Document Parsing

| Component | Library | Version | Purpose |
|-----------|---------|---------|---------|
| PDF parsing | pdfplumber | 0.11.0 | Text extraction from PDF files |
| CSV parsing | pandas | 2.2.2 | Structured data → text conversion |

---

## 10. Project Structure

```
ai-platform/
│
├── app/                          # All application source code
│   ├── agents/                   # AI routing agent
│   │   └── router_agent.py       # RouterAgent: 5-rule DIRECT vs RETRIEVE decision
│   │
│   ├── api/routes/               # FastAPI route handlers (API layer only, no logic)
│   │   ├── health.py             # GET /health
│   │   ├── query.py              # POST /query
│   │   ├── upload.py             # POST /upload-doc
│   │   ├── user.py               # POST /user
│   │   └── logs.py               # GET /logs
│   │
│   ├── cache/                    # Redis integration
│   │   ├── cache_service.py      # CacheService: get/set/invalidate with TTL
│   │   └── redis_client.py       # Redis connection pool singleton
│   │
│   ├── config/                   # Configuration and dependency injection
│   │   ├── settings.py           # All env vars with type validation (pydantic-settings)
│   │   └── dependencies.py       # FastAPI Depends() providers for all services
│   │
│   ├── logging/                  # Structured logging framework
│   │   ├── logger.py             # get_logger() — JSON formatter, request context
│   │   ├── formatters.py         # JSON log formatter
│   │   ├── context.py            # Request-scoped context (request_id, user_id)
│   │   └── timing.py             # LatencyTracker for pipeline stage timing
│   │
│   ├── middleware/               # ASGI middleware (executed before route handlers)
│   │   ├── tenant_context.py     # Validates bearer token, sets request.state
│   │   ├── request_logger.py     # Per-request structured log entry
│   │   └── error_handler.py      # Maps domain exceptions to HTTP status codes
│   │
│   ├── models/                   # Domain dataclasses (no HTTP/validation concerns)
│   │   ├── chunk.py              # Chunk, ChunkResult
│   │   ├── document.py           # Document metadata
│   │   ├── exceptions.py         # Full domain exception hierarchy
│   │   └── query_result.py       # QueryResult, TokenUsage, SourceReference
│   │
│   ├── rag/                      # RAG pipeline components
│   │   ├── context_assembler.py  # Filter → sort → budget → format chunks
│   │   ├── prompt_builder.py     # System prompt + user message construction
│   │   ├── token_utils.py        # Token estimation (character approximation)
│   │   └── parsers/
│   │       ├── pdf_parser.py     # pdfplumber-based PDF text extraction
│   │       └── csv_parser.py     # pandas-based CSV → text conversion
│   │
│   ├── repositories/             # Data access layer (only file touching ChromaDB)
│   │   └── chroma_repository.py  # add_chunks, search_chunks, delete, count
│   │
│   ├── schemas/                  # Pydantic HTTP request/response models
│   │   ├── query_request.py      # QueryRequest (query, top_k)
│   │   ├── query_response.py     # QueryResponse (answer, sources, route, ...)
│   │   ├── upload_request.py     # UploadRequest
│   │   └── upload_response.py    # UploadResponse (doc_id, chunks_stored, ...)
│   │
│   ├── services/                 # Business logic orchestration
│   │   ├── query_service.py      # QueryService: full RAG pipeline
│   │   ├── routed_query_service.py # RoutedQueryService: routing + dispatch
│   │   ├── cached_query_service.py # CachedQueryService: Redis wrapper
│   │   ├── document_service.py   # DocumentService: parse → chunk → embed → store
│   │   ├── embedding_service.py  # EmbeddingService: model singleton + encode
│   │   ├── llm_service.py        # LLMProvider ABC + Local/OpenAI/Ollama impls
│   │   └── chunking_service.py   # ChunkingService: LangChain text splitting
│   │
│   └── vectorstore/              # ChromaDB client management
│       ├── client.py             # HttpClient singleton, startup/shutdown
│       └── tenant.py             # Metadata field constants, chunk ID builder
│
├── docs/
│   ├── adr/                      # Architecture Decision Records
│   ├── api/                      # API reference documentation
│   └── architecture/             # Architecture overview
│
├── scripts/
│   ├── backup.sh                 # Backup ChromaDB + Redis volumes
│   ├── healthcheck.sh            # Docker HEALTHCHECK script
│   └── reingest.sh               # Re-embed all documents after model change
│
├── tests/
│   ├── api/                      # Route handler tests (with mocked services)
│   ├── fixtures/                 # Binary test fixtures (sample.pdf, sample.csv)
│   ├── integration/              # ChromaDB integration tests (require live DB)
│   ├── unit/                     # Unit tests (no external services)
│   └── conftest.py               # Shared fixtures and test configuration
│
├── .env.example                  # All environment variables with documentation
├── .github/workflows/ci.yml      # CI pipeline (lint + test)
├── docker-compose.yml            # Three-service stack: app + chromadb + redis
├── Dockerfile                    # Two-stage production image
├── main.py                       # FastAPI app factory + lifespan hooks
├── pyproject.toml                # ruff linting, mypy, pytest configuration
├── requirements.txt              # Pinned production dependencies
└── requirements-dev.txt          # Dev and test dependencies
```

---

## 11. Installation — Local Setup

**Prerequisites:** Python 3.11+, a running ChromaDB instance, a running Redis instance.

```bash
# 1. Clone the repository
git clone https://github.com/yourusername/ai-platform.git
cd ai-platform

# 2. Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate          # macOS / Linux
# .venv\Scripts\activate           # Windows

# 3. Install production dependencies
pip install -r requirements.txt

# 4. Install development/test dependencies
pip install -r requirements-dev.txt

# 5. Create your environment file
cp .env.example .env
# Open .env and set at minimum:
#   ORCHESTRATION=true       (opt in to managed document routing)
#   CLOUD_ENABLED=false      (local inference only)

# 6. Start ChromaDB (separate terminal)
chroma run --host localhost --port 8001

# 7. Start Redis (separate terminal)
redis-server --bind 127.0.0.1

# 8. Start the API server
uvicorn main:app --host 127.0.0.1 --port 8000 --no-proxy-headers --no-access-log

# 9. Verify
curl http://localhost:8000/health
# Expected: {"status": "ok", "env": "development", "version": "0.1.0"}
```

---

## 12. Local infrastructure and recovery (Milestone 02B)

### Verified host path

Run from the repository root with the development requirements installed, cached
all-MiniLM-L6-v2, Ollama on loopback with tinyllama:latest installed, and a
**dedicated** local Redis. Do not target shared infrastructure. Example for a
separate Linux/WSL terminal with redis-server installed and an unused port:

```bash
work=$(mktemp -d)
redis-server --bind 127.0.0.1 --port 16382 --dir "$work" --appendonly yes --appendfsync everysec
```

In the project environment run `python -m scripts.verify_runtime --redis-port 16382`.
Stop only that foreground test Redis with Ctrl+C when finished. The probe starts real
loopback Uvicorn and persistent Chroma processes, provisions two random-password
accounts via AuthService and uses a disposable SQLite file. It changes one test role
and expires one session directly in that file. It restarts its own processes and
checks retrieval, cache hits, credential denial, service errors and recovery.
Read the answer checks separately. Correct source ownership does not guarantee
a correct answer. The probe does not restart Redis or stop Ollama.

### Verified Docker procedure

Use Docker Desktop Linux containers, a cached TinyLlama model in host Ollama
and the project Python environment for the external verification driver.
Review existing restart policies before starting Docker Desktop. On Windows check
`wsl --list --verbose`, run `docker desktop start`, wait for the Linux engine and
confirm `docker version` shows a server and `docker context show` reports
`desktop-linux`. If the engine pipe is missing, check Desktop's WSL 2 engine
setting and diagnostics. Preserve existing volumes.

Use a new project and an unused API port. Example in PowerShell from the repository root:

```powershell
$env:COMPOSE_PROJECT_NAME = "rag02b" + [guid]::NewGuid().ToString("N").Substring(0,8)
$env:PLATFORM_PORT = "18082"
$env:PLATFORM_ENV_FILE = Join-Path $env:TEMP "$env:COMPOSE_PROJECT_NAME.env"
@(
 "APP_ENV=development", "AUTH_REGISTRATION_ENABLED=false",
 "LLM_PROVIDER=ollama", "LLM_MODEL_NAME=tinyllama:latest",
 "LLM_TIMEOUT_SECONDS=100", "LOG_LEVEL=INFO", "OMP_NUM_THREADS=2",
 "AUTH_SESSION_TTL_SECONDS=3600", "AUTH_IDLE_TIMEOUT_SECONDS=1800"
) | Set-Content -Encoding ascii $env:PLATFORM_ENV_FILE
$env:COMPOSE_ENV_FILES = $env:PLATFORM_ENV_FILE
docker compose config --quiet
docker compose build --no-cache app
docker compose up -d --wait --wait-timeout 240
docker compose ps
docker compose exec app id
docker compose exec app sh -c 'test -w /app/data && test -w /app/uploads && test -r /home/appuser/.cache/huggingface'
docker compose exec redis redis-cli ping
docker compose exec app bash scripts/healthcheck.sh
docker compose exec app python -c "import httpx; print(httpx.get('http://host.docker.internal:11434/api/tags',timeout=5).status_code)"
Invoke-RestMethod http://127.0.0.1:18082/health
python -m scripts.verify_runtime --compose
docker compose ps
```

Stop at any failing command. Use the same project name, environment and port for
subsequent commands. The API binds to loopback. Redis and Chroma have no host
publish rules. The container probe checks liveness, identity reads, Chroma heartbeat
and Redis PING. Test model generation separately. Docker's gateway may not reach
a host service restricted to loopback. Do not open Ollama to public interfaces.
The image uses its baked MiniLM cache offline. A different embedding model requires
a matching cache in the image.

Run this only on a dedicated disposable project. Development initializes SQLite on
first startup. The probe provisions synthetic users through AuthService in the app
container, expires a test session and changes one membership to viewer. It stops
and starts test Redis and Chroma individually, then restarts the stack. Test accounts
and documents remain in the project volumes. The probe never stops host Ollama.
Run `docker compose stats --no-stream` in the same project to sample resource usage.
Finish with `docker compose stop` and retain the project name and environment file
for reuse. For manual provisioning see section 14. The Compose backup helper does
not back up SQLite. Verify a consistent backup and restore before production.

### Observed Docker results

Windows, i7-13650HX, Docker Desktop Linux 29.10.2, 7.567 GiB Docker memory,
Python 3.11.18, Redis 7.4.9 with AOF, Chroma 0.5.3, SQLite, CPU MiniLM (384
dimensions, two OpenMP threads) and host Ollama tinyllama:latest. No test doubles.
The clean build and in-image pip check passed with openai 1.30.0. A subsequent
incremental build included the updated driver. UID 999 could write data and uploads
and read the offline model. The identity file was mode 0600 before and after restart.

Two short synthetic CSV radio manuals used different channels. First uploads took
304.7 and 28.8 ms including 18 and 8 ms embedding. With TinyLlama initially
unloaded, the first two uncached requests took 3420.3 and 172.6 ms (query
embedding 7/8 ms, vector retrieval 17/6 ms, provider 3373/140 ms). Both answers
contained the expected number and excluded the other tenant's number. Nearest-rank
p50/p95 for 20 hits at concurrency two were 11.6/20.1 ms. A separate synthetic
tenant with one similar CSV, one warm-up and 20 sequential distinct numbered
queries had miss p50/p95 225.3/485.4 ms. All 20 cited its file, 19 contained the
expected number. These small samples do not establish throughput or accuracy.

Eight Docker stats snapshots during the probe showed sampled maximum CPU and
memory of 54.55% and 1.096 GiB for the app, 10.73% and 105.2 MiB for Chroma,
and 3.35% and 9.871 MiB for Redis. These exclude host Ollama and may miss peaks.
Redis loss increased an upload to 4011.6 ms (3984 ms invalidation). After recovery
only the changed tenant missed. Chroma loss produced 503 and the same app
recovered. Sessions, revocation, roles, cached entries and both tenants' document
sources survived controlled restarts. Fresh misses took 313.9 and 261.1 ms.
Power-loss durability, backup restoration and production load remain unverified.

### Observed host results

Windows, i7-13650HX, 15.6 GiB usable RAM, Python 3.12.10, MiniLM on CPU with
OMP_NUM_THREADS=2, Chroma 0.5.3 over HTTP, WSL Redis 8.0.5 with AOF, SQLite
and TinyLlama via Ollama. No doubles in this measurement. Compose specifies
Redis 7, so these results do not establish image parity. Two short synthetic CSV
manuals shared terminology and differed in their numeric emergency channels.

Before the cache revision change, in one warm-model run, sequential first uploads took 388.6 and 45.6 ms, including
16 ms each for embedding. First uncached API calls took 528.2 and 531.6 ms
(query embedding 16/16 ms, retrieval 16/0 ms, generation 483/500 ms).
Stage counters are coarse integer milliseconds. Zero means below measured
resolution. Twenty cached calls at concurrency two had nearest-rank p50 13.8 ms
and p95 35.0 ms. A separate first model request took 53.942 s, exceeding the
default 30 s timeout. The probe uses 100 s. These small samples are unrelated
to the offline fake-cache latency baseline.

Both answers contained the expected number and excluded the other tenant's.
The missing fuel budget elicited irrelevant text. After process restarts, both
tenants retained their own sources. A separate controlled Redis restart verified
AOF reload, uncached service during downtime and reconnection. Chroma loss
returned 503 and an unreachable Ollama endpoint returned 502. Failures during
cache invalidation were reproduced in a regression test. The authenticated API now
hashes the sorted tenant chunk IDs before looking up a default query. A query writes
only under the revision observed at its start. This relies on immutable chunks and
fresh IDs for uploads. The ID read adds work proportional to tenant size even on
a hit. It provides no transactional snapshot for an in-flight read during ingestion.
Old keys expire naturally if deletion fails.

A focused host test uploaded another CSV while the dedicated Redis was stopped.
After AOF recovery both original keys still existed. Only the changed tenant missed,
then hit on repeat. The other tenant retained a hit. The two initial misses measured
553.5 and 632.8 ms.

A separate direct Ollama check started with no resident models. TinyLlama took
1970.8 ms (1759.76 ms loading), then 204.2 and 216.1 ms warm. Only the first of
these three short, 24-token-capped replies included the expected channel. These
were direct model requests, separate from the authenticated retrieval tests.
Ollama connection timeout is at most five seconds. LLM_TIMEOUT_SECONDS controls
the HTTP read inactivity timeout (30 by default, 100 in this example). It is not
an overall API deadline. No automatic model warm-up or generation retry is used.

Authenticated uploads require a known body length with up to 64 KiB multipart
overhead above MAX_UPLOAD_SIZE_MB. The API rejects chunked multipart uploads and verifies the ASGI stream length
before forwarding each chunk to the parser. HTTP framing is also enforced by the
server. This does not cap total concurrent memory, temporary disk or parser expansion.
Worker threads keep blocking calls off the event loop. Large files and extracted
text still consume memory. UPLOAD_TIMEOUT_SECONDS is not a hard cancellation
deadline. Chroma 0.5.3 performs two unbounded
tenant/database requests in its constructor. Verified subsequent HTTP calls used
three-second connect and 30-second read timeouts. Same-client recovery passed. Before public
deployment validate resource limits, trusted ingress, TLS, safe logs, persistent
storage permissions, contention, backups, provider timeouts and recovery under load.

### Port mapping

| Service | Host port | Container port | Use |
|---------|-----------|---------------|-----|
| FastAPI app | 8000 | 8000 | All API calls |
| ChromaDB | Internal | 8000 | Compose network only |
| Redis | Internal | 6379 | Compose network only |

---

## 13. Environment Variables

See [identity settings](docs/architecture/overview.md#milestone-02a) for authentication defaults and deployment requirements.

All variables are read from `.env` (development) or injected as environment variables
(Docker / production). The `docker-compose.yml` overrides `CHROMA_HOST`, `REDIS_HOST`,
and `OLLAMA_BASE_URL` with Docker service names automatically.

| Variable | Default | Required | Description |
|----------|---------|----------|-------------|
| `LLM_API_KEY` | `changeme` | Legacy production | Managed mode needs no cloud credentials for local use. |
| `LLM_PROVIDER` | `local` | No | Compatibility stub or `ollama`. Direct cloud configuration is blocked. |
| `ORCHESTRATION` | `false` | No | [Managed routing, tenant permissions and quotas](docs/architecture/overview.md#milestone-06-managed-inference) |
| `LLM_MODEL_NAME` | `gpt-4o` | No | Compatibility model. Set an installed local tag when using Ollama. Managed routing uses LOCAL_MODEL and tenant deployment settings. |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | No | Ollama server URL. Docker: `http://host.docker.internal:11434` |
| `LLM_TIMEOUT_SECONDS` | `30` | No | Max seconds to wait for LLM response |
| `APP_ENV` | `development` | No | `development` (Swagger UI enabled) · `production` (Swagger disabled) |
| `LOG_LEVEL` | `INFO` | No | `DEBUG` · `INFO` · `WARNING` · `ERROR` |
| `CHROMA_HOST` | `localhost` | No | ChromaDB hostname. Docker Compose overrides to `chromadb`. |
| `CHROMA_PORT` | `8000` | No | Compose internal port (local default 8001) |
| `CHROMA_COLLECTION_NAME` | `documents` | No | Single shared collection for all tenants |
| `REDIS_HOST` | `localhost` | No | Redis hostname. Docker Compose overrides to `redis`. |
| `REDIS_PORT` | `6379` | No | Redis port |
| `REDIS_CACHE_TTL_SECONDS` | `1800` | No | Cache TTL for successful query results (30 min) |
| `REDIS_EMPTY_RESULT_TTL_SECONDS` | `300` | No | Cache TTL for no-result responses (5 min) |
| `EMBEDDING_MODEL_NAME` | `all-MiniLM-L6-v2` | No | sentence-transformers model. ⚠️ Changing after ingestion requires re-embedding. |
| `EMBEDDING_BATCH_SIZE` | `100` | No | Chunks per `model.encode()` call |
| `CHUNK_SIZE_TOKENS` | `512` | No | Max characters per chunk |
| `CHUNK_OVERLAP_TOKENS` | `50` | No | Character overlap between adjacent chunks |
| `RETRIEVAL_TOP_K` | `5` | No | Candidate chunks to retrieve per query (range: 1–20) |
| `RETRIEVAL_CONFIDENCE_THRESHOLD` | `0.25` | No | Minimum cosine similarity to include a chunk (0.0–1.0) |
| `MAX_UPLOAD_SIZE_MB` | `50` | No | Upload limit checked after reading bytes |
| `UPLOAD_TIMEOUT_SECONDS` | `120` | No | Configured upload budget, currently unenforced |

---

## 14. API Endpoints

Use one `Authorization: Bearer <token>` header for queries, uploads, logs and logout.
The local examples assume an authenticated session. Do not send credentials in URLs.

### `GET /health`

Health check. No authentication required.

```bash
curl http://localhost:8000/health
```

```json
{
  "status": "ok",
  "env": "development",
  "version": "0.1.0"
}
```

---

### Registration and sessions

Public registration defaults to disabled and is blocked in production. For an operator-created
account, initialize storage and provision a username once in the same environment as the API.
The CLI prompts for a password without echoing it. Use 15 to 128 characters.

```bash
python -m scripts.manage_auth init
python -m scripts.manage_auth provision alice
```

For Compose, use the persistent identity volume instead of the host database. Before first startup
run `docker compose build app`, then `docker compose run --rm --no-deps app python -m scripts.manage_auth init`
and `docker compose run --rm --no-deps app python -m scripts.manage_auth provision alice`.

With the server running, this Python example keeps credentials out of shell history.

```python
import getpass
import httpx

with httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False) as client:
    login = client.post("/auth/login", json={"user_id": "alice", "password": getpass.getpass()})
    login.raise_for_status()
    client.headers["Authorization"] = "Bearer " + login.json()["access_token"]
    try:
        reply = client.post("/query", json={"query": "Summarise my uploaded document"})
        reply.raise_for_status()
        print(reply.json()["route"])
    finally:
        client.post("/auth/logout").raise_for_status()
```

The curl snippets below use `$TOKEN` as a placeholder for a separate active session.
Prefer an in-memory client on shared machines since shell arguments can be visible.
Development Swagger supports the Authorize button. Use HTTPS away from loopback.

---

### `POST /upload-doc`

Upload and ingest a PDF, CSV, PNG or JPEG document. The request is synchronous — the response
is returned only after all chunks are stored in ChromaDB.

```bash
curl -X POST http://localhost:8000/upload-doc \
     -H "Authorization: Bearer $TOKEN" \
     -F "file=@/path/to/document.pdf" \
     -F "file_type=pdf"
```

**Form fields:**
- `file` — the document (PDF, CSV, PNG or JPEG)
- `file_type` — `"pdf"`, `"csv"`, `"png"` or `"jpeg"`

**Response 201:**

```json
{
  "document_id": "doc_a1b2c3d4",
  "user_id": "tnt_<generated>",
  "filename": "document.pdf",
  "file_type": "pdf",
  "chunks_stored": 42,
  "status": "complete",
  "upload_timestamp": "2024-06-01T12:00:00Z"
}
```

**Error responses:**

| Code | Error | Cause |
|------|-------|-------|
| 400 | `INVALID_FILE_TYPE` | File is not PDF, CSV, PNG or JPEG |
| 400 | `CORRUPT_FILE` | PDF cannot be parsed |
| 400 | `EMPTY_DOCUMENT` | File produces no extractable text |
| 413 | `FILE_TOO_LARGE` | Exceeds `MAX_UPLOAD_SIZE_MB` |
| 503 | `VECTOR_STORE_UNAVAILABLE` | ChromaDB unreachable |

---

### `POST /query`

Submit a natural language query. The router agent decides whether to retrieve
from the user's documents or answer from general LLM knowledge.

```bash
curl -X POST http://localhost:8000/query \
     -H "Content-Type: application/json" \
     -H "Authorization: Bearer $TOKEN" \
     -d '{"query": "What are the main findings in this document?", "top_k": 5}'
```

**Request body:**

```json
{
  "query": "What are the main findings in this document?",
  "top_k": 5
}
```

`top_k` is optional (default: `RETRIEVAL_TOP_K`). Range: 1–20.

**Response 200 — answer found:**

```json
{
  "query": "What are the main findings in this document?",
  "answer": "The document identifies three main findings: ... [Source: report.pdf, chunk 4]",
  "sources": [
    {
      "doc_id": "doc_a1b2c3d4",
      "source": "report.pdf",
      "chunk_count": 3,
      "top_score": 0.88
    }
  ],
  "route": "RETRIEVE",
  "chunks_retrieved": 5,
  "chunks_used": 3,
  "token_usage": {
    "prompt_tokens": 1240,
    "completion_tokens": 128,
    "total_tokens": 1368
  },
  "latency_ms": 1450,
  "no_result_reason": null,
  "cache_hit": false,
  "timestamp": "2024-06-01T12:00:00Z"
}
```

**Response 200 — no relevant content found:**

```json
{
  "query": "What is the capital of France?",
  "answer": null,
  "sources": [],
  "route": "RETRIEVE",
  "no_result_reason": "No chunks met the confidence threshold of 0.25. The uploaded documents do not appear to contain information relevant to this query.",
  "cache_hit": false
}
```

**Response 200 — general knowledge (DIRECT route):**

```json
{
  "query": "What is machine learning?",
  "answer": "Machine learning is a branch of artificial intelligence...",
  "sources": [],
  "route": "DIRECT",
  "chunks_retrieved": 0,
  "chunks_used": 0,
  "cache_hit": false
}
```

**Error responses:**

| Code | Error | Cause |
|------|-------|-------|
| 401 | `UNAUTHORIZED` | Missing, invalid, expired or revoked bearer token |
| 422 | Validation error | Invalid request body |
| 502 | `LLM_PROVIDER_ERROR` | LLM API returned an error |
| 503 | `VECTOR_STORE_UNAVAILABLE` | ChromaDB unreachable |
| 504 | `LLM_TIMEOUT` | LLM did not respond within `LLM_TIMEOUT_SECONDS` |

---

### `GET /logs`

Return placeholder counters for the authenticated tenant owner.

```bash
curl http://localhost:8000/logs \
     -H "Authorization: Bearer $TOKEN"
```

**Response 200:**

```json
{
  "user_id": "tnt_<generated>",
  "note": "Metrics persistence not yet implemented. Values are placeholders.",
  "request_metrics": {"total_requests": 0, "avg_latency_ms": 0},
  "cache_statistics": {"hit_rate_pct": 0.0, "cache_hits": 0, "cache_misses": 0},
  "route_decisions": {"direct_count": 0, "retrieve_count": 0},
  "documents": {"total_uploaded": 0, "total_chunks_stored": 0}
}
```

> **Note:** This endpoint is scaffolded. The route handler and response schema
> are complete, but metrics are not yet persisted between requests.
> All values currently return as zeros.

---

## 15. Example Use Cases

The platform is domain-agnostic — it accepts PDF, CSV, PNG and JPEG documents. The
following examples illustrate different query patterns, not the platform's identity.

---

### Use Case 1: Research Paper Q&A

A researcher uploads academic papers and queries them for specific information
without reading every page.

```bash
# Upload a paper
curl -X POST http://localhost:8000/upload-doc \
     -H "Authorization: Bearer $TOKEN" \
     -F "file=@attention_is_all_you_need.pdf" \
     -F "file_type=pdf"

# Query for specific findings
curl -X POST http://localhost:8000/query \
     -H "Content-Type: application/json" \
     -H "Authorization: Bearer $TOKEN" \
     -d '{"query": "What attention mechanism does the Transformer use and how many heads?"}'
```

**Expected behaviour:** The system retrieves the relevant section on multi-head
attention, assembles it as context, and the LLM answers citing the specific
chunk from the paper.

---

### Use Case 2: CSV / Tabular Data Querying

A data analyst uploads a sales CSV and asks questions without writing SQL or Python.

```bash
# Upload CSV
curl -X POST http://localhost:8000/upload-doc \
     -H "Authorization: Bearer $TOKEN" \
     -F "file=@q3_sales.csv" \
     -F "file_type=csv"

# Query for summary statistics
curl -X POST http://localhost:8000/query \
     -H "Content-Type: application/json" \
     -H "Authorization: Bearer $TOKEN" \
     -d '{"query": "Which product category had the highest revenue in Q3?"}'
```

**Expected behaviour:** CSV rows are converted to text, embedded, and retrieved
by semantic similarity. The LLM reads the relevant rows and synthesises an answer.

---

### Use Case 3: Resume / CV Analysis

An HR professional uploads candidate CVs and asks natural language questions about
qualifications, skills, or experience.

```bash
# Upload a resume
curl -X POST http://localhost:8000/upload-doc \
     -H "Authorization: Bearer $TOKEN" \
     -F "file=@candidate_resume.pdf" \
     -F "file_type=pdf"

# Query for specific information
curl -X POST http://localhost:8000/query \
     -H "Content-Type: application/json" \
     -H "Authorization: Bearer $TOKEN" \
     -d '{"query": "What programming languages does this candidate know?"}'
```

**Expected behaviour:** The relevant sections of the resume (skills, projects)
are retrieved and the LLM summarises the candidate's technical skills with
source citations.

---

### Use Case 4: General Knowledge (DIRECT Route)

When no documents are uploaded, or when the query clearly asks general knowledge,
the router bypasses retrieval.

```bash
# No documents uploaded for this user
curl -X POST http://localhost:8000/query \
     -H "Content-Type: application/json" \
     -H "Authorization: Bearer $TOKEN" \
     -d '{"query": "What is the difference between supervised and unsupervised learning?"}'
```

**Expected behaviour:** `RouterAgent` detects either zero documents (Rule 1) or
a strong general-knowledge signal (Rule 4) and routes DIRECT. The LLM answers
from training knowledge with no ChromaDB lookup. `route: "DIRECT"` in response.

---

### Use Case 5: Cache Hit Behaviour

With Redis available and no explicit `top_k`, a repeated query can hit the cache.
The response retains the original `latency_ms`. Measure elapsed time at the client.

```bash
# First query with an empty cache
curl -X POST http://localhost:8000/query \
     -H "Authorization: Bearer $TOKEN" \
     -d '{"query": "Summarise the uploaded report"}'
# Expected cache_hit is false

# Repeat before expiry or invalidation
curl -X POST http://localhost:8000/query \
     -H "Authorization: Bearer $TOKEN" \
     -d '{"query": "Summarise the uploaded report"}'
# Expected cache_hit is true
```

---

## 16. Testing and Validation

Current [authentication verification](docs/architecture/overview.md#milestone-02a) uses temporary identity databases and generated credentials.

See [Milestone 01](docs/architecture/overview.md#milestone-01) for offline MiniLM evaluation,
reproduction commands and measured results. Explicit `top_k` bypasses both cache reads
and writes. Blank questions return 422.

### Test Structure

The test suite is organised into three independent layers:

```
tests/
├── unit/          # No external services — pure Python, mocked dependencies
├── integration/   # In-process ChromaDB with deterministic vectors
├── api/           # FastAPI TestClient tests with mocked service layer
└── conftest.py    # Shared fixtures
```

### Running Tests

```bash
# Full test suite
python -m pytest -v

# Unit tests only (no infrastructure required)
python -m pytest tests/unit/ -v

# Integration and API tests (ephemeral ChromaDB and mocked API dependencies)
python -m pytest tests/integration/ tests/api/ -v

# With coverage report
python -m pytest --cov=app --cov-report=term-missing
```

### What the Tests Cover

| Area | What is tested |
|------|---------------|
| **Settings validation** | All 9 startup rules — chunk overlap, threshold range, production key check |
| **RouterAgent** | All 5 routing rules across 20+ query patterns |
| **Context assembly** | Threshold filtering, score sorting, character budget, deduplication |
| **Prompt builder** | Message structure, CONTEXT tag presence, direct prompt format |
| **ChromaRepository** | add/search/delete/count — tenant isolation, error wrapping |
| **EmbeddingService** | Model loading, batch encoding, singleton behaviour |
| **LLM providers** | LocalProvider, OllamaProvider (mocked HTTP), error handling |
| **CacheService** | Cache hit/miss, TTL variants, invalidation |
| **Middleware** | Bearer session and permission checks, error handler HTTP mapping |
| **API routes** | All endpoints — success, validation errors, service errors |
| **Integration** | End-to-end ChromaDB: add → search → delete → count |

### Validated Behaviours

The following have been verified through testing:

- **Tenant filtering:** Repository tests check filtering for distinct supplied IDs.
  Authenticated integration tests reject attempts to select another tenant.
- **No hallucination guard:** The LLM is not called when no chunks meet the
  confidence threshold. `answer` is `null`, not a hallucinated response.
- **Cache invalidation:** Uploading a new document clears that user's cache
  entries without affecting other users.
- **Summary query boost:** Queries containing summary keywords (`summarise`,
  `overview`, `full profile`, etc.) automatically retrieve more chunks (`top_k`
  ≥ 7) to produce comprehensive answers.
- **Error propagation:** ChromaDB unavailability returns 503, LLM timeout returns
  504, and validation errors return 422 — each with a structured JSON error body.

---

## 17. Screenshots

Historical examples predate bearer authentication and internal-only database ports.

### System Architecture

![Architecture](docs/screenshots/11_high_level_architecture.png)

---

### Swagger API Documentation

![Swagger](docs/screenshots/01_swagger_overview.jpeg)

---

### Document Upload

![Upload](docs/screenshots/04_document_upload.jpeg)

---

### Retrieval Query Example

![Query](docs/screenshots/05_skills_query.jpeg)

---

### Complete Profile Generation

![Profile](docs/screenshots/07_complete_profile_query.jpeg)

---

### Docker Deployment

![Docker](docs/screenshots/02_running_containers.jpeg)


---

## 18. Results Achieved

The following table maps each assignment requirement to the implementation:

| Assignment Requirement | Implementation | Status |
|----------------------|----------------|--------|
| **Multi-user system with data isolation** | Server-verified membership, tenant metadata and cache namespacing | Locally tested |
| **Document upload (PDF)** | pdfplumber-based parser, page-by-page extraction | ✅ Complete |
| **Document upload (CSV)** | pandas-based parser, rows converted to text | ✅ Complete |
| **Chunking** | LangChain RecursiveCharacterTextSplitter, 512 characters, 50 overlap | ✅ Complete |
| **Embeddings** | sentence-transformers all-MiniLM-L6-v2, 384-dimensional, CPU-capable | ✅ Complete |
| **Vector storage** | ChromaDB 0.5.3, cosine distance, persistent named volume | ✅ Complete |
| **Smart query engine — retrieval** | embed → search → filter → assemble → LLM | ✅ Complete |
| **Smart query engine — LLM response** | Configurable provider, anti-hallucination system prompt | ✅ Complete |
| **AI Agent (DIRECT vs RETRIEVE)** | RouterAgent with 5 deterministic rules | ✅ Complete |
| **POST /upload-doc** | Multipart form, sync pipeline, structured response | ✅ Complete |
| **POST /query** | Full RAG + routing + caching, structured response | ✅ Complete |
| **POST /user** | Controlled registration with password and duplicate checks | Implemented |
| **GET /logs** | Endpoint scaffolded, schema defined | ⚠️ Stub (no persistence) |
| **Caching (Redis)** | Per-tenant TTL cache, automatic invalidation on upload | ✅ Complete |
| **Performance optimisation** | Cache-first query path, singleton model, batch embeddings, routing to skip retrieval | ✅ Complete |
| **Logging** | Structured JSON logging, request_id, user_id, latency on every entry | ✅ Complete |
| **Monitoring** | Token usage tracked per response, pipeline stage latency in logs | ✅ Complete |
| **Error handling** | Domain exception hierarchy, HTTP mapping middleware, structured error bodies | ✅ Complete |
| **Dockerized deployment** | docker-compose.yml, three services, health checks, named volumes | ✅ Complete |
| **Bonus: Multi-LLM support** | Managed cloud contracts, allowlisted Ollama models, LocalProvider (dev/CI) | ✅ Complete |
| **Bonus: Cost tracking** | `token_usage` (prompt + completion + total) on every query response | ✅ Complete |
| **Bonus: Async processing** | Not implemented — upload pipeline is synchronous | ❌ Not implemented |

---

## 19. Limitations

These limitations are present in the current implementation and should be
understood before using the platform in a real production context:

1. **Synchronous document upload.** The ingestion pipeline (parse → chunk → embed
   → store) runs synchronously within the HTTP request. Latency near the 50MB
   limit has not been measured here. There is no background task queue.

2. **GET /logs returns placeholder zeros.** The endpoint and schema are implemented,
   but no metrics are persisted between requests. It always returns zeros.

3. **Approximate token counting.** The context assembly budget uses the heuristic
   `1 token ≈ 4 characters`. The `tiktoken` library (exact BPE counting for
   OpenAI models) is not installed. The approximation is conservative — it will
   never exceed the real limit, but may under-use the budget by ~10–20%.

4. **Single vector collection for all tenants.** All users' embeddings share one
   ChromaDB collection. Tenant isolation is enforced by metadata filtering, not
   physical separation. At very large scale (millions of vectors), per-tenant
   collections would be more performant.

5. **Cloud inference is unverified.** Managed OpenAI, Anthropic and Gemini
   transports use HTTPX. Contract tests use synthetic responses. Cloud routing
   requires explicit server and tenant permissions and an approved quota.

6. **Single-instance identity storage.** SQLite serializes session updates. There is no
   public role administration, password recovery or multi-workspace selector.

7. **No document deletion endpoint.** Internal deletion requires an owner session.
   Failed ingestion can roll back its own new document.

8. **RouterAgent uses string matching only.** The DIRECT/RETRIEVE decision is
   deterministic but can misroute edge cases (e.g., a question about content in
   a document that also happens to start with "what is").

---

## 20. Future Enhancements

These improvements are identified as the natural next steps for the platform:

| Priority | Enhancement | Rationale |
|----------|------------|-----------|
| High | **Async ingestion with background tasks** | Decouple upload response from processing time; use FastAPI `BackgroundTasks` or Celery |
| High | **Metrics persistence (GET /logs)** | Store per-user request counts, latency, token usage in Redis or a lightweight DB |
| Medium | **Exact token counting (tiktoken)** | Replace character approximation with BPE token counting for OpenAI models |
| Medium | **DELETE /upload-doc/{document_id}** | Allow users to remove documents and trigger cache invalidation |
| Medium | **Document re-embedding script** | `scripts/reingest.sh` — already scaffolded, needs implementation |
| Medium | **Streaming LLM responses** | Stream tokens to the client for better perceived latency on long answers |
| Low | **Per-tenant ChromaDB collections** | Scale isolation for high-volume deployments |
| Low | **Anthropic provider** | Uncomment package, add to `requirements.txt`, test |
| Low | **Tiktoken integration** | More accurate context window budgeting |
| Low | **Document management UI** | Simple web interface for upload/query/delete |

---

## 21. Author

**Harsh Kumar**  
Computer Science Engineering Student

Email: harsh.kumary07@gmail.com

LinkedIn: https://www.linkedin.com/in/harshkumar07nexus/

GitHub: https://github.com/harshkumary07-cmd

---

*This project was built as the capstone assignment for an Advanced AI/ML Engineering
internship programme. The assignment required demonstrating practical mastery of
RAG pipelines, multi-tenant system design, AI agent architecture, and production
deployment practices.*

---

<details>
<summary><strong>Quick Reference — Common Commands</strong></summary>

```bash
# Start platform
docker compose up

# Provision once and sign in as described in section 14 before using $TOKEN.

# Upload PDF
curl -X POST http://localhost:8000/upload-doc \
     -H "Authorization: Bearer $TOKEN" \
     -F "file=@document.pdf" \
     -F "file_type=pdf"

# Upload CSV
curl -X POST http://localhost:8000/upload-doc \
     -H "Authorization: Bearer $TOKEN" \
     -F "file=@data.csv" \
     -F "file_type=csv"

# Query
curl -X POST http://localhost:8000/query \
     -H "Content-Type: application/json" \
     -H "Authorization: Bearer $TOKEN" \
     -d '{"query": "What does this document say about X?"}'

# Health check
curl http://localhost:8000/health

# View API docs (development only)
open http://localhost:8000/docs
```

</details>

## Adaptive ingestion and extraction evidence

The upload route authorizes the tenant before extraction. For PDF, PNG and JPEG a
short-lived Python worker reads bytes through stdin. pdfplumber groups native
words, labels margins without deleting them and tries ruled grids or repeated
wide numeric column anchors. Each table row becomes a JSON array with empty
positions preserved. Ambiguous detected grids retain text with a warning.
Borderless detection targets isolated, aligned, single-token cells. Missed grids,
merged cells, skew, columns and multi-line headers may lose structure or order.

PDFium renders image pages with no body or sparse text over a large raster.
An existing native layer takes priority. Mixed pages suppress matching OCR lines
heuristically and warn about order. Dense pages with large images warn about
untranscribed areas. Small image regions may be missed. Pillow applies EXIF
orientation, grayscale and autocontrast. Local Tesseract uses block segmentation
then sparse mode if no words appear. Only English is enabled. Mean TSV word
confidence below 70 or absent triggers review. This is an uncalibrated heuristic.
Possible scanned tables are text only. No rotation inference for untagged scans.
CSV uses UTF-8 with optional BOM, Windows-1252 then Latin-1. Ambiguous encodings
can still yield incorrect text.

Chunks stay within elements, preserving short evidence. The splitter, MiniLM
384-dimensional vectors and retrieval defaults remain unchanged. Scalar Chroma
metadata includes tenant, source, SHA-256, parser version, page count, 1-based
page, method, zero-based element index, kind and optional confidence and
JSON-encoded native box in PDF points from the top left. Large tables can split
mid-row. Legacy vectors remain searchable without new metadata or backfill.

A 201 response retains storage status complete. Check extraction_status, warnings,
page_count and duplicate. Empty pages beside readable pages produce partial
results. Empty documents, invalid/protected input and unsupported formats fail
before embedding. OCR process failure fails the upload. Limit violations use
the file-size error family. Exact bytes in one tenant return the original ID,
name and timestamp if all indexed chunks exist, without embedding or cache
invalidation. Changed bytes create a new document. Failed writes use best-effort
rollback. Retry incomplete sets. Inspect orphan chunks after crashes. Locks
serialize identical uploads within one process only. Multiple replicas need
coordinated writes before scaling.

Defaults limit uploads to 50 MiB, MAX_DOCUMENT_PAGES to 60, MAX_IMAGE_PIXELS to
8 million, OCR_DPI to 180, MAX_EXTRACTED_CHARS to 500000, MAX_TABLE_CELLS to
5000 per digital table or entire CSV including header. CSV also has a byte
ceiling of four times the character limit. PDF layout checks cap edges and
grid complexity. Ingestion allows 4096 chunks and two active jobs per process.
OCR_TIMEOUT_SECONDS is 15 per attempt with one OpenMP thread. UPLOAD_TIMEOUT_SECONDS
is 120 for the parser subprocess only. Linux applies a 1 GiB virtual address
limit in the worker. Windows lacks that hard limit. Parser allocations may precede
layout checks. Neither multipart spooling, queued bytes, total child memory nor
embedding time has a global budget here. Enforce gateway limits and process
isolation before public use. A worker deadline can leave OCR finishing separately.

Install Python dependencies with `python -m pip install -r requirements-dev.txt`.
ReportLab 4.4.4 generates synthetic data only. Pillow >=12.2.0,<14 and pypdfium2 >=5.9.0,<6 are direct
runtime requirements. CI installs Tesseract and checks English data before
the document suite on pushes and the integration suite on pull requests. Host versions were 12.2.0 and 5.9.0, container versions
13.0.0 and 5.16.1. Install Tesseract 5 with eng on PATH or under Program Files
in Tesseract-OCR. Debian uses `apt-get install tesseract-ocr tesseract-ocr-eng`.
Check `tesseract --list-langs`. OCR_LANGUAGE accepts eng. Local CPU execution
worked on Windows and Linux without extra neural model downloads. PaddleOCR
was not benchmarked. Docker image size increased from 10888885976 to 11017814279
bytes. Final app cgroup peak was 713887744 bytes during the small synthetic run,
excluding external services. Builds use distribution packages and a cached model,
so exact binary versions may drift.

### Reproduce the extraction comparison

From a checkout containing commit 449b7eb, in the activated environment run

```powershell
foreach ($split in 'dev','held') {
    python -m scripts.evaluate_extraction --split $split --baseline
    python -m scripts.evaluate_extraction --split $split
    python -m scripts.evaluate --split $split
}
python -m pytest -p no:cacheprovider --basetemp "$env:TEMP\rag-$([guid]::NewGuid())" -ra --cov=app --cov-report=term
ruff check . --no-cache
mypy app/ --ignore-missing-imports
python -m pip check
```

For Docker use the verified Docker procedure above with a fresh rag03 prefix,
an unused loopback port, cached build via `docker compose build app` and
`python -m scripts.verify_runtime --documents` in place of --compose.
Stop only that project with `docker compose stop -t 45`. The driver provisions
synthetic users and leaves their data in isolated volumes.

Windows Tesseract 5.5.3.20260724. Each split has one generated example per row
plus blank and corrupt PDFs. References are the generator's original strings,
page lists and row matrices. Held-out facts differ but share templates.
Whitespace collapses to single spaces, case and punctuation retained.
Flatten cells in row order for text scoring. Empty output scores as deletions.
CER and WER divide Levenshtein edits by reference characters or whitespace
tokens. Numbers count multiset matches over reference numeric occurrences,
including dates, signs, dollar symbols and decimals. Fields count exact substring
hits over expected fields. Order requires every first occurrence in sequence.
Pages count pages with every field in its expected page over expected pages.
Cells count equal positions including blanks over reference cells. Shape checks
the ordered row widths. Substrings can overcount and these recall measures
do not penalize extra content. Time is a single in-process wall-clock sample
excluding fixture generation, parser worker startup and indexing. No per-case
memory measurement. Dashes mean inapplicable. Left is 449b7eb and right is current.

| Split / case | CER | WER | Numbers | Fields | Order | Pages | Cells | Shape | ms |
|---|---|---|---|---|---|---|---|---|---|
| dev native | 0/115 -> 0/115 | 0/17 -> 0/17 | 1/1 -> 1/1 | 3/3 -> 3/3 | true -> true | 0/1 -> 1/1 | - | - | 5.5 -> 5.9 |
| dev columns | 98/189 -> 0/189 | 14/28 -> 0/28 | 3/3 -> 3/3 | 6/6 -> 6/6 | false -> true | 0/1 -> 1/1 | - | - | 7.7 -> 8.3 |
| dev technical | 0/189 -> 0/189 | 0/28 -> 0/28 | 3/3 -> 3/3 | 6/6 -> 6/6 | true -> true | 0/2 -> 2/2 | - | - | 3.8 -> 12.4 |
| dev scan | 115/115 -> 0/115 | 17/17 -> 0/17 | 0/1 -> 1/1 | 0/3 -> 3/3 | false -> true | 0/1 -> 1/1 | - | - | 1.9 -> 307.4 |
| dev mixed | 116/189 -> 0/189 | 17/28 -> 0/28 | 2/3 -> 3/3 | 3/6 -> 6/6 | false -> true | 0/2 -> 2/2 | - | - | 2.4 -> 302.3 |
| dev image | 115/115 -> 0/115 | 17/17 -> 0/17 | 0/1 -> 1/1 | 0/3 -> 3/3 | false -> true | 0/1 -> 1/1 | - | - | 0 -> 199.7 |
| dev bordered | 44/44 -> 0/44 | 8/8 -> 0/8 | 0/5 -> 5/5 | 0/8 -> 8/8 | false -> true | 0/1 -> 1/1 | 0/9 -> 9/9 | false -> true | 2.1 -> 7.3 |
| dev borderless | 44/44 -> 0/44 | 8/8 -> 0/8 | 0/5 -> 5/5 | 0/8 -> 8/8 | false -> true | 0/1 -> 1/1 | 0/9 -> 9/9 | false -> true | 1.7 -> 3.9 |
| dev scan_table | 44/44 -> 0/44 | 8/8 -> 0/8 | 0/5 -> 5/5 | 0/8 -> 8/8 | false -> true | 0/1 -> 1/1 | 0/9 -> 0/9 | false -> false | 2.2 -> 472.1 |
| dev numbers | 28/28 -> 0/28 | 4/4 -> 0/4 | 0/3 -> 3/3 | 0/3 -> 3/3 | false -> true | 0/1 -> 1/1 | - | - | 1.9 -> 2.9 |
| held native | 0/115 -> 0/115 | 0/17 -> 0/17 | 1/1 -> 1/1 | 3/3 -> 3/3 | true -> true | 0/1 -> 1/1 | - | - | 7.4 -> 6.6 |
| held columns | 91/185 -> 91/185 | 14/28 -> 14/28 | 3/3 -> 3/3 | 6/6 -> 6/6 | false -> false | 0/1 -> 1/1 | - | - | 7.8 -> 7.5 |
| held technical | 0/185 -> 0/185 | 0/28 -> 0/28 | 3/3 -> 3/3 | 6/6 -> 6/6 | true -> true | 0/2 -> 2/2 | - | - | 7.7 -> 6.9 |
| held scan | 115/115 -> 0/115 | 17/17 -> 0/17 | 0/1 -> 1/1 | 0/3 -> 3/3 | false -> true | 0/1 -> 1/1 | - | - | 1.8 -> 296.8 |
| held mixed | 116/185 -> 0/185 | 17/28 -> 0/28 | 2/3 -> 3/3 | 3/6 -> 6/6 | false -> true | 0/2 -> 2/2 | - | - | 2.4 -> 261.9 |
| held image | 115/115 -> 0/115 | 17/17 -> 0/17 | 0/1 -> 1/1 | 0/3 -> 3/3 | false -> true | 0/1 -> 1/1 | - | - | 0 -> 221.7 |
| held bordered | 44/44 -> 0/44 | 8/8 -> 0/8 | 0/5 -> 5/5 | 0/8 -> 8/8 | false -> true | 0/1 -> 1/1 | 0/9 -> 9/9 | false -> true | 2.4 -> 7.3 |
| held borderless | 44/44 -> 0/44 | 8/8 -> 0/8 | 0/5 -> 5/5 | 0/8 -> 8/8 | false -> true | 0/1 -> 1/1 | 0/9 -> 9/9 | false -> true | 2.8 -> 4.3 |
| held scan_table | 44/44 -> 0/44 | 8/8 -> 0/8 | 0/5 -> 5/5 | 0/8 -> 8/8 | false -> true | 0/1 -> 1/1 | 0/9 -> 0/9 | false -> false | 1.7 -> 439 |
| held numbers | 28/28 -> 0/28 | 4/4 -> 0/4 | 0/3 -> 3/3 | 0/3 -> 3/3 | false -> true | 0/1 -> 1/1 | - | - | 3.7 -> 2.4 |

Blank and corrupt inputs were rejected correctly in both versions on each split
(2/2 each). Blank/corrupt times in ms were 1.2/0 to 1.9/0.1 on dev and
1.2/0 to 2/0.1 on held. Legacy image support was absent. Legacy scans, table
fixtures and standalone numbers produced no usable text. Both current scanned
tables returned partial status. The held-out columns interleaved despite full
field recall. Clean synthetic scans provide no estimate for noisy real pages.
