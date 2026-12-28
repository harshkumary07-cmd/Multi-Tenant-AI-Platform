# Architecture Overview

## Service Graph

```
Client
  │
  ▼
TenantContextMiddleware   ← verifies bearer and role, stores request.state.auth
  │
RequestLoggerMiddleware   ← stamps request_id, logs entry/exit
  │
ErrorHandlerMiddleware    ← maps PlatformError → HTTP status codes
  │
Route Handler             ← FastAPI async endpoint
  │
  ├─ POST /upload-doc ──→ DocumentService
  │                           ├── parse_pdf / parse_csv
  │                           ├── chunk_text (RecursiveCharacterTextSplitter)
  │                           ├── embed_chunks (SentenceTransformer)
  │                           ├── ChromaRepository.add_chunks(user_id=...)
  │                           └── CacheService.invalidate_user_cache(user_id)
  │
  └─ POST /query ────────→ CachedQueryService
                               ├── CacheService.get(user_id, query)  [HIT → return]
                               └── RoutedQueryService.query()
                                       ├── RouterAgent.decide()
                                       │       ├── Rule 1: no documents → DIRECT
                                       │       ├── Rule 2: filename signal → RETRIEVE
                                       │       ├── Rule 3: RETRIEVE keywords → RETRIEVE
                                       │       ├── Rule 4: DIRECT keywords → DIRECT
                                       │       └── Rule 5: ambiguous → RETRIEVE (default)
                                       ├── DIRECT path: build_direct_messages → LLM
                                       └── RETRIEVE path: QueryService.query()
                                               ├── embed_single(query)
                                               ├── ChromaRepository.search_chunks(user_id=...)
                                               ├── assemble_context (threshold + budget)
                                               ├── build_messages (system + context + query)
                                               └── LLMProvider.generate()
```

## Milestone 02A

### Identity and ownership

`app/repositories/auth_repository.py` initializes SQLite schema version 1. Users have a
case-insensitive unique login, immutable random ID, Argon2id hash and active flag. Tenants
have separate generated IDs. Memberships use a compound primary key (user, tenant), an
active flag and a constrained role. Sessions reference that pair and contain only a SHA-256
digest of the random credential plus issue, last-use and expiry times. Attempts store
digest keys, counters and window boundaries. Short-lived connections enable foreign keys,
use bound parameters and close after commit or rollback. Provisioning inserts all three
identity records in one transaction. Unknown schema versions fail closed.

`app/services/auth_service.py` generates 32 random bytes per opaque token. Passwords use
argon2-cffi with Argon2id, 32 MiB, two iterations and one lane. Two concurrent operations
per process bound the hashing working memory to roughly 64 MiB plus overhead. Saturation
returns 503. A dummy verification covers unknown accounts. Valid logins can rehash older
parameters. Credentials accept 15 to 128 characters. Benchmark before increasing workers.
See [OWASP password storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html).

`TenantContextMiddleware` uses an explicit method/path policy before multipart parsing,
dependency resolution, cache access, embeddings or generation. Every protected request
checks expiry, active user, tenant, membership and current role in a write transaction.
Logout deletes the session. Existing in-flight work can finish. An inactive membership
blocks use while disabled. Delete its sessions for permanent revocation before reactivation.
This version requires one active membership at login. The CLI creates a personal owner
account. Existing editor/viewer memberships are enforced server-side. No public membership
management or workspace switching is available.

| Operation | Required role |
|---|---|
| Query (both routes, including cache hits), logout | Viewer, editor or owner |
| Ingest and invalidate this tenant's answers | Editor or owner |
| Read placeholder metrics, internal document deletion | Owner |

`get_current_user_id` supplies the verified **tenant** to existing storage services. The
request logger binds the authenticated account separately. All tenant readers share the
same corpus. The internal repository expects trusted callers. New document IDs use full
UUID4 values, physical Chroma IDs include tenant ID, and deletion applies tenant and
document filters at lookup and removal. The owner-only service checks live authorization.
Upload rollback can only clean up its own new ID. Redis uses `query:v2:{tenant}:{digest}`
with ownership checks on read and write. Invalidations scan only that tenant's namespace.
Cache invalidation remains best-effort, so a Redis fault or racing write can retain stale
answers until TTL expiry. Explicit top_k bypasses caching.

### Setup and migration

