# Atlas architecture and trust boundaries

This guide describes the managed single-worker profile. The original
[architecture notes](overview.md) and the decisions on [one collection](../adr/ADR-001-single-collection.md),
[synchronous ingestion](../adr/ADR-002-synchronous-upload.md) and
[rule-based routing](../adr/ADR-003-rule-based-router.md) document the
project's evolution. See [operations](../operations.md) for concrete limits.

## 1. System

```mermaid
flowchart LR
  Browser[React and TypeScript] -->|same origin| API[FastAPI]
  API --> Identity[(SQLite identity and reservations)]
  API --> Telemetry[(SQLite events)]
  API --> Redis[(Redis)]
  API --> Encoder[Local MiniLM]
  API --> Chroma[(Shared Chroma collection)]
  API -->|permitted generation| Local[Host Ollama]
  API -.->|disabled by default| Remote[Managed adapters / contract tested]
```

FastAPI exposes typed requests, dependencies and explicit exception handling.
The React client represents chat, evidence, library and analytics states.
TypeScript helps catch response-shape drift during development. Server
authorization remains authoritative. One Python worker owns the loaded CPU
model and local admission pools. Multiple workers would multiply both.

## 2. Document ingestion

```mermaid
flowchart TD
  U[Authenticated editor or owner] --> B[Bound body and check file type]
  B --> D{Same tenant and fingerprint?}
  D -->|yes| E[Existing document record]
  D -->|no| F{Format}
  F -->|CSV| C[Bound cells and preserve strings]
  F -->|PDF or image| P[Isolated parser]
  P --> N[Native text and tables]
  P --> O[OCR where needed]
  N --> M[Page elements and provenance]
  O --> M
  C --> S[Chunk per unit]
  M --> S
  S --> V[Batch embeddings]
  V --> W[Write tenant chunks with batch zero last]
  W -->|failure| R[Attempt partial cleanup]
  W -->|success| A[Return document record]
```

Synchronous ingestion makes completion observable to the uploader and avoids
a queue. It ties up a request while parsing. Native PDFs preserve page and
element metadata. The fixed splitter counts characters despite historical
setting names. Token and structure profiles use tokenizer offsets. Structure
mode prefers line or sentence boundaries and repeats a table header when
splitting a recognized table. It does not infer an entire document hierarchy.
Change the chunk strategy only with a separate re-ingestion plan.
Chunk zero controls listing visibility. A hard crash can strand earlier
batches. No transaction spans Chroma, SQLite and Redis.

## 3. Document questions

```mermaid
flowchart LR
  Q[Authorized document query] --> I{Intent}
  I -->|ambiguous| C[Clarification]
  I -->|other| K[Scope cache by tenant, revision, question and policy]
  K -->|eligible hit| A[Return checked factual response]
  K -->|miss or bypass| B[Embed query]
  B --> D[Scoped search]
  D --> H[Optional lexical fusion and reranking]
  H --> G[Select exact spans]
  G -->|no support| Z[Abstain]
  G -->|support| S[Claims and source quotes]
  S --> A
  S -->|summary only| P[Optional ordering of evidence IDs]
```

Local MiniLM turns text into 384-dimensional vectors without sending
documents to an embedding API. Chroma persists chunks and cosine search.
Lexical BM25 helps exact identifiers. Hybrid uses reciprocal rank fusion.
The optional cross-encoder scores question and passage together, adding CPU
and memory cost. Redis reduces repeated work but a current document-revision
read still costs a database trip. A cache miss or outage must remain safe.

[Grounding](../../app/rag/grounding.py) checks ownership before extracting
simple declarations or keyed records. It preserves units and separates
conflicts or missing attributes when recognized. Unsupported arithmetic
is refused. The synthetic results show how strict matching can reject good
evidence. A citation establishes an inspectable source, not external truth.

## 4. Identity and permissions

