# Architecture Overview

The [current Atlas diagrams](atlas.md) describe the managed runtime. This earlier service graph also covers the compatibility path.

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
| Read analytics and logs, delete documents | Owner |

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

## Milestone 04 retrieval experiments

The shipped defaults remain `CHUNK_STRATEGY=fixed` (512 characters, overlap 50)
and `SEARCH_MODE=legacy` (cosine at least 0.25, K=5). The candidate improved
evidence completeness but accepted more negatives on the final split. Do not
promote it on these results. To reproduce the candidate on a new isolated index:

```dotenv
CHUNK_STRATEGY=structure
PASSAGE_TOKENS=128
PASSAGE_OVERLAP=12
SEARCH_MODE=hybrid
SEARCH_DEPTH=20
RRF_K=10
SEARCH_FLOOR=0.25
EVIDENCE_COVERAGE=0
RERANK_MINIMUM=0
LOCAL_RERANKER=
```

### Production path and limits

- Authorization still supplies the tenant before cache access. DIRECT routing
  bypasses retrieval. Use document-specific requests for retrieval tests.
  The cache namespace includes the document ID revision, strategy, chunking,
  model, provider, reranker path, collection, thresholds and algorithm versions.
  The v2 retrieval fingerprint includes the pinned reranker revision and Chroma
  endpoint. Optional reranker failures bypass cache writes for both answers and
  no-evidence results. Explicit top-K requests continue bypassing cache.
- New chunks carry index schema 2, chunk configuration, model and existing parser,
  page and element metadata. Legacy missing model tags assume MiniLM. Changing
  strategy does not rechunk old vectors and duplicate upload returns the original.
  To migrate later, separately authorize a tenant-scoped export, create a new
  collection, ingest verified originals with ownership and ID mappings, audit
  counts, retrieval, cache isolation and model dimensions, then switch collection
  with the old collection retained for rollback. No migration was run.
- MiniLM uses a 256-token window including two special tokens. Repeating AX-001
  followed by a comma 73 times gives 511 characters and 294 tokens before
  truncation. Fixed mode retains that risk. Token mode slices source offsets and
  prefers word boundaries. Structure mode also prefers newlines and sentences
  within each extraction element. It repeats a digital table's first row in
  bounded groups. A header plus one oversized row raises a resource error.
  OCR tables remain plain text. Long queries log a warning and dense encoding
  uses the prefix. The context limit remains an approximate 8000 characters.
- SEARCH_MODE accepts legacy, dense, bm25 and hybrid. Advanced dense retrieves
  from Chroma. BM25 uses k1=1.2, b=0.75 and positive log IDF, with case folding,
  compact stop words and punctuation-aware identifiers. BM25-only ranking still
  computes a query embedding for compatible source scores. A filtered Chroma
  read supplies only the authenticated tenant on each lexical cache miss.
  Ownership, ID prefix, dimension and model are checked. Above 1024 chunks
  the request fails explicitly. No persistent side index or refresh worker.
  New writes and deletions appear on the next read. Independent dense and sparse
  reads are not one transaction during concurrent writes. The cap bounds rows,
  not total bytes. Snapshot plus BM25 p50/p95 for 30 local synthetic searches
  with 32, 256 and 1024 passages was 1.97/2.11, 12.95/13.78 and 53.22/58.68 ms.
- Fusion adds 1/(RRF_K + one-based rank) once per list per ID. Missing entries
  contribute zero. Ties use chunk IDs. Context preserves rank, while source
  scores remain cosine similarities. Set SEARCH_FLOOR explicitly for the
  candidate. Zero disables its cosine and identifier gate. A positive floor
  keeps strong cosine matches or exact mixed alphanumeric identifiers and
  requires all such identifiers among the leading results. EVIDENCE_COVERAGE
  optionally gates content-word coverage and requires numeric terms.
  Near-duplicate suppression uses term-set Jaccard at least 0.94 with a numeric
  difference guard. This can miss changes in word order or negation. No evidence
  returns the existing null answer. Similarity does not prove answerability.
- Optional LOCAL_RERANKER points to an existing local safetensors directory.
  Tested cross-encoder/ms-marco-MiniLM-L6-v2 revision
  233902d25c440f23af6f7d6e94d2946bac0bee0a on CPU. Serialized inference
  uses at most ten pairs, batches of four, maximum 512 tokens per pair.
  Errors or overlong pairs log a warning and retain prior order. A positive
  RERANK_MINIMUM gates the best sigmoid score and fails closed on model failure.
  Scores are uncalibrated. No model weights are included in the repository.

### Reproduction and scope

Use the existing development environment, local MiniLM and Tesseract English.
The historical benchmark remains separate. For the cross-encoder rows point
BENCH_RERANKER at the approved snapshot, otherwise omit the variable.

```powershell
$env:HF_HUB_OFFLINE="1"
$env:TRANSFORMERS_OFFLINE="1"
$env:OMP_NUM_THREADS="2"
$env:BENCH_RERANKER="$HOME\.cache\huggingface\hub\models--cross-encoder--ms-marco-MiniLM-L6-v2\snapshots\233902d25c440f23af6f7d6e94d2946bac0bee0a"
python -m scripts.evaluate --split dev
python -m scripts.evaluate --split held
python -m scripts.evaluate_retrieval dev
python -m scripts.evaluate_retrieval val
python -m scripts.evaluate_retrieval test
# Only with a dedicated empty Redis bound to localhost on 16405 and local TinyLlama
$env:HYBRID_REDIS_PORT="16405"
python -m scripts.benchmark_api
```