| Setting | Default and policy |
|---|---|
| AUTH_DATABASE_PATH | data/auth.sqlite3 locally, /app/data/auth.sqlite3 on the Compose identity volume |
| AUTH_REGISTRATION_ENABLED | false, rejected if true in production |
| AUTH_SESSION_TTL_SECONDS | 3600 absolute, maximum 86400 |
| AUTH_IDLE_TIMEOUT_SECONDS | 900, no greater than absolute lifetime |
| AUTH_LOGIN_RATE_LIMIT | 5 attempts per normalized login and ten times that per peer |
| AUTH_LOGIN_WINDOW_SECONDS | 300 seconds, fixed window from first attempt |
| CORS_ORIGINS | JSON list, empty by default, e.g. `["https://app.example.org"]` |

Use the same environment and service account for provisioning and serving. Development may
create a missing database. Staging and production require prior initialization. Production
requires an absolute file path. No accounts, passwords or tokens are seeded.

```bash
python -m scripts.manage_auth init
python -m scripts.manage_auth provision alice
```

The CLI prompts privately and never takes a password on the command line. Keep the database
on local persistent storage with restricted directory permissions and OS ACLs. Exclude it
from source, build contexts and public backups. Back up identity data separately and test
restoration offline. Restoring an old backup may restore revoked sessions, so invalidate
restored sessions before serving traffic. SQLite serializes writes and is intended for one
instance. Protect the CLI and filesystem as privileged access.

Historical vectors stay in the original CHROMA_COLLECTION_NAME. The app opens the separate
`auth_v2_<CHROMA_COLLECTION_NAME>` collection (base name at most 55 characters). Reserve this
namespace for authenticated data. Keep the collection setting stable. Never run an old
unauthenticated service against the protected collection. Prior Redis keys are ignored.
After separate approval, an operator can inspect counts on an isolated historical copy:

```bash
python -m scripts.manage_auth dry-run
```

This command uses get_collection and paginated metadata reads only. It prints aggregate
counts without names or document contents. **No mapping command exists.** Preserve backups,
verify ownership independently and obtain separate approval before any future mapping.
Matching a legacy name is insufficient proof of ownership.

### Deployment limits

- Terminate HTTPS at a trusted proxy and restrict backend reachability. Forward Authorization
  only over a protected connection. Strip untrusted forwarded headers, reject duplicate
  credentials and cap request sizes at the proxy. Disable request body, token and URL
  logging throughout the chain. Never put secrets in URLs. Use explicit browser origins.
- The Docker command disables Uvicorn proxy header interpretation and access logging.
  Throttling uses the socket peer and a separate account budget, including successful
  attempts. It never reads forwarded IP headers. A shared proxy can exhaust the peer budget
  for multiple clients. Set a separate trusted edge limit. Registration has its own buckets.
  Rate limits and authentication use SQLite even if Redis is down. Database failures deny
  access with 503. Application startup still requires Redis and Chroma.
- Only loopback port 8000 is published. Backing services must stay private. Restrict access
  to the Docker network. Verify the heartbeat probe, non-root model cache, data volume,
  trusted proxy and restart behavior before deployment. Large uploads and synchronous work
  still need ingress limits and concurrency testing. Review hosted providers separately.
- HTTP bearer tokens are replayable if stolen. No MFA, password recovery, distributed
  session store, token refresh or per-document access control is offered. The application
  assumes trusted storage and operators. No public deployment was verified.

### Local verification

On Windows with Python 3.12.10 the isolated suite passed 702 tests with 91.60% coverage
under the existing exclusions. Pydantic is pinned to the tested 2.7.4 because LangChain Core 0.2.43 requires at least that version on Python 3.12.4 and newer. The 43 isolation and 124 API/integration tests overlap.
The three new security test modules passed 42 tests. Eight simultaneous login requests sharing a two-attempt budget produced two 401 responses and six 429 responses. Ruff, mypy (57 app files), pip check
and Compose configuration validation passed. Compare against eaaeb18 using the same
retrieval commands below. The original five endpoints retain their success response
shapes. Login and logout were added, registration requires a password, protected routes
require bearer authentication, and validation errors omit rejected values.

