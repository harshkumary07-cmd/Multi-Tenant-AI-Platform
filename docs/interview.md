# Atlas interview practice

Use this as a study guide. Reproduce the behavior and defend the trade-offs in your own words before claiming proficiency. Start by implementing a small cosine ranker, a citation checker, a tenant-scoped repository test and a concurrent SQLite reservation test without copying the project. Then demonstrate a backup restore, explain a dropped event and calculate recall, MRR and a false-refusal rate by hand.

## 1. What problem does Atlas solve?

It lets authenticated teams search their own documents and inspect the evidence behind a factual answer. Conservative refusal costs coverage. [Implementation](../frontend/src/Chat.tsx)

**Follow-up** ? What should the UI say when only part of a request is supported?

## 2. Why RAG instead of fine-tuning?

Retrieval selects records at request time. Updating or deleting a document need not retrain a model. Search can still miss evidence. [Implementation](../app/services/query_service.py)

**Follow-up** ? How would you measure stale answers after deletion?

## 3. How do you preserve page context?

The parser emits elements grouped by page and attaches method, location and warnings where available. Separate page units can split a multi-page fact. [Implementation](../app/rag/parsers/pdf_parser.py)

**Follow-up** ? How do you handle a repeated table header?

## 4. How are chunks created?

The default uses recursive character splitting with overlap. Token and structure modes use tokenizer offsets. Extra overlap expands indexing and duplicate hits. [Implementation](../app/services/chunking_service.py)

**Follow-up** ? What experiment shows whether a larger chunk helps?

## 5. What is an embedding?

MiniLM maps text to 384 coordinates. Semantic neighbors can be close even when numbers, units or identifiers differ. [Implementation](../app/services/embedding_service.py)

**Follow-up** ? Why can a highly similar passage contain the wrong price?

## 6. Why use ChromaDB?

Persistent vectors and metadata filters simplify a local index. The shared collection requires every operation to enforce scope. [Implementation](../app/repositories/chroma_repository.py)

**Follow-up** ? How do you test missing metadata?

## 7. How is similarity computed?

Search uses cosine distance, with application scores based on one minus distance. A threshold is a retrieval heuristic and cannot certify factual support. [Implementation](../app/vectorstore/client.py)

**Follow-up** ? How would you select a threshold without inspecting final labels?

## 8. What is hybrid retrieval?

Dense search captures semantic similarity while BM25 favors exact terms. Reciprocal rank fusion combines positions but adds candidate processing. [Implementation](../app/services/retrieval.py)

**Follow-up** ? How does duplicate evidence affect ranking?

## 9. Why use a reranker?

A cross-encoder scores a question jointly with each passage. It can repair ordering at a CPU cost. The field suite showed no answer gain. [Implementation](../app/services/retrieval.py)

**Follow-up** ? What is the cost at candidate depth 20?

## 10. Why is recall different from answer accuracy?

A relevant document can be returned without the needed span or without a recognized fact. Field final had complete document retrieval but only 17 complete positive answers. [Implementation](../scripts/field_eval.py)

**Follow-up** ? How would you label page-level evidence instead?

## 11. How are unsupported claims reduced?

The extractor accepts restricted atomic declarations or records and checks source ownership. Unusual paraphrases can produce false refusals. [Implementation](../app/rag/grounding.py)

**Follow-up** ? What risks come from broadening the parser?

## 12. How are citations created?

The server assigns evidence IDs and retains source, document, chunk, quote and page metadata. A true quote can still be irrelevant. [Implementation](../app/models/query_result.py)

**Follow-up** ? How would you check quote support independently?

## 13. What happens on conflicting evidence?

Recognized distinct values are preserved with a conflict status. If retrieval or entity matching misses an alternative this may fail. [Implementation](../app/rag/grounding.py)

**Follow-up** ? Can a conflict span two documents?

## 14. How is document mode protected?

The managed path allows free generation only in explicit general mode. Unsupported document questions remain unsupported. Intent rules are brittle. [Implementation](../app/services/orchestration.py)

**Follow-up** ? How would you distinguish a clarification from a refusal?

## 15. What are the limits of prompt filtering?

Command-like spans are rejected and returned facts are constructed on the server. Regex filtering alone cannot establish safety. [Implementation](../app/rag/grounding.py)

**Follow-up** ? Why can valid JSON still be factually wrong?