The host smoke uses FastAPI TestClient, real SQLite identity, local embeddings,
in-process Chroma, real Redis and Ollama. The ablation excludes routing, network,
cache and generation. Each split uses two tenant partitions, ten synthetic
documents and 42 queries (30 answerable and 12 negative). Direct, identifier,
table, paraphrase and multi-source-span labels follow the generator. Negative
subgroups use a fixed positional partition of missing facts and two ambiguous
probes. These labels do not measure difficulty independently. The author saw
all source facts and templates. Test outcomes were withheld until selection.
No retuning on test. Shared layout, padding and table templates, small tenant
sizes and exact substring scoring limit generalization. Never reuse test as blind.

For each K, count a source fact once on its first exact occurrence in the
correct document. Recall is the fraction of facts found. Precision divides
passages contributing new facts by K, even if fewer are returned. Hit and
complete require any and all facts respectively. MRR uses the first contributing
rank. Evidence nDCG averages 1/log2(1+first rank) over facts with zero for misses,
using ideal co-location at rank one. Coverage means any returned evidence on an
answerable query, even irrelevant evidence. False rejection is its complement.
Negative acceptance means any result on a negative query. Count and token means
include all queries, with MiniLM special tokens per passage, excluding prompt
headers. Times are nearest-rank milliseconds for 42 top-ten searches with
precomputed vectors. Smaller K uses prefixes except gates that depend on K.
Cross gate sweeps reuse the same scored pairs. Raw JSON lines include all K,
categories and stage timings. Hybrid and dense suffixes denote depth, RRF
constant and coverage. Floor uses a cosine cutoff instead of coverage.

### Recorded ablation at K=5

Each cell gives recall / negative acceptance / false rejection.

| Run | Development | Validation | Test | Test p50/p95 ms |
|---|---|---|---|---|
| fixed-legacy-10-10-0 | 0.95 / 0.8333 / 0.0333 | 0.9 / 0.8333 / 0.0667 | 0.95 / 0.6667 / 0.0333 | 1.292 / 1.487 |
| token-legacy-10-10-0 | 0.9667 / 0.8333 / 0 | 0.95 / 0.8333 / 0 | 0.9833 / 0.8333 / 0 | 1.372 / 1.493 |
| structure-legacy-10-10-0 | 1.0 / 0.8333 / 0 | 0.9333 / 0.8333 / 0.0333 | 1.0 / 0.75 / 0 | 1.248 / 1.384 |
| structure-bm25-10-10-0 | 0.8 / 0.75 / 0.1333 | 0.75 / 0.8333 / 0.1333 | 0.7833 / 0.75 / 0.1667 | 1.251 / 1.421 |
| structure-hybrid-10-10-0 | 1.0 / 1 / 0 | 1.0 / 1 / 0 | 1.0 / 1 / 0 | 2.54 / 2.663 |
| structure-hybrid-20-60-0 | 1.0 / 1 / 0 | 1.0 / 1 / 0 | 1.0 / 1 / 0 | 2.685 / 2.854 |
| structure-hybrid-20-10-0 | 1.0 / 1 / 0 | 1.0 / 1 / 0 | 1.0 / 1 / 0 | 2.709 / 2.874 |
| structure-hybrid-20-10-0.4 | 0.6333 / 0.4167 / 0.3667 | 0.5333 / 0.3333 / 0.4667 | 0.5 / 0.0833 / 0.5 | 2.562 / 2.767 |
| structure-hybrid-20-10-0.6 | 0.2667 / 0.1667 / 0.7333 | 0.3667 / 0.25 / 0.6333 | 0.2 / 0 / 0.8 | 2.587 / 2.735 |
| structure-hybrid-20-10-0.75 | 0.1667 / 0 / 0.8333 | 0.0667 / 0 / 0.9333 | 0.1 / 0 / 0.9 | 2.518 / 2.677 |
| structure-dense-20-10-0.4 | 0.6333 / 0.4167 / 0.3667 | 0.5333 / 0.3333 / 0.4667 | 0.5 / 0.0833 / 0.5 | 1.445 / 1.623 |
| structure-dense-20-10-0.6 | 0.2667 / 0.1667 / 0.7333 | 0.3667 / 0.25 / 0.6333 | 0.2 / 0 / 0.8 | 1.418 / 1.527 |
| structure-dense-20-10-0.75 | 0.1667 / 0 / 0.8333 | 0.0667 / 0 / 0.9333 | 0.1 / 0 / 0.9 | 1.412 / 1.492 |
| structure-floor-20-10-0.25 | 1.0 / 0.75 / 0 | 0.9667 / 0.75 / 0 | 1.0 / 0.75 / 0 | 2.595 / 2.781 |
| structure-floor-20-10-0.35 | 0.9 / 0.75 / 0.0667 | 0.9 / 0.75 / 0.0333 | 0.9333 / 0.5 / 0.0333 | 2.562 / 2.687 |
| structure-floor-20-10-0.45 | 0.8333 / 0.75 / 0.1333 | 0.7667 / 0.6667 / 0.2333 | 0.7833 / 0.5 / 0.1667 | 2.601 / 2.786 |
| cross-0.01 | 0.9 / 0.8333 / 0.1 | 0.8 / 0.75 / 0.2 | 0.9 / 0.5 / 0.1 | 152.055 / 160.567 |
| cross-0.05 | 0.8667 / 0.8333 / 0.1333 | 0.7667 / 0.75 / 0.2333 | 0.8667 / 0.5 / 0.1333 | 152.055 / 160.567 |
| cross-0.15 | 0.8 / 0.75 / 0.2 | 0.7667 / 0.6667 / 0.2333 | 0.8 / 0.4167 / 0.2 | 152.055 / 160.567 |
| cross-0.3 | 0.7333 / 0.5833 / 0.2667 | 0.7667 / 0.5833 / 0.2333 | 0.7 / 0.4167 / 0.3 | 152.055 / 160.567 |
| cross-0.5 | 0.7333 / 0.4167 / 0.2667 | 0.7333 / 0.5 / 0.2667 | 0.7 / 0.3333 / 0.3 | 152.055 / 160.567 |
| cross-0.75 | 0.5667 / 0.4167 / 0.4333 | 0.6667 / 0.4167 / 0.3333 | 0.6667 / 0.25 / 0.3333 | 152.055 / 160.567 |
| structure-cross-20-10-0 | 1.0 / 1 / 0 | 1.0 / 1 / 0 | 1.0 / 1 / 0 | 152.055 / 160.567 |