The two-tenant test uses temporary SQLite, real Argon2id, FastAPI, actual CSV parsing and
ephemeral Chroma with deterministic embeddings, a memory cache and LocalProvider.
It covers concurrent tenants, matching questions, revoked sessions, role changes,
cross-tenant denial, cache invalidation and historical quarantine. The separate API smoke
benchmark used real cached MiniLM with 100 misses and 100 hits, verifying source ownership.
Final TestClient p50/p95 measured 21.917/34.148 ms on misses and 6.367/8.403 ms on hits.
The dictionary cache and deterministic LocalProvider exclude live network and LLM latency.
The existing environment lacked the declared OpenAI SDK. A second full suite with
openai 1.30.0 supplied from a temporary directory also passed all 702 tests, with
provider calls mocked. Dependency resolution passed against that environment. A clean
CI installation remains unverified.
All 12 retrieval configurations at K=5 matched the Milestone 01 quality table. No real
Redis, networked Chroma, remote LLM, container build/startup, hosted CI, historical
database access or migration was tested. Docker Desktop's engine pipe was unavailable.
The following Milestone 01 section records the earlier baseline, including its former P0.

## Key Design Decisions

See `docs/adr/` for the full Architecture Decision Records:

- **ADR-001**: Single ChromaDB collection with `user_id` metadata filter (vs per-user collections)
- **ADR-002**: Synchronous document upload (vs async queue) — 201 means immediately queryable
- **ADR-003**: Deterministic rule-based router. Routing requires a document count and string matching without an LLM call.

## Token Estimation

Context assembly uses its own character budget in `app/rag/context_assembler.py`. The current implementation uses a 4-chars-per-token approximation. To upgrade to exact tokenisation (e.g. tiktoken for OpenAI, Anthropic tokeniser for Claude), update both the assembler and `app/rag/token_utils.py`.

## Milestone 01

Historical snapshot before authentication. The risk register and timings describe that revision.

### Baseline and priorities

Inspected clean main at f2b330b (also origin/main locally). No existing labeled retrieval runner was found. The original suite passed 639 tests after using a fresh pytest temp directory. The default Windows temp location denied access to 13 integration fixtures on the first attempt (626 passed). No remote changes.

| Priority | Evidence and impact | Decision |
|---|---|---|
| P0 | `app/api/routes/user.py` returns a stateless registration. `app/middleware/tenant_context.py` and `app/config/dependencies.py` trust the caller's header. A valid foreign ID selects that tenant for reads, writes and invalidation. `docker-compose.yml` also publishes Redis and Chroma ports. | Keep private. Require a verified principal bound to tenant membership before exposure. Authentication changes need separate approval. |
| P1 | `app/cache/cache_service.py` interpolates IDs into Redis SCAN patterns. The previous nonblank check admitted glob syntax. `app/services/cached_query_service.py` previously reused answers across top_k values. | Reject duplicate and malformed headers using registration syntax, verify cached ownership in both directions, bypass default cache for overrides. Old entries expire by TTL. Internal callers must still pass valid IDs. |
| P1 | `app/repositories/chroma_repository.py` filters searches and counts by tenant and selects deletion IDs by tenant plus document. No public delete route in `main.py`. `app/services/document_service.py` generates eight hex digits and `app/vectorstore/tenant.py` omits tenant from chunk IDs. | Added read-side checks for tenant and document metadata. Global ID collisions remain possible. Repeat uploads create distinct records. Consider longer IDs and idempotency after compatibility review. |
| P1 | `app/api/routes/upload.py` reads the full file before validation. Both upload and `app/api/routes/query.py` run synchronous work inside async handlers. Upload timeout has no enforcement in DocumentService. | Bound ingress and measure concurrent requests before claiming capacity. |
| P1 | `main.py` starts Chroma, embeddings and Redis before serving. `docker-compose.yml` uses a constant-success Chroma probe and leaves the app port for Chroma at the environment value (example 8001, internal 8000). `Dockerfile` caches under /root while runtime HOME is /home/appuser. | Verify internal port, readiness and non-root offline model access before deployment. Compose syntax passed. Docker engine unavailable, image and real startup unverified. |
| P2 | `app/agents/router_agent.py` counts documents via a metadata scan. General question prefixes can skip retrieval. `app/services/query_service.py` raises summary K to at least seven. | Evaluate routing separately. Reject whitespace-only queries and negative chunk overlap early. |
| P2 | `app/middleware/error_handler.py` returns domain messages which can contain upstream details. `app/logging/formatters.py` structures exceptions. `app/api/routes/logs.py` returns placeholder counters. | Review redaction before exposure. Use measured timings below instead of placeholder metrics. |
| P2 | `requirements.txt` and `requirements-dev.txt` pin direct packages only. Anthropic is optional and commented out. CI in `.github/workflows/ci.yml` uses latest Chroma on PRs while Compose pins 0.5.3. `tests/integration/test_chroma_repository.py` creates its own ephemeral fixture despite `tests/conftest.py`. | Added pip check to the existing unit job. Existing push lint/unit and PR integration/API/build jobs discover tests automatically. No hosted run or fresh install verified. |
| P3 | `scripts/reingest.sh` is a placeholder. `app/config/settings.py` uses historical token names for character counts. | Preserve names and defaults. Plan reindexing before changing models or splitting. |

