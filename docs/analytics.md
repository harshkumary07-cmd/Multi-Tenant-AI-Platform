# Atlas analytics and evaluation

## Local data flow

~~~text
Atlas -> FastAPI -> authenticated membership -> documents / query / logout
             |                                  | stage timers and categories
             +-- server request ID <------------+
             +-- after response -> SQLite events (identity volume, separate file)
owner -> scoped read -> aggregate JSON / text gauges -> Atlas
offline synthetic evaluator -> validated shared archive -> owner evaluation view
~~~

The original logs endpoint had no reliable activity history. Existing query execution
metadata can describe managed calls, while other paths supply fewer fields.
No change to search defaults, model selection or authorization policy is needed.
No outbound collector, new dependency or browser tracking.

## Collection and access

Enable with TELEMETRY_ENABLED=true (default). TELEMETRY_WORKLOAD defaults to
application. Reserve synthetic for dedicated development projects. The server
chooses this partition and the authenticated tenant. Authentication traffic
has limited correlation logging only. No tenant is inferred from a rejected
credential. Only authenticated POST /query, POST /upload-doc, GET and DELETE
/documents and POST /auth/logout with established context contribute events.
Polling, static files and reports do not inflate counts.

Each event stores tenant scope, workload, UTC insertion time, schema v1, random
server correlation ID (X-Request-ID), operation, HTTP status, allowed categories
and finite numeric measurements. See app/telemetry.py LABELS and MEASURES.
Unknown categories become other. Never submit bodies, raw URLs, exceptions,
user IDs, document names, prompts, output text, credentials or token strings to
the collector. Protect the SQLite files, backups, logs and exports as sensitive
operational metadata. Correlation IDs can link records locally.

The database next to AUTH_DATABASE_PATH uses the .events.sqlite3 suffix.
WAL with NORMAL synchronization, a serialized worker-thread writer after response,
50 ms lock and SQLite busy waits and no separate unbounded event queue keep
writes best effort. Contention or I/O failures can lose events. Report reads
fail with 503 when unavailable. Drop counts and last write duration are per
process and tenant (up to 4096 entries each) and reset at restart.
TELEMETRY_DAYS defaults to 30 (1 to 90). Startup and inserts expire old rows.
Inserts keep a global 50000-ID window. Busy tenants can displace older activity.
Idle files may retain expired bytes. Reads enforce retention independently.
Logical deletion does not securely erase disk blocks or backups.

Owner bearer GET routes, scoped by current membership:

* /analytics and /analytics/export return aggregates, with definitions in the
  JSON attachment. /analytics/metrics exposes request and operation gauges
  plus incomplete and synthetic flags. Use authenticated private scraping, never public access.
* Select hours=1, 24 (default), 168 or 720. Extra query keys are rejected.
  The newest 5000 matching events are counted, with a truncation flag.
  The separate incomplete flag covers truncation, clipped retention,
  known evictions and process drop warnings. Retention_limited marks clipping
  or potential eviction loss. Reads include both boundary instants and
  exclude future events. Earlier bins in incomplete windows can be missing.
  Treat every rate in such a window as a retained-sample statistic.
  The API and JSON export share flags. Metrics and /logs signal incomplete
  results too. An eviction marker stores the last loss time per tenant and
  workload in the same transaction. Beyond 50000 markers a conservative
  warning covers uncertain scopes. Losses before tracking began, idle
  collection gaps and drops across restarts cannot be reconstructed.
  Milestone 09 production requirement: enforce tenant retention fairness
  under load and verify isolation of quotas before deployment.
* /logs retains the legacy shape with a 24-hour summary and no raw events.
* /analytics/evaluations serves only validated, common synthetic summaries
  from evaluations.json beside the database. No tenant uploads or job trigger.
  Analytics > Overview, Models, Documents and Health use the selected period.
  Refresh manually after writes. Use JSON to download the current report.
  Evaluations uses independent task, split and comparison controls and export.

## Reading the numbers

* Requests count retained events. Success is status below 400, rejection 4xx,
  failure 5xx. Per-hour is count divided by selected hours clipped to retention,
  including idle time. Twelve equal time bins run oldest to newest.
* Category counts include only events carrying that label. Operation outcomes
  use that operation's events. Query routes, answer decisions, validation and
  fallback reasons describe observed execution, never correctness. A cache
  hit reuses answer metadata without charging a new generation. Hits divided
  by hits plus misses excludes discarded entries, errors and bypasses.
  Admission and invalidation are separate outcomes.
* Latencies in ms use measured samples per named stage, operation, model or
  lookup group. Request time ends before storage. Stages can overlap and
  repeated timings accumulate within an event. OCR measures recognition.
  Mean, min, max, median and sorted rank ceil(p*n) for p95 and p99 use
  the reported n. Very small tails often equal the maximum.