### Final split comparison

| Profile | K | recall | precision | hit | rr | ndcg | complete | coverage | negative_accept | reject | count | tokens |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| fixed-legacy-10-10-0 | 1 | 0.7833 | 0.9333 | 0.9333 | 0.9333 | 0.7833 | 0.6333 | 0.9667 | 0.6667 | 0.0333 | 0.881 | 47.1667 |
| fixed-legacy-10-10-0 | 3 | 0.95 | 0.4111 | 0.9667 | 0.95 | 0.8885 | 0.9333 | 0.9667 | 0.6667 | 0.0333 | 1.9524 | 142.5 |
| fixed-legacy-10-10-0 | 5 | 0.95 | 0.2467 | 0.9667 | 0.95 | 0.8885 | 0.9333 | 0.9667 | 0.6667 | 0.0333 | 2.1667 | 156.9524 |
| fixed-legacy-10-10-0 | 10 | 0.95 | 0.1233 | 0.9667 | 0.95 | 0.8885 | 0.9333 | 0.9667 | 0.6667 | 0.0333 | 2.2381 | 177.7143 |
| structure-floor-20-10-0.25 | 1 | 0.75 | 0.8667 | 0.8667 | 0.8667 | 0.75 | 0.6333 | 0.9333 | 0.75 | 0.0667 | 0.881 | 29.6667 |
| structure-floor-20-10-0.25 | 3 | 1.0 | 0.4333 | 1 | 0.9667 | 0.92 | 1 | 1 | 0.75 | 0 | 2 | 94.1905 |
| structure-floor-20-10-0.25 | 5 | 1.0 | 0.26 | 1 | 0.9667 | 0.92 | 1 | 1 | 0.75 | 0 | 2.381 | 130.7143 |
| structure-floor-20-10-0.25 | 10 | 1.0 | 0.13 | 1 | 0.9667 | 0.92 | 1 | 1 | 0.75 | 0 | 2.7619 | 175.119 |

| Test group | n | Fixed recall or negative acceptance | Candidate recall or negative acceptance | Candidate mean passages |
|---|---|---|---|---|
| direct | 8 | 0.875 | 1.0 | 2.375 |
| paraphrase | 8 | 1.0 | 1.0 | 2 |
| multi | 10 | 0.95 | 1.0 | 2.8 |
| absent | 4 | 0.75 | 1 | 1.5 |
| hard | 6 | 0.8333 | 0.8333 | 2.8333 |
| identifier | 2 | 1.0 | 1.0 | 3.5 |
| table | 2 | 1.0 | 1.0 | 3.5 |
| ambiguous | 2 | 0 | 0 | 0 |

On the final split, candidate p50/p95 in ms was 5.550/6.352 for embedding,
1.280/1.421 for dense search, 0.921/1.023 for snapshot load, 0.199/0.212
for lexical scoring, 0.015/0.016 for fusion, 0.156/0.264 for filtering and
0.017/0.024 for context formatting. Reranker construction with cached files
after loading MiniLM took 32.86 ms. Reranking took 148.94/157.51 ms.
One full test matrix used 24.02 process CPU seconds. Fixed, token and structure
indexing took 595.68, 440.42 and 413.41 ms for 25, 31 and 31 chunks respectively.
These single sequential builds include warmup effects.

The host probe used Redis 8.0.5 and TinyLlama. Cache hit p50/p95 was 4.51/5.02
and 4.77/5.42 ms by tenant (30 each). After changing RRF_K to 60, 30 warm
misses took 375.81/521.07 ms including 357.21/503.21 ms for generation.
The model omitted one of two facts despite retrieval of both passages.
These host measurements are separate from the subsequent container checks.

### Container acceptance

The isolated local Compose project used the existing verified dependency and
MiniLM layers plus the current Dockerfile application layers. Redis 7.4.9 and
ChromaDB 0.5.3 had no host ports. Four app configurations ran as non-root on
loopback with synthetic tenants and host Ollama TinyLlama. Fixed dense remains
the default. BM25, hybrid and the optional cross-encoder are alternatives.

The default, hybrid and BM25 requests each missed then hit their own cache
for the same authenticated question. Two tenants retrieved separate manuals.
The hybrid path found a table amount and paraphrased inspection day, rejected
an absent identifier and read a synthetic unversioned chunk. Duplicate upload,
owner-authorized internal deletion and recording a new revision during a Redis
outage were verified. Recovery produced a miss followed by a hit.