### How retrieval works

1. `app/rag/parsers/pdf_parser.py` cleans and joins pages, dropping short pages and often flattening layout. `app/rag/parsers/csv_parser.py` labels nonempty cells and joins rows. Page and row offsets are lost.
2. `app/services/chunking_service.py` tries paragraphs, lines, sentence breaks, spaces and finally characters. The default is 512 characters with up to 50 overlap. Whole sections can produce zero overlap. Fragments under 20 characters are dropped. Empty output raises an error. Repeated passages survive. The large-input test checks 100,005 characters, overlap, IDs and metadata.
3. `app/services/embedding_service.py` maps each chunk and question to normalized 384-dimensional vectors with the same MiniLM encoder. Similar meanings can be nearby without identical words. Batch size defaults to 100. The repository writes batches of 100 with source, document, tenant and chunk index. Cosine similarity is one minus Chroma distance.
4. Upload invalidates tenant cache entries. Ordinary queries use a tenant prefix and a digest of lowercased whitespace-normalized text. Redis errors degrade to misses or skipped writes after startup. Answer and empty-result defaults are 1800 and 300 seconds. A hit bypasses routing. Its stored latency describes the original response.
5. On misses the router uses document count, filename and keyword rules. DIRECT goes to the provider. RETRIEVE filters by similarity, packs approximately 2,000 tokens, groups citations by document and calls the provider with `app/rag/prompt_builder.py` messages. No passing candidates means no generation. `app/services/llm_service.py` LocalProvider is a deterministic development stub.

### Reproduction

Use an activated isolated environment from the repository root. CI targets Python 3.11. The recorded run used Windows x64, Python 3.12.10, Intel family 6 model 183, two Torch CPU threads, Torch 2.12.0, NumPy 1.26.4, Transformers 4.57.6, sentence-transformers 3.0.1, Chroma 0.5.3 and cached all-MiniLM-L6-v2 snapshot 1110a243fdf4706b3f48f1d95db1a4f5529b4d41 (256 model tokens). Both scripts require local weights and disable model downloads. Use the same cache revision to compare runs.

```powershell
python -m pip install -r requirements-dev.txt
python -m pip check
$env:LLM_PROVIDER = 'local'
$env:APP_ENV = 'development'
$env:LLM_API_KEY = 'changeme'
python -m pytest -p no:cacheprovider --basetemp "$env:TEMP\rag-$([guid]::NewGuid())" --cov=app
python -m pytest -m isolation --basetemp "$env:TEMP\rag-$([guid]::NewGuid())"
ruff check .
mypy app/ --ignore-missing-imports
docker compose config -q
python -m scripts.evaluate --split dev --k 1 3 5 10 --repeat 6
python -m scripts.evaluate --split held --k 1 3 5 10 --repeat 6
python -m scripts.benchmark_api
```

### Retrieval benchmark

`scripts/evaluation_data.py` defines 14 synthetic manuals for two tenants. Each case has a split-specific ID, question, category, tenant and evidence keys. Keys resolve to source and exact expected sentences. Empty labels mean abstain or clarify. Development has 24 positives and 6 negatives. Held-out has 14 and 4. Questions are disjoint but share the corpus and some facts. The corpus has repeated boilerplate, end sections, historical conflicts and overlapping topics. It is small and intentionally structured.

`scripts/evaluate.py` indexes parsed text through the real splitter, encoder and ephemeral cosine repository. Each grid point uses the same questions. Request the largest K once and score prefixes after applying inclusive thresholds. The default in Settings is 0.25 and .env.example uses 0.35. This excludes routing, prompt budget, caches and generation. Quality uses the first pass only. Keep the baseline fixed so changes can be attributed to one setting at a time.