* Pages, emitted chunks and warnings sum reported processing work. Duplicate
  uploads count as requests. Deletions do not subtract prior work. Retrieved
  and used chunks describe results, including reused responses.
* Usage sums known total tokens separately by reported and estimated source.
  USD sums only supplied estimates. Cost counts partition queries into
  estimated, no cloud and unknown. Missing figures are unavailable. Local
  computing still costs resources. No invoicing, full provider attempt
  tracing or live cloud validation.

## Windows CMD reproduction

Use a fresh development shell and reserved projects only. Requires the existing
Python environment, Tesseract, local MiniLM cache, Docker Desktop, Node 22,
Chromium for Playwright and local Ollama with TinyLlama for live verification.
The reranker requires the cached snapshot specified in scripts/evaluate_atlas.py.
Omit --rerank or --models when those optional assets are unavailable.

~~~bat
cd /d "C:\DEV\Projects\Internship Project\Multi-Tenant AI Platform"
call .venv\Scripts\activate.bat
set "APP_ENV=development"
set "LLM_PROVIDER=local"
set "LLM_API_KEY=changeme"
set "CLOUD_ENABLED=false"
set "HF_HUB_OFFLINE=1"
set "TRANSFORMERS_OFFLINE=1"
set "ANONYMIZED_TELEMETRY=False"
set "OMP_NUM_THREADS=2"
set "MKL_NUM_THREADS=2"
python -m scripts.evaluate_atlas --split dev --rerank
python -m scripts.evaluate_atlas --split final --rerank --models
cd frontend
call npm ci
call npm run build
cd ..
set "PLATFORM_ENV_FILE=%TEMP%\atlas08-%RANDOM%.env"
(echo APP_ENV=development&echo LLM_PROVIDER=local&echo LLM_API_KEY=changeme&echo ORCHESTRATION=true&echo CLOUD_ENABLED=false&echo AUTH_REGISTRATION_ENABLED=false&echo TELEMETRY_WORKLOAD=synthetic&echo OMP_NUM_THREADS=2&echo MKL_NUM_THREADS=2)>"%PLATFORM_ENV_FILE%"
set "PLATFORM_PORT=18473"
set "ATLAS_TEST_PROJECT=atlas08audit"
set "STACK=docker compose --env-file "%PLATFORM_ENV_FILE%" -p atlas08audit -f docker-compose.yml -f compose.workspace.yml"
%STACK% config -q
%STACK% up -d --build --wait
%STACK% exec app python -m scripts.manage_auth provision analyst
python -m scripts.verify_workspace
start "" http://127.0.0.1:18473/workspace/
start "" "%TEMP%\atlas08"
~~~

The placeholder is development only. Provision once at the hidden prompt.
The browser verifier needs the final split. Without model runs it checks the empty model view. It generates synthetic accounts, modifies only their test
memberships, replaces the dedicated container's synthetic archive from ignored
data\evaluations.json and exercises uploads and deletion. The analyst starts
with a separate empty tenant. Use its own documents for interactive inspection.
For a dedicated development stack, an operator can publish only the
validated synthetic summaries by copying data/evaluations.json to
/app/data/evaluations.json in the app container. Keep the archive out of Git.
Without it the evaluation selector shows setup instructions.
Standard clean builds require network access. The verified offline run instead
used cached atlas07final-app with read-only app, scripts, main.py and frontend
dist mounts, restart disabled, and Compose up --no-build --wait. Offline build
could not resolve deb.debian.org to install curl (apt exit 100).

Optional matched control and quality checks in the same shell:

~~~bat
set "AUDIT_ENV=%PLATFORM_ENV_FILE%"
set "PLATFORM_ENV_FILE=%TEMP%\atlas08control-%RANDOM%.env"
type "%AUDIT_ENV%" >"%PLATFORM_ENV_FILE%"
echo TELEMETRY_ENABLED=false>>"%PLATFORM_ENV_FILE%"
set "PLATFORM_PORT=18474"
set "CONTROL=docker compose --env-file "%PLATFORM_ENV_FILE%" -p atlas08control -f docker-compose.yml -f compose.workspace.yml"
%CONTROL% up -d --build --wait
python -m scripts.measure_analytics
%CONTROL% stop
set "PLATFORM_ENV_FILE=%AUDIT_ENV%"
set "PLATFORM_PORT=18473"
%STACK% stop
python -m pytest tests/api/test_analytics.py tests/unit/test_atlas_evaluation.py
python -m pytest -p no:cacheprovider --basetemp "%TEMP%\atlas-%RANDOM%-%RANDOM%" --cov=app
ruff check .
mypy app --ignore-missing-imports
python -m pip check
cd frontend
call npm ls --depth=0
call npm run lint
call npm run typecheck
call npm test
call npm run build
call npm run browser
cd ..
git diff --check
git fsck --full --strict
~~~