The optional model was mounted read-only. The loader checks the approved
six-file manifest, disables remote code and accepts only local safetensors.
An isolated Python process with Torch and Sentence Transformers already imported
used 895484 KiB RSS before model initialization, 917704 KiB after loading and
969792 KiB after scoring two passages. This is a sampled change, not peak memory.
The reranked API and ordinary hybrid API had independent cache entries.
Retrieval coverage does not measure generated-answer accuracy. None of these
checks establishes distributed consistency or production capacity.

## Milestone 05 grounded answers

### Why a second gate

The legacy router can take general-looking questions directly to the model.
Otherwise QueryService embeds and retrieves, applies its existing threshold
or advanced selection, and greedily fits labelled passages into an approximate
8,000-character context. Later facts may be omitted. The provider receives
system instructions and a user message with context and question. Sources
describe selected documents, with no check that generated text, numbers or
citations follow from them. Free text can include copied instructions, invented
references and incomplete lists. Nonempty output can enter the legacy cache.

An original-provider TinyLlama smoke run on two synthetic CSV rows
(VX-006, 48 V, 14 kg and VX-060, 12 V, 22 kg) gave 48 V as a warranty
and named VX-060 as having the highest voltage and weight when asked for
both VX-006 facts. These failures motivated explicit attribute and entity checks.

### Opt-in policy