```mermaid
sequenceDiagram
  participant B as Browser
  participant A as API
  participant S as SQLite
  participant V as Tenant services
  B->>A: Login credentials
  A->>S: Throttle and verify Argon2id
  A->>S: Persist digest and session state
  A-->>B: Opaque bearer
  B->>A: Protected request
  A->>S: Session, expiry, membership and role
  alt Missing or unauthorized
    A-->>B: Denial before protected processing
  else Authorized
    A->>V: Server tenant plus operation
    V-->>B: Scoped response via API
  end
```

Viewers can query and list. Editors can also upload. Owners additionally
delete and inspect analytics. Browser input never selects an authorized
tenant. SQLite gives durable transactional checks on a single local disk.
A host operator can access all tenants. Internal services cannot be shared
with untrusted workloads.

## 5. Provider decisions

```mermaid
flowchart TD
  M[Managed request] --> T{Explicit general?}
  T -->|no| F[Extract document evidence]
  F -->|ordinary factual task| X[Return facts or abstain]
  F -->|permitted summary with citations| G[Check policy and context]
  T -->|yes and allowed| G
  G --> L{Deployment allowed?}
  L -->|no| R[Reject or permitted extract fallback]
  L -->|yes| Q[Admission and atomic usage reservation]
  Q -->|granted| P{Provider}
  Q -->|denied| R
  P --> O[Allowlisted local Ollama]
  P -.-> C[Cloud contract only / additional permissions]
  O --> V[Validate usage and output]
  C --> V
  V --> A[General text or checked evidence ordering]
  V -->|invalid ordering| R
```

Only an explicit general request can use the unrestricted managed generation
branch. General output carries no document citations. Production summaries
may reorder known facts, never invent substitute claims. An opt-in legacy
verification path checks exact claim copies, separate from managed summary
ordering. Provider adapters normalize deadlines and token reporting. The
ledger reserves conservatively before sending. Timeouts can consume quota.
Unknown usage retains the reservation. No actual provider invoice was tested.

## 6. Telemetry and offline evaluation

```mermaid
flowchart LR
  API[Authenticated operation] --> E[Allowlisted labels and numbers]
  E --> W[Bounded synchronous write after response]
  W --> S[(Tenant and workload events)]
  W -->|contention| D[Drop counter and pending gap]
  S --> O[Owner analytics]
  F[Historical synthetic suite] --> H[Summary archive]
  H --> O
  B[Field suite] --> J[Private local result files]
  J --> R[Manual review worksheet]
```

Telemetry excludes prompts, answers, document text and bearer credentials
from event payloads. Completion is best effort. A client may see a response
before the write. Known gaps are flagged and some drop state is process-local.
The field benchmark stores raw synthetic examples outside the dashboard.
Synthetic tests cannot estimate real customer traffic or answer quality.

## 7. Deployment and recovery

```mermaid
flowchart TD
  HTTPS[Loopback TLS 18443] --> Proxy[Unprivileged nginx]
  Proxy --> App[Non-root API]
  App --> Auth[(Identity, ledger and analytics volume)]
  App --> Index[(Private Chroma volume)]
  App --> Cache[Private Redis]
  Auth -->|all writers stopped| Snap[Local manifest and checksums]
  Index -->|all writers stopped| Snap
  Snap --> Verify[Check integrity before copying]
  Verify --> New[Fresh volumes and cleared sessions]
  New --> Test[Reauthenticate, check roles, queries and quota]
```

Compose provides resource limits, service discovery and local reproducibility.
It does not provide failover. SQLite and the index require coordinated
quiescence. Restore omits reconstructible Redis state. A checksum detects
accidental corruption but cannot authenticate malicious replacement.
No encrypted off-site recovery or uptime objective has been verified.

## Code ownership and extensions

The application entry point is [main.py](../../main.py). It initializes
shared clients and models. [Dependencies](../../app/config/dependencies.py)
wire request services. Transport, domain and persistent storage are separate.
The largest maintenance risk is drift between compatibility paths and the
managed path. Keep compatibility tests until a versioned migration is agreed.
Do not delete legacy code solely because the current demo uses managed mode.
A credible scale-out design needs shared admission, transactional quotas,
coordinated mutation locks, persistent ingestion states, access-controlled
storage and cross-instance health tests before adding workers.