## Evidence and interpretation

The recorded timing and generation results below are from the initial
Milestone 08 runs. The final acceptance check repeated development and
final non-generation profiles with reranking. All 20 summaries matched
the recorded configuration, split fingerprint and non-timing scores.
Local model comparisons were preserved without repeating generation.

Run one evaluator at a time. Each summary includes run ID, timestamp, revision
and dirty flag, implementation hash, schema, dataset fingerprint, split, task,
profile, configuration digest, environment, components, n and numeric metrics.
Model runs include local digest. Atomic archive replacement retains 80 summaries
within a 256000-byte reader limit. Protect write access. Hashes do not attest
authenticity. Compare matching task, dataset, fingerprint, version, split,
implementation, components, n and environment. Inspect profile differences.
Do not infer equivalence of hardware, caches or software from these checks.

[Historical Milestone 05](architecture/overview.md) X recorded 38/40 category
successes, 16/18 complete value sets, 30/32 reference values and 0/15 nonempty
negative answers. These denominators differ from Atlas v1.

Original author-created scripts/atlas_cases.json SHA-256 (LF line endings)
5ffd8126bfa61673564b93eb39e1563cd10e576dbe26f4fd3662717647b3f03e.
Dev has 4 documents and 6 prompts. Final has 8 documents and 15 prompts.
Normalized duplicate checks cannot rule out semantic overlap. Single-page
templates, one scan, a supplied table, limited adversarial cases and no
independent human adjudication constrain conclusions. No tuning on final.

MiniLM and ephemeral Chroma returned one passage per document. At 5, all
profiles achieved mean recall, hit, reciprocal rank, binary nDCG and complete
coverage of 1 on nine positives. Mean distinct relevant documents divided by
five was 0.2222. All four absent questions returned passages. Retrieval latency
excludes query embedding and ambiguity. Median / p95 ms across 13 cases:

| Profile | Settings | ms |
|---|---|---|
| Legacy | fixed 512/50, dense 0.25 | 1.294 / 1.822 |
| Structure | 128/12, dense 0.25 | 1.316 / 1.491 |
| Hybrid | fixed, depth 10, RRF 10 | 2.315 / 3.118 |
| Reranked | hybrid plus ms-marco-MiniLM-L6-v2 | 42.550 / 135.969 |

All four extract profiles recovered 11/12 unit-bearing values and matched
8/9 positive numeric sets with one rejection, 2/2 multi-attribute matches,
one conflict and one ambiguity detected, zero partial decisions and 4/4
correct negative abstentions. All 11 citations passed labelled document,
literal quote and shared expected value checks. This cannot establish semantic
entailment. Explicit mode branch checks passed 15/15. Normalized PDF text
matched 7/7 pages with zero character errors. No table-parser or intent claim.

Local Ollama received the same eight records for each of 14 document prompts
with JSON output, temperature 0, seed 37, context 2048 and prediction limit 96.
This isolates supplied-evidence generation. Invalid JSON fails abstention.
Timing includes load. Resident MiB is a sample, not peak system memory.

| Model | Valid /14 | Exact /9 | Values /12 | Abstain /4 | Tokens | MiB | Median / p95 ms |
|---|---:|---:|---:|---:|---:|---:|---|
| TinyLlama | 3 | 0 | 0 | 0 | 4364 | 662.4 | 205.0 / 4987.1 |
| Mistral | 14 | 9 | 12 | 3 | 3588 | 4588.2 | 468.44 / 39467.57 |
| Llama 3 | 11 | 6 | 8 | 0 | 3118 | 4856.8 | 413.16 / 7430.68 |

Loopback matched stacks with two OMP/MKL threads, telemetry off vs on,
client median / p95 ms. 40 hits 9.566/10.654 vs 9.831/11.166,
24 misses 22.104/24.590 vs 22.159/23.710, 10 uploads 24.364/26.685 vs
23.887/28.502. Twenty report reads 4.418/4.758. The unpinned miss medians
were 24.182 vs 33.809. Scheduling matters. No production SLO follows.
93 events matched with zero observed drops. The browser snapshot separately
counted 5 lists, 4 uploads and 4 queries. Restart retained 451/451 rows
across test tenants. Canary checks covered the event database, sidecars,
application logs and export. No guarantee for arbitrary third-party logs.

Before production validate clean image builds, realistic concurrency, tenant
fairness, retention and erasure, backup recovery, storage access and encryption,
multi-worker behavior, alerting, provider accounting, independent evaluation
and external deployment controls. No public telemetry or cloud service tested.