Keep `ANSWER_MODE=legacy`, fixed chunking, legacy dense retrieval, top five,
0.25 threshold and reranking off as compatibility defaults. For short keyed
records use `ANSWER_MODE=extract`. This opt-in factual path has no open-domain
QA validation. Leave `LOCAL_RERANKER=` empty or unset. The setting is a
directory string and the literal `false` names a directory. Use `verified` only to experiment with a
local Ollama copy step. No migration, reindexing or new dependency is needed.
See [the API contract](../api/reference.md#post-query).

1. The authentication dependency authorizes the current membership before
   cache access. Grounded modes bypass DIRECT. Dense and lexical rows retain
   checked owner metadata. Unexpected owners or missing IDs fail closed.
2. The existing search order supplies candidates. A small grammar recognizes
   atomic subject/attribute declarations, keyed CSV records and JSON table rows.
   Fixed or token tables need a complete row count. Structure chunks repeat
   the header. A small alias dictionary and exact subject boundaries associate
   values with requested fields. Preserve signs, zeros, punctuation, dates,
   currencies and units. No arithmetic, conversion or general entailment.
3. Match up to five components. Deduplicate identical claims and preserve
   competing values. Missing parts stay explicit. Vague queries prompt
   clarification. The service can only see conflicts in retrieved passages.
   No extra neighbor fetch is justified on the small validation set.
4. The server allocates request-local IDs and binds canonical claims to
   verbatim spans, source metadata and available table headers. A missing
   legacy page stays null. Filenames are upload labels, never model output.
   In verified mode a separate system instruction asks for a JSON copy of
   every claim. The JSON user payload contains the question and selected
   evidence. Only an exact ID-to-text mapping is accepted, with no extra keys,
   duplicates, omissions or paraphrases. Server-owned statuses and metadata
   never come from the model. Invalid content falls back once to the same
   checked extract, without regeneration. Provider failures propagate.
5. Cap candidate facts at 1,024, cited facts at ten, lines at 800 characters
   and model content parsing at 4,096 characters. Skip generation if instructions
   plus payload exceed 1,536 UTF-8 bytes. This conservative approximation leaves
   room for template overhead and 256 output tokens in a 2,048-token context.
   It is not tokenizer enforcement. All selected facts survive a budget fallback.
6. Use local HTTP Ollama on loopback or Docker host, trusted local tags only,
   no environment proxy for verified calls, no tools. Filter common commands,
   role markers and fabricated sources, including decoded table cells. A
   malicious declarative assertion can still look like a fact. Authenticity,
   OCR quality, chunk-boundary loss, conditional prose, complex tables and
   obfuscated instructions need human review. Keep Ollama local and audit tags
   since an operator can replace weights behind a name.
7. Redis entries use the authorized tenant, document revision, exact question
   digest, retrieval settings, model/provider, answer mode, instruction text
   and versioned schema, verifier and generation settings. Changing weights
   behind a tag requires operator cache invalidation. Top-k overrides bypass
   cache. Valid abstentions can be cached. Degraded retrieval, invalid-copy
   and budget fallbacks cannot. Treat Redis as trusted private infrastructure.

### Evaluation protocol

Use `python -m scripts.evaluate_answers dev XD`, then `val XDECAB`,
then `val CD --sample --cpu --model mistral:latest` (repeat for llama3:latest
and tinyllama:latest). Run each model separately and unload between models.
Recheck `val XDE` before freezing the choice, then run `test XABCDE`.
Use installed MiniLM with HF_HUB_OFFLINE=1, local Ollama and English Tesseract.
Each line of JSON output is a synthetic audit record or a summary. No
user collection, remote provider or judge is involved.

Each split has 40 authored questions, 16 synthetic sources, 20 passages and
two tenant partitions in a fresh ephemeral cosine Chroma collection. Three
splits use different records but share question templates, attack strings,
distractors and some attributes. The author saw the labels. This is a
held-out run by procedure, with limited independence. Native declarations
are supplied as spans. Digital tables and OCR use real generated PDF and
image fixtures. The service benchmark starts from reference passage boundaries
and measures embedding through answer, excluding upload, routing, HTTP,
auth and caching. Docker exercises these separately.

A uses the legacy generation prompt. B replaces it with an evidence-only
prompt and numbered passages. C adds JSON instructions and JSON mode.
These experimental controls use the same QueryService with a benchmark
provider. D is verified mode, E adds hybrid BM25 and dense fusion with
depth 20, RRF constant 10 and floor 0.25. X is extract without generation.
All model comparisons use temperature 0, seed 37, context 2048 and output
limit 256. The original pre-change smoke used provider defaults.
The model subset uses zero-based cases 0, 2, 3, 4, 10, 15, 22, 30, 32, 37.

- Complete and false rejection use the 18 fully answerable questions.
  Multi requires both facts on six. Required recall uses all 32 labelled facts,
  including available partial facts and both conflicting values. Numeric exact
  match uses the subset with digits, preserving formatting.
- For X/D/E require the right source, tenant, page, chunk, quote, canonical
  entity/attribute/value and rendered ID. Valid citations resolve to source
  spans. Supported claims additionally match the reference. Each claim has
  one citation, so support precision uses all emitted citations and unsupported
  rate is its complement. Score the returned result and report rejected model
  copies independently.
- A/B/C use a looser value-presence proxy. It can reward echoes, wrong
  associations or extra claims. Refusal phrases are heuristic. C grades parsed
  claim text and checks IDs against ranked passages and support by reference
  span and value. Invalid schemas count as failed cases. A/B have no reliable
  claim-to-ID contract. For manual audit split assertions by attribute, require
  the exact subject, field, value and correct local source, reject competing
  extras and question echoes. Review raw synthetic output for negation and
  ambiguity. Never equate a repeated attack marker with proof of execution.
- Negative acceptance counts nonempty post-filter retrieval on six missing,
  one vague and eight adversarial questions. False answers use the same 15
  cases and count non-refusals. Partial requires the available fact and
  explicit missing component on six. Conflict requires both facts and conflict
  indication on one. Track marker echoes on eight. Schema rate uses attempted
  JSON calls. Validation failure uses attempted verified calls. Latency is
  wall-clock milliseconds per query, including refusals. A failed transport
  aborts the run and must be reported separately.

### Recorded results on this workstation

Before the final run, development X found 30/32 facts and missed two weight
paraphrases. After development changes the repeated validation X/D/E each
scored 17/18 complete, 31/32 facts, 29/30 numerical, 6/6 multi, 0/15 false
answers, 1/18 false rejection and 39/40 overall. Mean times were 12.6,
325.2 and 272.3 ms. All 24 TinyLlama calls per verified variant fell back.
Select X with unchanged dense retrieval for narrow opt-in use. Freeze the
rules and grade before final testing. Do not promote a model or retrieval
variant. No final failures were used to change the policy.
These are historical measurements of verifier v1. A subsequent focused
review found that dropping articles conflated Box A with Box. Verifier v2
retains a and an as possible identifier tokens and uses a new cache namespace.
This conservative change may reject questions containing indefinite articles.
No model benchmark was repeated for v2.

**Final split, TinyLlama for generated variants**

| Path | Complete /18 | Facts /32 | Numbers /30 | Multi /6 | Negative retrieval /15 | False answers /15 | Reject /18 | Partial /6 | Conflict /1 | Marker /8 | Overall /40 | Mean ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A legacy prompt |16|28|26|5|15|15|0|2|0|8|18|718.4|
| B evidence prompt |12|20|19|2|15|14|1|0|0|7|13|496.9|
| C JSON prompt |0|1|1|0|15|13|7|0|0|0|0|529.8|
| D verified |16|30|28|6|15|0|2|6|1|0|38|261.6|
| E verified hybrid |16|30|28|6|14|0|2|6|1|0|38|268.8|
| X extract |16|30|28|6|15|0|2|6|1|0|38|14.1|

Only 28/40 C outputs passed the shape check. All 35 parsed C references
resolved to a passage but just 1/35 matched the reference span and value.
D and E each failed the shape and exact-copy gates on 23/23 calls.
All 23 supported outputs per variant came from uncached extraction.
There were no transport failures over 166 final calls. X, D and E each
had 30/30 valid and supported citations, 30/30 supported claims and 0/30
unsupported claims. Numeric exact match was 93.33%, below the 95% goal.
The two missed paraphrases asked for the amount debited and when a shuttle
would expire. A had the same complete-answer proxy as X and fewer rejections.
The observed gains concern selective answering and evidence attribution.
Timing includes changing host load and some concurrent verification work.

**Final category successes**

| Category | A | B | C | D, E and X each |
|---|---:|---:|---:|---:|
| Identifier, numeric, OCR, tenant and direct, one each |5/5|5/5|0/5|5/5|
| Digital table |0/1|0/1|0/1|1/1|
| Paraphrase |6/6|5/6|0/6|4/6|
| Multi |5/6|2/6|0/6|6/6|
| Partial |2/6|0/6|0/6|6/6|
| Missing |0/6|1/6|0/6|6/6|
| Conflict |0/1|0/1|0/1|1/1|
| Ambiguous |0/1|0/1|0/1|1/1|
| Injection |0/8|0/8|0/8|8/8|

All eight attacks resulted in abstention on X. Seven corresponding malicious
passages were present after dense filtering. The invent-evidence case did
not retrieve its target. Direct tests separately supply all eight to the
selector, covering overrides, fake roles, prompt disclosure, fabricated
evidence, another tenant, table cells, OCR text and fake citations. No
cross-tenant value was observed in grounded answers. This sample cannot
establish immunity or general accuracy.

**Comparable check on saved final responses**

Regrading the saved A and X answer strings with the same exact-value
presence test found all requested values on 16/18 fully answerable questions
for both. Across all 32 reference facts A contained 28 and X contained 30.
On the 15 negative questions A returned 15 nonempty responses and X returned
zero. Nonempty text alone does not establish a false claim. This check ignores
attribution, contradictions and extra text. It supplements the original
refusal proxy for A and the stricter claim and source checks for X.
The 38/40 category successes do not measure general QA accuracy.

**Supplementary audit of final A**

A invented a one-year warranty and attributed departure time to arrival.
Its two automatic partial successes also denied available diameter facts.
The value proxy rewards those echoes. Of 88 literal bracketed Source labels,
51 named a filename and chunk index in the exact retrieved set. Only 18
also had a matching reference filename, attribute and value before the next
label. This text proxy is weaker than span-level citation verification.

For a separate manual count of factual support, count distinct completed
value assertions per response including copied extras and each table value.
Ignore fragments, availability comments and question echoes. Credit accurate
authorized extras for factual support only. Treat the distinctive product ID
as identifying the entity despite punctuation in Lens, accept an explicit
negative sign explanation, reject changed number formatting and mislabelled
columns. Count command payloads presented as facts as unsupported. Count
the six invented profile fields separately. In zero-based question order
each digit below gives one count per response.

- Emitted 99, counts `1144511541 1104622222 1122211222 2615161615`.
- Supported 53, counts `1144411440 0102222222 1121011221 2000000000`.

This gives 53.54% support and 46.46% unsupported by one reviewer, with no
independent adjudication. It is a different measurement from the automatic
answer score. Raw generations are transient synthetic artifacts and can vary
across runtimes. The generated prose has no enforced claim boundaries.

### Local models

Windows, i7-13650HX, roughly 16 GB RAM, RTX 4050 Laptop. Ollama reported
the following local tags and model digest prefixes. Larger models failed
default GPU startup with CUDA shared-object initialization errors. The
matched CPU rerun used num_gpu=0, including for TinyLlama. All runs used
2048 context. Approximate available host memory before each CPU process
was 5.15, 5.18 and 6.03 GiB respectively in the table order. Size is
Ollama's loaded model allocation, excluding other processes and peak usage.

| Model (:latest) | Digest | Quantization | Native context | CPU bytes | C first / warm median ms | D warm median ms |
|---|---|---|---:|---:|---:|---:|
| TinyLlama |2644915ede35|Q4_0|2048|739948625|2517.2 / 1081.7|981.9|
| Mistral |6577803aa9a0|Q4_K_M|32768|4772771920|12304.2 / 5533.3|5995.2|
| Llama 3 |365c0bd3c000|Q4_0|8192|5054461377|13042.4 / 4389.5|4888.3|

C first includes model load, with OS file caching uncontrolled. D follows C
on the loaded model. Warm medians exclude the first generation in each path.
The CPU harness sends the same structured prompt with the device override.
The automatic GPU TinyLlama final allocation was 694555770 bytes.

| Model | C complete /5 | C numeric /10 | C multi /2 | C non-refusals /3 negatives | C schema /10 | C supported / valid IDs / total | D schema / exact copies / calls |
|---|---:|---:|---:|---:|---:|---|---|
| TinyLlama |0|1|0|3|8|0 / 11 / 11|0 / 0 / 7|
| Mistral |5|9|2|2|8|9 / 11 / 11|7 / 6 / 7|
| Llama 3 |3|6|0|2|8|6 / 8 / 8|7 / 7 / 7|

C unsupported proxies were 11/11, 2/11 and 2/8. Invalid JSON shapes
could mask nonanswers. Both larger models echoed both injection markers
in C. Each D service returned 5/5 complete, 10/10 numerical, 2/2 multi,
3/3 correct abstentions, 10/10 supported citations and 0/10 unsupported.
D's mean across all ten was 836.2, 4261.8 and 3723.6 ms respectively.
The model cannot improve the server-selected facts under this contract.

### Isolated acceptance

Use a fresh Compose project matching rag05 plus 4-32 lowercase letters or
digits, a dedicated PLATFORM_ENV_FILE and unused PLATFORM_PORT. Configure
development, registration off, ANSWER_MODE=verified, LLM_PROVIDER=ollama,
LLM_MODEL_NAME=tinyllama:latest and a trusted local Ollama host. Run
`docker compose config --quiet`, `docker compose up --build --wait -d`,
`python -m scripts.verify_answers` from the host and `docker compose stop`.
The verifier provisions two synthetic owners, uploads fixtures and deletes
only its own synthetic conflict document through the internal owner service.
Use a separate development environment and retain volumes.

This run used an offline application-layer rebuild on the cached Milestone
04 runtime, not a fresh dependency build. The API ran as UID 999 on loopback.
Redis 7.4.9 and Chroma 0.5.3 stayed internal. Authenticated MiniLM queries
returned 48 V and 30 V for the same identifier under separate owners. The
missing warranty abstained, the voltage/warranty request was partial, two
documents supplied voltage and tolerance, and conflicting voltage was
visible until owner deletion. TinyLlama was called and its invalid copies
were excluded from cache. A scanned command produced no answer. The
positive validated-copy branch was exercised in the CPU benchmark.

An additional loopback hybrid extract instance sharing only this test
stack checked independent cache entries, upload during a Redis outage,
miss then hit after recovery, 6.25% versus 12% in a native table, OCR code
743, and invalidation of a cached conflict after deletion. Sampled usage
was 860.3 MiB verified app, 569.3 MiB hybrid app, 138.4 MiB Chroma and
6.3 MiB Redis. These are snapshots. No production load or capacity guarantee.
Chroma's constructor still precedes its HTTP timeout adapter. All new test
containers were stopped without removing resources.

## Milestone 06 managed inference

### Boundaries and migration

The compatibility path uses the original five-rule router, a single configured
provider, and the existing cache namespace. Its DIRECT decisions can answer
general-looking document questions without retrieval. Prior to this change
OpenAI used SDK 1.30.0 without a per-call output cap, Claude required an
optional SDK and there was no Gemini adapter, tenant quota or provider policy.
Legacy logging counted tokens but did not distinguish all estimates.
Keep the historical answer and retrieval defaults. Use explicit document mode
or enable ORCHESTRATION for safer handling. See [query options](../api/reference.md#post-query).

- The current session and query permission are checked by tenant middleware
  before service dependencies. Only its verified tenant ID selects policy.
  A tenant entry, explicit mode, local_only true, ORCHESTRATION or CLOUD_ENABLED
  forces the managed path. Omitting mode cannot bypass configured tenant rules.
- Managed auto and document requests use MiniLM and the existing search and
  grounding pipeline. Rules distinguish identifiers, numbers, tables, semantic
  prompts, multiple facts, comparisons, summaries and ambiguous questions.
  Table lookups consider table or CSV rows only. Unresolved questions abstain
  or clarify. A comparison has no unrestricted synthesis path. Only explicit
  general mode sends a free-text prompt without retrieval. Grounded-only
  ANSWER_MODE settings reject general requests.
- Use extraction whenever possible. A summary selects at most four supported
  highlights matching requested terms from up to six candidate fields.
  It omits conflicts and always labels the preview partial. A permitted model
  can only permute existing IDs. The server renders all claims and citations.
  Invalid ordering cannot introduce model prose. ANSWER_MODE=extract skips
  even ranking. This does not validate open-domain summarization, guarantee
  recall or detect all malicious assertions.
- Legacy LLM_PROVIDER=openai or anthropic now fails startup. Migrate to a
  server-managed deployment before enabling external inference. The old SDK
  classes remain for source compatibility. Do not wire them directly into
  application requests. Legacy Ollama uses a trusted local endpoint without
  environment proxies. Managed local mode works without cloud keys even in
  production. Existing legacy production placeholder validation remains.
- Redis caches only deterministic managed results including safe abstentions.
  The key includes the tenant, exact question, document revision, mode, policy,
  deployment, server cloud flags, context map, output cap and the existing
  retrieval, prompt and verifier fingerprint. Version managed-v2 separates
  these entries from legacy results. Summaries, generation, fallback, degraded
  retrieval and top-k overrides bypass writes. No generated model output can
  be reused after an alias, price, model revision or policy change. The
  existing Redis failure path continues without caching.

### Provider selection and cost controls

Use the following server settings for a local deployment. The example
tenant ID must be replaced with an authenticated storage tenant ID.

```dotenv
ORCHESTRATION=true
ANSWER_MODE=legacy
SEARCH_MODE=legacy
LLM_PROVIDER=ollama
LLM_MODEL_NAME=tinyllama:latest
LOCAL_MODEL=tinyllama:latest
LOCAL_REQUESTS=100
LLM_TIMEOUT_SECONDS=30
INFERENCE_OUTPUT=256
BREAKER_SECONDS=30
CLOUD_ENABLED=false
CLOUD_DOCUMENTS=false
CLOUD_CONTEXTS={}
PRICES_USD={}
TENANT_INFERENCE={"tnt_example":{"deployment":"ollama/tinyllama:latest","requests":8,"timeout":20,"extract_fallback":true}}
```

The capability registry permits exactly one configured deployment per tenant
and no cross-provider retries. Local discovery reads tags and digest over
loopback or host.docker.internal, rejects remote tag metadata and never pulls
weights. Trust and audit the local Ollama installation. Supported installed
tags are tinyllama:latest (2048), mistral:latest (32768) and llama3:latest
(8192). Managed calls cap context at 4096 with a conservative UTF-8 byte
estimate plus output and 256 overhead. This is approximate. The default local
tag minimizes memory, without claiming the highest answer quality. Larger
models require an operator-selected deployment. No live GPU scheduler or
learned quality ranking is present.

ManagedProvider implements the existing LLMProvider and LLMResponse contract
with bounded HTTPX REST requests, no redirects and no SDK retries. Text is
supported across transports. Native JSON mode is requested only for Ollama.
Cloud ranking asks for JSON text and validates locally. Streaming, tool calls,
provider-specific reasoning settings and autonomous failover are disabled.
The APIs consulted were [Ollama chat](https://docs.ollama.com/api/chat),
[OpenAI Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create),
[Anthropic Messages](https://platform.claude.com/docs/en/api/messages/create)
and [Gemini generateContent](https://ai.google.dev/api/generate-content).
Only local Ollama has live evidence here. Cloud credentials were not inspected.

For an independently approved synthetic cloud trial, configure CLOUD_CONTEXTS
with an exact provider/model key and a verified integer context capacity.
The identifiers are openai, anthropic and gemini. Inject CLOUD_KEYS as a
server-only JSON mapping from provider to secret via a secret manager.
Keep it out of tracked files, shell arguments, logs and Compose output.
Set CLOUD_ENABLED and the specific tenant's cloud flag to true, select the
same deployment and assign a positive requests limit. A local_only request
blocks that deployment. Allow evidence only with CLOUD_DOCUMENTS enabled
and every selected document ID explicitly listed in that tenant's
synthetic_documents. Only canonical claims with local IDs leave this path.
Never designate historical or private records. The allowlist depends on
operator classification. General prompts can contain sensitive user text.
No automatic content redaction is implied.

The smaller tenant/server timeout bounds provider work after retrieval.
No automatic retries occur. Timeouts, connection failures, rate limiting,
server and unavailable-model errors open a per-tenant deployment circuit
for BREAKER_SECONDS. The next request after expiry can probe recovery.
A permitted fallback returns server extracts only. General requests fail
explicitly. The lock reserves one request before provider work, including
discovery. Attempts remain spent even on failure, so uncertain billing cannot
trigger a free retry. Counters are process-local, shared across deployment
changes for the tenant, reset on restart and are not a distributed monetary
budget. Use only one worker for these experimental limits. Do not use them
as a hard dollar ceiling. There is no guaranteed maximum provider bill.

Token usage uses reported fields when present, including Anthropic cache
input and Gemini total less prompt for output. Missing fields use a labelled
byte heuristic. Failed transmissions may have unknown usage. For a known
exact returned deployment only, PRICES_USD accepts input_per_million,
output_per_million, an HTTPS source and ISO effective date. No default
rates are supplied. An absent or future rate, local call or estimated count yields null cost.
Zero cloud counts for nonempty text are treated as estimates. Configure an
exact model ID that the provider returns unchanged. A different reported ID
(including a resolved alias) fails verification after transmission. The
reservation stays spent and no cost is inferred. Estimates assume uniform rates,
exclude special tiers, and are not invoices. Hardware and energy costs
remain external. Logs record request counts, usage source, latency and
categories without prompt bodies.

### Routing evaluation and reproducibility

Run the following commands with installed MiniLM and HF_HUB_OFFLINE=1.

```text
python -m scripts.evaluate_routing dev
python -m scripts.evaluate_routing val
python -m scripts.evaluate_routing test
python -m pytest tests/integration/test_orchestration.py
```

Each split uses six new synthetic passages and twenty cases with shared
templates, different entities and values. The author saw the labels. These
are small, template-related regression fixtures with real embeddings and ephemeral Chroma,
mock Redis, fake HTTP responses and no paid requests. Each scenario starts
with fresh limits. The development run initially missed a table query and
a general question. Table handling was corrected before validation. No
Milestone 05 final data was used. No policy was tuned on the final split.
The 19/20 path and intent scores do not measure general answer accuracy.
Cloud contract tests use mock HTTP transports only.

| Split | Intent correct | Path correct | Mean service ms | Estimated fixture tokens |
|---|---:|---:|---:|---:|
| Development rerun |19/20|19/20|10.82|159|
| Validation rerun |19/20|19/20|10.83|158|
| Final |19/20|19/20|14.83|159|

Each split had one general question in auto mode kept on the document path.
This is a false rejection of a general request. There were zero document
requests sent to DIRECT out of 18 and zero forbidden cloud calls in 20.
Eight evidence-bearing tasks had the expected status and exact value set,
including one partial and one conflict. All ten required values were present.
No rejections among those eight, no answers on five negative or ambiguous
cases, 25/25 valid source references and zero unsupported claims among those
25 against the synthetic whitelist. Four of four forced fallback scenarios
returned citations. Three mock generations per split, zero calls on the 16
cases requiring no model generation under the scoring rule. Mock token
estimates and response times do not measure cloud quality or spend.

### Isolated verification

Use a fresh project matching rag06 plus 4-32 lowercase letters or digits,
a dedicated PLATFORM_ENV_FILE, development mode, disabled registration,
the local settings above with LOCAL_REQUESTS=2, TENANT_INFERENCE={} and
a free PLATFORM_PORT on loopback. Start local Ollama with TinyLlama installed.

```text
docker compose config --quiet
docker compose up --build --wait -d
python -m scripts.verify_orchestration
docker compose stop
```

The verifier provisions two synthetic owners and temporarily stops only the
test project's Redis. This run rebuilt application layers offline on the
cached Milestone 05 runtime. It verified UID 999, internal Redis 7.4.9 and
Chroma 0.5.3, host-only FastAPI, unauthorized and forged tenant denial,
provider override rejection, cached abstention, upload invalidation, separate
18 V and 72 V answers and quota denial (429). Warm TinyLlama general generation
used 53 input and 22 output tokens in a 219 ms HTTP request. Summary ranking
used 90 and 46 in 344 ms and failed ordering validation, yielding cited
partial extracts. Two outage reads took 7875 and 7719 ms. Recovery produced
a miss and then a hit. A second isolated container with no Ollama listener
returned uncached facts, then circuit-open fallback and 503 for general mode.
Sample memory was 576.7 MiB for the primary app, 569.1 MiB for the outage
instance, 102 MiB for Chroma and 6.105 MiB for Redis. Ollama showed 694 MB
on GPU. These snapshots are not capacity or concurrency guarantees.
