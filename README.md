# Multi-Tenant AI Platform ? Atlas

Atlas is a local document workspace for asking factual questions about PDFs,
scanned pages, images and CSV records. A user can inspect the quoted source
of a value, see when supporting information is missing and switch explicitly
to general chat. A second tenant cannot select the first tenant's workspace
by changing a request field.

**Proposed version: v1.0.0-beta.1.** Suitable for a local demonstration with
synthetic data. Public deployment is blocked. Read the [security policy](SECURITY.md)
and [release assessment](docs/release.md) before operating it.

[Quick start](#quick-start) ? [Four-minute demo](docs/demo.md) ?
[Architecture diagrams](docs/architecture/atlas.md) ? [AI evaluation](docs/field-study.md) ?
[Recovery runbook](docs/operations.md)

## What works and what breaks

A CSV row containing `Solar,18 V,4 kg` under `unit,voltage,weight` supports
?What is Solar voltage?? The answer includes the value, source and evidence
ID. A question about an absent attribute should produce insufficient evidence.

In a synthetic held-out test the system retrieved all required documents for
44/44 positive questions but gave complete answers to **17/44**. It abstained
on 17/17 negative questions. Strict entity matching and multi-attribute
phrasing account for much of the gap. A document hit alone does not establish
that an answer is correct. See the [case review worksheet](docs/review.md).

## Request flow

1. FastAPI checks a bearer session, current membership and role. Login uses
   Argon2id and bounded password work. The browser keeps credentials out of
   persistent browser storage.
2. The uploader validates sizes and formats. Native PDF text and recognized
   tables retain page provenance. Tesseract handles scanned pages. CSV rows
   preserve string values. Extraction warnings are surfaced where available.
3. The worker splits text, embeds it locally with MiniLM and stores chunks
   in a shared, tenant-filtered Chroma collection. Uploads are synchronous.
4. A document question checks the tenant, policy and document revision before
   using an eligible Redis result. Otherwise Atlas searches for relevant
   chunks and selects supported facts. Hybrid retrieval and reranking are
   optional.
5. The server constructs claims and citations. A managed summary can reorder
   supported evidence. A failed document lookup never authorizes general
   generation. General mode uses separate, explicitly requested inference.
6. Owners can inspect retained metrics, latency, cache behavior and compatible
   evaluation summaries. Missing samples and incomplete windows matter.

## Quick start

Use Docker Desktop with Linux containers, Compose v2 and an unused loopback
port. Run from the repository root. The image builds the frontend, installs
CPU dependencies and obtains the pinned embedding snapshot on first build.
Plan for about 16 GiB host RAM and 8 GiB Docker memory as on the test host.
For general chat, start an existing local Ollama installation with
`tinyllama:latest` already available. Document extraction works without it.

For Windows PowerShell, use a fresh project name. Inspect existing stacks
and networks first. The development profile below serves HTTP locally.
Never publish it or reuse a real password.

~~~powershell
docker ps -a
docker network ls
$project = "atlasdemo" + [guid]::NewGuid().ToString("N").Substring(0,8)
$env:PLATFORM_PORT = "18473"
$env:PLATFORM_ENV_FILE = Join-Path $env:TEMP "$project.env"
@("APP_ENV=development","LLM_PROVIDER=local","AUTH_REGISTRATION_ENABLED=false","CLOUD_ENABLED=false","ORCHESTRATION=true","TELEMETRY_WORKLOAD=synthetic") | Set-Content -Encoding ascii $env:PLATFORM_ENV_FILE
$demoOverride = Join-Path $env:TEMP "$project.yml"
@("services:", "  app:", "    image: ${project}:local") | Set-Content -Encoding ascii $demoOverride
function Invoke-AtlasDemo {
    docker compose --env-file $env:PLATFORM_ENV_FILE -p $project -f docker-compose.yml -f compose.lab.yml -f $demoOverride @args
}
Invoke-AtlasDemo config -q
Invoke-AtlasDemo up -d --build --wait
Invoke-AtlasDemo exec app python -m scripts.manage_auth provision analyst
Invoke-RestMethod http://127.0.0.1:18473/ready
~~~

Choose a unique password at the hidden prompt. Open
[Atlas](http://127.0.0.1:18473/workspace/). Keep the same shell and stop with
`Invoke-AtlasDemo stop`. Named volumes remain. Record the project name for reuse.
If Docker cannot allocate a subnet, see [network guidance](docs/operations.md#closure-notes).
The lab Compose file uses a local image tag. Use a separate build tag
override if another project relies on that tag.

For [Windows CMD](docs/workspace.md), [Linux and local HTTPS](docs/operations.md)
or [API usage](docs/api/reference.md), follow the linked procedures.
The production-style profile exposes only a loopback TLS proxy. Initialize
identity storage before first startup. Keep registration and cloud off.
Do not use development `.env` files in production.

## Configuration and API

| Setting | Recommended demonstration behavior |
|---|---|
| `ORCHESTRATION` | Enable the managed path for the workspace |
| `CLOUD_ENABLED` | False, including when local generation is unavailable |
| `LOCAL_MODEL` | tinyllama:latest for lightweight general chat |
| `CHUNK_STRATEGY` | fixed, 512 characters with 50 overlap |
| `SEARCH_MODE` | legacy cosine search, K=5 and threshold 0.25 |
| `LOCAL_RERANKER` | Empty unless the verified optional snapshot is mounted |
| `LOCAL_REQUESTS` | Default 100 managed generations per tenant UTC day |

Use `POST /auth/login` and send its opaque bearer to protected endpoints.
`POST /upload-doc` requires multipart data. Use `GET /documents`,
`POST /query` and owner-only `DELETE /documents?document_id=...`.
`GET /logs` provides a retained summary. Owners can access `/analytics` and
its exports. `/health` checks liveness and `/ready` checks dependencies.
Never include passwords or bearer strings in diagnostic captures.

## Project map

| Location | Responsibility |
|---|---|
| [main.py](main.py), [app/config](app/config) | Startup, settings and dependency wiring |
| [app/middleware](app/middleware), [app/runtime.py](app/runtime.py) | Authorization, admission and deadlines |
| [app/rag](app/rag), [app/services](app/services) | Parsing, retrieval, grounding, provider policies and usage |
| [app/repositories](app/repositories), [app/cache](app/cache) | SQLite, Chroma and Redis |
| [app/telemetry.py](app/telemetry.py) | Tenant metrics and retention |
| [frontend](frontend) | React, TypeScript, Vite and Playwright |
| [tests](tests), [scripts](scripts) | Regression, benchmark and recovery tools |

## Tests and engineering evidence

Use Python 3.11, English Tesseract and Node 22.18+ on the 22 line.
Create and activate a fresh virtual environment before installing development
packages. Host resolution can differ from the pinned Linux image.

~~~sh
python -m pip install -r requirements-dev.txt
python -m pip check
python -m pytest --cov=app
ruff check .
mypy app --ignore-missing-imports
cd frontend
npm ci
npm run lint
npm run typecheck
npm test -- --run
npm run build
npm run browser
npm audit
~~~

The mock browser suite uses Edge on Windows. The live workflow requires the
separate test stack described in the [runbook](docs/operations.md).
The pinned Windows mypy checker previously crashed in third-party code.
Use the documented Python 3.11 container check if affected.

- [Field experiment and limitations](docs/field-study.md). 32 synthetic
  documents and 126 questions. The split is document-disjoint with shared
  task patterns.
- [Historical analytics and evaluation](docs/analytics.md). Reproduction
  commands and dashboard archive definitions.
- [Measured capacity and dependency register](docs/measurements.md).
  The Milestone 09 image fell from 11.02 GB to 2.48 GB using CPU wheels.
  A ten-minute synthetic test at four requests per second completed 2,400
  operations. This does not establish an internet service capacity.
- [Release verification](docs/release.md). Current tests, limitations,
  upgrade and rollback notes.
- [Interview practice](docs/interview.md) and [project history](CHANGELOG.md).

## Project history

Built by Harsh Kumar as an Advanced AI/ML Engineering capstone.
[GitHub](https://github.com/harshkumary07-cmd) ?
[LinkedIn](https://www.linkedin.com/in/harshkumar07nexus/)

The [earlier README](https://github.com/harshkumary07-cmd/Multi-Tenant-AI-Platform/blob/c4feddf437d396d2ce534bf02fce4fdc7c388a85/README.md)
preserves the assignment narrative, historical examples and screenshots.
Use current instructions for authentication and deployment.
Earlier [architecture](docs/screenshots/11_high_level_architecture.png),
[Swagger](docs/screenshots/01_swagger_overview.jpeg),
[upload](docs/screenshots/04_document_upload.jpeg),
[retrieval](docs/screenshots/05_skills_query.jpeg),
[profile](docs/screenshots/07_complete_profile_query.jpeg) and
[Docker](docs/screenshots/02_running_containers.jpeg) images are historical.
The [extraction study](docs/extraction-history.md) retains earlier benchmark
tables and their original limitations.