## 16. How is tenant identity established?

A bearer session resolves to current membership before protected processing. Client-selected IDs cannot grant access. Membership reads add database work. [Implementation](../app/middleware/tenant_context.py)

**Follow-up** ? What should happen after role removal?

## 17. How are passwords protected?

Argon2id verification is deliberately expensive. A semaphore limits concurrent hashing and database throttling bounds attempts. [Implementation](../app/services/auth_service.py)

**Follow-up** ? How do shared proxy addresses affect rate limits?

## 18. How are sessions revoked?

Opaque bearer material is matched by digest. Authorization checks expiry, session state and membership. Durable sessions require revocation on recovery. [Implementation](../app/services/auth_service.py)

**Follow-up** ? Why invalidate sessions after restoring a snapshot?

## 19. What can an editor do?

Editors can upload and query. Owner-only operations include deletion and analytics. Client controls are convenience, never authority. [Implementation](../app/services/auth_service.py)

**Follow-up** ? Where would you test a viewer attempting upload?

## 20. Why use Redis?

It avoids recomputing eligible results. Key construction includes tenant scope and document revision. An outage increases work and latency. [Implementation](../app/cache/cache_service.py)

**Follow-up** ? How do you verify a cache hit after a role change?

## 21. What happens when Chroma fails?

The index is required for readiness and document retrieval. Redis alone cannot prove the revision is current. Fail closed and recover after service availability. [Implementation](../app/api/routes/health.py)

**Follow-up** ? Why is liveness a separate endpoint?

## 22. Why SQLite?

Local transactions and WAL avoid a separate database service. Writes still serialize and local storage limits coordination. [Implementation](../app/repositories/auth_repository.py)

**Follow-up** ? What changes with multiple hosts?

## 23. How does quota reservation work?

BEGIN IMMEDIATE checks daily count and reserved cost before inserting one reservation. Concurrent callers serialize and busy transactions fail closed. [Implementation](../app/services/ledger.py)

**Follow-up** ? How do you prevent duplicate refunds?

## 24. What happens on a provider timeout?

Unknown usage keeps its conservative reservation. A circuit can limit repeated failures. A permitted summary can fall back to extracted evidence. [Implementation](../app/services/orchestration.py)

**Follow-up** ? How does billing reconciliation differ from a quota?

## 25. How is OCR bounded?

Uploads have byte and page budgets, render limits and a subprocess timeout. Linux process-group cleanup is stronger than Windows direct-child termination. [Implementation](../app/rag/parsers/pdf_parser.py)

**Follow-up** ? What happens when native inference ignores cancellation?

## 26. How does admission preserve capacity?

Global and operation leases precede work. Tenant and mutation leases follow authorization. Bounded rejection protects throughput but can reduce availability. [Implementation](../app/runtime.py)

**Follow-up** ? What happens if the client disconnects?

## 27. How do you avoid sensitive analytics?

Use bounded labels and numeric measurements. Exclude raw content and credentials. A slow writer can still cause counted drops. [Implementation](../app/telemetry.py)

**Follow-up** ? How would you reconcile events after a crash?

## 28. How was the application tested?

Use isolated API tests, offline evaluation, live Compose, browser checks and synthetic failure injection. Mocked providers cannot validate actual invoices. [Implementation](../scripts/check_recovery.py)

**Follow-up** ? Which path needs a real model rather than a mock?

## 29. How does recovery work?

Stop writers, copy SQLite consistently, hash files and restore only to new volumes. Clear sessions. Checksums alone cannot authenticate malicious replacements. [Implementation](../scripts/snapshot.py)

**Follow-up** ? How do you recover changes after the snapshot?

## 30. Why was the Docker image large?

The historical runtime included unnecessary GPU libraries. CPU wheels and separate build stages reduced size. CPU inference limits acceleration. [Implementation](../Dockerfile)

**Follow-up** ? Which caches survive a no-cache build?

## 31. What blocks horizontal scaling?

Admission, mutation coordination and circuit state are process-local. More workers multiply models and invalidate those limits. [Implementation](../app/runtime.py)

**Follow-up** ? What must be shared or partitioned?

## 32. What would you improve first?

Collect independent questions and page-level labels. Measure false refusals, conflicts and unsupported claims separately before changing grounding. [Implementation](../docs/field-study.md)

**Follow-up** ? What constitutes an untouched holdout?