At K, count each relevant document at its first chunk rank only. Repeats consume positions. Recall divides hits by relevant documents, precision by K including empty slots. Hit rate averages any-hit indicators. MRR averages reciprocal first-hit rank with zero for misses. Binary nDCG divides summed gains 1/log2(rank+1) by the best possible sum at K. No graded judgments were invented. For [X,A,A] with A and B relevant, recall is 1/2, precision 1/3, reciprocal rank 1/2 and hit 1. Complete requires every exact evidence sentence in a returned chunk of its own source. Average each metric over positives only. Negative acceptance is the fraction of negatives with any passing chunk, lower is better. It does not measure hallucinations.

| Split | Size/overlap | Threshold | Recall@5 | Precision@5 | MRR@5 | Hit@5 | nDCG@5 | Complete | Negative accepted |
|---|---|---|---|---|---|---|---|---|---|
| Dev | 512/50 | .25 | .9792 | .2333 | 1 | 1 | .9839 | 23/24 | 3/6 |
| Dev | 256/50 or 256/0 | .25 | 1 | .2417 | 1 | 1 | .9967 | 24/24 | 4/6 |
| Dev | All three | .35 | .9167 | .2167 | .9583 | .9583 | .9261 | 21/24 | 1/6 |
| Held | 512/50 | .25 | 1 | .2571 | 1 | 1 | 1 | 14/14 | 2/4 |
| Held | 256/50 or 256/0 | .25 | 1 | .2571 | 1 | 1 | .9943 | 14/14 | 2/4 |
| Held | 512/50 | .35 | .8214 | .2143 | .8571 | .8571 | .8295 | 11/14 | 2/4 |
| Held | 256/50 or 256/0 | .35 | .9286 | .2429 | .9286 | .9286 | .9228 | 12/14 | 2/4 |

Keep 512/50 and leave thresholds unchanged. Smaller chunks added 14 vectors and one development false acceptance without improving held-out evidence. Higher thresholds lost held-out positives with no reduction in negative acceptance. The overlap variants tied on these section boundaries. Development baseline recall rose from .8958 at K=1 to .9792 at K=3 and stayed there through 10. More slots can lower precision without gaining evidence. No case for reranking yet.

### Performance and verification

Sequential local measurements in milliseconds. Index time includes splitting, embedding and insertion once per configuration. Model loading is excluded and the first setup may carry warm-up overhead. Six passes give 180 dev and 108 held timings per configuration. Nearest-rank p50/p95 includes query embedding and top-10 search.

| Characters | Chunks | Dev index | Dev p50/p95 | Held index | Held p50/p95 |
|---|---|---|---|---|---|
| 512/50 | 26 | 1055.06 | 11.878 / 15.778 | 1230.21 | 13.941 / 16.447 |
| 256/50 | 40 | 581.65 | 12.793 / 15.520 | 605.04 | 12.209 / 16.137 |
| 256/0 | 40 | 517.79 | 12.462 / 15.972 | 605.66 | 14.098 / 16.230 |

`scripts/benchmark_api.py` entered FastAPI lifespan and checked health, two one-row CSV uploads (345.298 and 21.973 ms), then 50 query pairs per tenant. Real parsing, MiniLM and ephemeral Chroma ran with a dictionary Redis substitute and LocalProvider. TestClient request p50/p95 was 20.175/22.372 ms for 100 misses and 4.722/5.255 ms for 100 hits. Each response cited the expected tenant file. This controlled sequence cannot estimate production hit rate, concurrency, network latency, answer accuracy, usage or cost. Chroma logged PostHog 7.18.0 capture signature errors despite disabled telemetry. pip check passed but cannot detect this runtime mismatch.

Final local tests passed 660/660, including 99 API/integration tests and 17 isolation-marked tests (overlapping subsets). Coverage 90.26% excludes dependencies.py by pyproject configuration. Ruff and mypy passed under existing exclusions. API tests mock services, storage tests use real in-process Chroma with synthetic vectors. The duplicate upload test mocks encoding. The isolation subset tests input validation and data scoping. A separate P0 characterization test passes when the API accepts a different claimed tenant on /logs. Authentication remains unverified and absent. No live Redis, Chroma HTTP, hosted model, Ollama, Docker build or remote CI verification.

### Interview practice and independent exercises

- Why can perfect hit rate hide missing evidence? Add a per-category completeness report and check it against the overall weighted total.
- When does overlap preserve a fact? Create a long paragraph with a fact straddling character 512 and compare zero and 50 overlap.
- How does tenant filtering differ from authentication? Draw the identity trust boundary and design a denial test for a verified principal claiming another tenant.
- Why might a good retriever never run? Label ten routing examples and calculate how often DIRECT skips required evidence. Reserve new unseen questions for future tuning.
