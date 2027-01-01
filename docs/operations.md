# Atlas single-instance operations (Milestone 09)

[Measured results and outstanding findings](measurements.md)

## Scope and threat model

~~~text
Browser -> 127.0.0.1:18443 -> non-root nginx TLS -> app:8000 (one worker)
                                                       |-> SQLite identity + usage
                                                       |-> SQLite telemetry + optional evaluation archive
                                                       |-> private Chroma volume
                                                       |-> private ephemeral Redis
                                                       +-> host Ollama (optional)
~~~

This profile is for local evaluation with synthetic data. It is not cleared
for internet access, sensitive production data, replicated workers or paid calls.
Treat browsers, file contents, prompts, forwarded headers and tenant choices as
untrusted. Trust the operator, host, Docker engine, private service network,
model cache, server clock and snapshot storage. Docker administrators can read
all tenants. Never attach untrusted containers. Only the proxy publishes a
loopback port. The app also has an edge network to reach host Ollama. This is
not an egress firewall. The proxy clears forwarded identity headers, caps bodies
at 51 MiB, disables retries and access logs, uses TLS 1.2/1.3 and restricts Host.
Uvicorn ignores proxy headers. IP throttles therefore share a proxy peer.
Keep registration, debug, cloud and cross-origin access off. Production uses
no provider secret. Use random unique passwords through the hidden provisioning
prompt, a password manager, restricted local volumes and encrypted host storage.
Never add real credentials or certificates to source, build arguments or images.

Tested on Windows Docker Desktop Linux amd64 with 20 logical processors,
7.57 GiB engine memory, about 16 GiB host RAM and a 6 GiB GPU. The Python
image uses CPU inference. Ollama can use host GPU memory separately. Allow
headroom for the OS, build cache and browser. Do not extrapolate concurrency
to other machines. Check free memory and at least 8 GiB free disk before load
tests. Avoid running other intensive workloads. No system prune is required.

## Windows CMD

Use a fresh shell in the repository, Python 3.11 or 3.12 with the existing
development dependencies, Docker Compose v2 and Node 22.18+ on the 22 line.
A fresh host environment can use python -m venv .venv followed by activation
and python -m pip install -r requirements-dev.txt. Use the development
Python environment for all host scripts. TLS creation uses cryptography,
already installed through the PDF stack. The standard image includes the UI.
Only use fresh project names and unused ports. Before continuing, inspect
docker ps -a and docker volume ls. Do not reuse a historical project.

~~~bat
cd /d "C:\DEV\Projects\Internship Project\Multi-Tenant AI Platform"
call .venv\Scripts\activate.bat
docker ps -a
docker volume ls
docker info
docker build --no-cache --progress=plain -t atlas09-cpu:local .
docker build -t atlas09-cpu:local .
docker image inspect atlas09-cpu:local --format "{{.Size}}"
docker run --rm --network none atlas09-cpu:local pip check
set "ATLAS_TLS_DIR=%TEMP%\atlas-private-%RANDOM%-%RANDOM%"
python -m scripts.local_tls "%ATLAS_TLS_DIR%"
set "ATLAS_HTTPS_PORT=18443"
set "ATLAS_WORKLOAD=synthetic"
set "ATLAS_DAILY_LIMIT=100"
set "CFG=%TEMP%\atlas-config-%RANDOM%-%RANDOM%.env"
type nul > "%CFG%"
set "PROD=docker compose --env-file "%CFG%" -p atlaslocal09 -f compose.production.yml"
%PROD% config -q
%PROD% run --rm --no-deps app python -m scripts.manage_auth init
%PROD% run --rm --no-deps app python -m scripts.manage_auth provision analyst
%PROD% up -d --no-build --wait
%PROD% ps
python -c "import ssl,urllib.request,os; print(urllib.request.urlopen('https://127.0.0.1:18443/ready',context=ssl.create_default_context(cafile=os.path.join(os.environ['ATLAS_TLS_DIR'],'server.pem')),timeout=8).read())"
~~~

Do not bypass certificate verification. For interactive browser use configure
a dedicated test profile with a trusted localhost certificate. The URL is
https://localhost:18443/workspace/. The short-lived generated certificate is
for per-client trust in this exercise. No system trust store changes. Keep
the directory private using the operator's account ACL. For Linux, allow
the proxy UID read access to the key only. Replace before expiry. Any future
public deployment needs separate domain authorization, certificate issuance
and renewal, ingress hardening, security fixes and operational sign-off.

The Dockerfile pins the Node and Python base indexes, uses npm ci and a
production Vite build, separates build tools, pins resolved Linux versions,
checks the CPU wheel hash, uses English Tesseract and downloads only the
approved MiniLM revision 1110a243fdf4706b3f48f1d95db1a4f5529b4d41. Its
offline embedding smoke test checks 384 dimensions. The pip and npm build
caches may survive --no-cache. Version pins are not a fully hash-locked supply
chain. Debian mirrors, tooling and package availability still affect rebuilds.
No additional model is required. For local general mode, check ollama list
for an already installed tinyllama:latest and verify the Desktop host gateway
is accessible. Do not bind Ollama publicly. If unavailable, document extraction
still works. Optional reranking requires the reviewed snapshot mounted
read-only at LOCAL_RERANKER and compatible search settings. Defaults are unchanged.

## Stop, backup, restore and rollback

Quiesce all writers including operator archive publication. Use the exact
project and unique snapshot names. Reject an existing destination. Restore
creates fresh labeled volumes for a *new* Compose project. The older backup.sh
is a legacy partial export and must not be used for full recovery.

~~~bat
%PROD% stop
python -m scripts.snapshot backup atlaslocal09 atlasbackup09
python -m scripts.snapshot restore atlasrestored09 atlasbackup09
set "RECOVER=docker compose --env-file "%CFG%" -p atlasrestored09 -f compose.production.yml"
%RECOVER% up -d --no-build --wait
%RECOVER% ps
%RECOVER% stop
~~~

The snapshot is a local Docker named volume. A versioned JSON manifest
covers file SHA-256 values, timestamp and runtime image tag. SQLite backup
and integrity checks cover identity, membership, usage, telemetry and Chroma
SQLite. Chroma segment files and the optional evaluation archive are copied.
The app does not depend on original upload files after indexing. Redis is
reconstructible. Certificates, secrets, models, logs and external configuration
are excluded. Record the exact image ID and operator settings privately with
each recovery point. Snapshots are sensitive and checksums do not authenticate
a malicious replacement. Keep separate encrypted off-host copies under an
approved retention policy before relying on disaster recovery.

The operator must hold the maintenance window throughout. An active source,
existing target, unexpected identity file, checksum failure or uncheckpointed
journal stops recovery. If this occurs, preserve the source, investigate,
quiesce cleanly and retry with new names. Never manually discard WAL files.
A failed operation may leave an incomplete volume. Do not use it. Restored
sessions are cleared only in the fresh copy. Reauthenticate and verify roles,
known queries and citations, quota and telemetry before accepting traffic.
A recovery point predating a password change, revocation or generation must
be reconciled with the operator's records before use. No zero-downtime guarantee.

For upgrades, record image IDs, retain the previous image under a private
local tag, stop writers, snapshot and rehearse on a new stack. Verify /ready,
login, isolation and a sample query before switching. Roll back by stopping
the new stack and returning to the preserved compatible image and volumes.
Do not blindly reopen an older quota or identity snapshot.

Automated local TLS rehearsal creates synthetic users, performs actual backup
and restore and stops both new projects. Reserve port 18443 first. Require an
idle local TinyLlama service. Never run test scripts with Python optimization
enabled, which disables assertions.

~~~bat
set "ATLAS_TLS_DIR=%TEMP%\atlas-rehearsal-%RANDOM%-%RANDOM%"
python -m scripts.rehearse
~~~

## Standalone Linux equivalent

Use Docker Engine with Compose v2 on amd64. Substitute an appropriately
protected certificate directory and a verified gateway if using a host model.
Docker Desktop host resolution is not guaranteed on native Linux.

~~~sh
. .venv/bin/activate
docker build -t atlas09-cpu:local .
export ATLAS_TLS_DIR="$(mktemp -d)/tls" ATLAS_WORKLOAD=synthetic
python -m scripts.local_tls "$ATLAS_TLS_DIR"
proxy_uid=$(docker run --rm --entrypoint id nginxinc/nginx-unprivileged:stable-alpine@sha256:f5116ed4606f3eb015dd4a8e28cb9b351476dc0ad4bc6e9f93b19cec130cdf03 -u)
setfacl -m "u:$proxy_uid:rx" "$ATLAS_TLS_DIR"
setfacl -m "u:$proxy_uid:r" "$ATLAS_TLS_DIR/server.key" "$ATLAS_TLS_DIR/server.pem"
atlas_compose() { docker compose --env-file /dev/null -p atlaslocal09 -f compose.production.yml "$@"; }
atlas_compose config -q
atlas_compose run --rm --no-deps app python -m scripts.manage_auth init
atlas_compose run --rm --no-deps app python -m scripts.manage_auth provision analyst
atlas_compose up -d --no-build --wait
curl --fail --cacert "$ATLAS_TLS_DIR/server.pem" https://127.0.0.1:18443/ready
atlas_compose stop
python -m scripts.snapshot backup atlaslocal09 atlasbackup09
python -m scripts.snapshot restore atlasrestored09 atlasbackup09
docker compose --env-file /dev/null -p atlasrestored09 -f compose.production.yml up -d --no-build --wait
~~~

## Local verification commands

These commands use the dedicated synthetic HTTP project only. Do not expose
it publicly. Reserve 18473. The recovery harness deliberately stops and starts
its own Redis, Chroma and app. It also checks concurrent query and deletion.
Run model profiling separately when no one else is using Ollama, with sufficient
GPU and RAM headroom. It unloads the named local model after each cycle.

~~~bat
cd frontend
call npm ci
cd ..
set "APP_ENV=development"
set "LLM_PROVIDER=local"
set "LLM_API_KEY=changeme"
set "CLOUD_ENABLED=false"
set "HF_HUB_OFFLINE=1"
set "TRANSFORMERS_OFFLINE=1"
set "OMP_NUM_THREADS=2"
set "MKL_NUM_THREADS=2"
set "PLATFORM_ENV_FILE=%TEMP%\atlas-lab-%RANDOM%-%RANDOM%.env"
(echo APP_ENV=development&echo LLM_PROVIDER=local&echo CLOUD_ENABLED=false&echo ORCHESTRATION=true&echo TELEMETRY_WORKLOAD=synthetic)>"%PLATFORM_ENV_FILE%"
set "ATLAS_TEST_PROJECT=atlas09load"
set "PLATFORM_PORT=18473"
set "LAB=docker compose --env-file "%PLATFORM_ENV_FILE%" -p %ATLAS_TEST_PROJECT% -f docker-compose.yml -f compose.lab.yml"
%LAB% config -q
%LAB% up -d --no-build --wait
python -m scripts.load_atlas
python -m scripts.load_atlas --seconds 600
python -m scripts.check_recovery
python -m scripts.evaluate_atlas --split dev --rerank
python -m scripts.evaluate_atlas --split final --rerank
python -m scripts.verify_workspace
%LAB% stop
python -m scripts.profile_local tinyllama:latest
python -m scripts.profile_local mistral:latest
python -m scripts.profile_local llama3:latest
python -m scripts.profile_local tinyllama:latest --schema
python -m scripts.profile_local mistral:latest --schema
python -m scripts.profile_local llama3:latest --schema
python -m pytest -p no:cacheprovider --basetemp "%TEMP%\atlas-tests-%RANDOM%-%RANDOM%" --cov=app
ruff check .
mypy app --ignore-missing-imports
python -m pip check
cd frontend
call npm run lint
call npm run typecheck
call npm test -- --run
call npm run build
call npm run browser
call npm audit
cd ..
git diff --check
git fsck --full --strict
~~~

Do not run the profiling commands back-to-back with another active model
session. Wait for the prior local model to leave ollama ps. On low-memory
hosts run one phase at a time. Record docker stats, disk and host RAM during
load tests. Stop on any isolation failure, unexpected status, restarts,
resource exhaustion or sustained memory growth. The harness checks app
cgroup memory at 2 GiB, event storage at 256 MiB and host disk at 8 GiB
before phases and every 30 seconds during the soak.

## Operating limits

* One Uvicorn worker. Fast rejection with no application wait queue at
  20 active requests, 8 authentication requests (2 password hashes), 8
  queries, 2 uploads, 3 analytics readers and 12 miscellaneous operations.
  Liveness is exempt. After authorization allow four operations per tenant,
  one mutation and one managed generation per tenant, two generations globally.
  Admission uses 429 or 503 and Retry-After. Quota rejection is a separate 429.
* Deadline starts at ASGI entry, 60 seconds normally and 120 for uploads.
  It limits body reads, stage checkpoints, provider generation, renderer and
  post-construction Chroma transports. Redis has one-second socket timeouts,
  Docker DNS one attempt at one second. These are not hard wall-clock bounds.
  Linux main-thread Chroma constructor has a 20-second alarm when available.
  Native Windows and non-main-thread startup lack that guarantee. Linux
  rendering has a separate process group and 1 GiB address-space limit.
  On Windows the parent kills the direct child only. Client disconnect,
  in-progress native inference, thread scheduling and committed mutations
  cannot be instantaneously cancelled. Drain writers before maintenance.
* Upload limits remain 50 MiB, 60 pages, 8 million pixels and 500000 extracted
  characters by default. The listing batch containing chunk zero is written
  last. Cleanup after errors is best effort. Inspect orphaned partial writes
  after a hard crash. In-flight reads can finish with old evidence. New queries
  verify current tenant chunk IDs before a cache hit. The ID scan is retained
  to protect correctness. Cross-store atomicity is unavailable.
* Managed generation uses an identity database WAL transaction per reservation.
  Server UTC day, default 100 requests per tenant, policy override requests.
  Reserved attempts count even on timeout. Eight day buckets are retained
  during activity. Never trust a rolled-back clock. The production profile
  always uses managed routing. Development compatibility providers are outside
  this production guarantee. No public quota reset. Cloud disabled. A cloud
  policy additionally needs an exact active deployment, applicable rates,
  bounded context and positive daily_micro_usd. Reserve full configured input
  context plus output cap in integer microdollars rounded up. Only verified
  in-bound token counts can lower the charge once. Unknowns keep the bound.
  Estimates exclude provider fees, pricing changes and hidden usage. No billing
  guarantee or authorization for live cloud calls.
* The 50000-event cap reclaims the oldest event in the busiest tenant/workload
  partition. This is shared adaptive capacity, not a guaranteed minimum.
  A globally saturated store pays for a grouping query on write. Retention,
  5000-event read limit and incomplete-window warnings remain. Known drop
  gaps persist on the next successful write through bounded eviction markers.
  Exact drop counts reset on restart. Loss before a successful flush cannot
  always be detected.
* /health is liveness. /ready checks identity, usage and Chroma. HTTP 503
  means unavailable. Redis or telemetry failure can produce degraded with 200.
  Redis is required at initial Compose startup. Model availability is checked
  when requested. Monitor owner-only /analytics and /analytics/metrics,
  p95, refusals, collection gaps, missing samples, CPU and disk. Investigate
  repeated 503, increasing lock errors or stale readiness before scaling.
  Keep trusted local logs private. Recheck service health after restarts.
  Recreate the proxy if an app replacement changes its upstream address.

## Closure notes

Check available Docker network pools before creating fresh stacks. If
automatic allocation fails, preserve existing networks and volumes. Supply
a project-specific Compose override with unused private subnets for edge
and backend, after checking Docker networks, host routes and VPNs. The
rehearsal needs four unused subnets for two projects. A failed restore must
be retried under fresh names. Do not reuse partial targets.

For the verified Linux type check on Windows CMD use the built image with
an ephemeral installation of the pinned checker. This requires package
network access. No change is made to the image.

~~~bat
docker run --rm --memory 2300m --cpus 1.5 -v "%CD%/pyproject.toml:/app/pyproject.toml:ro" atlas09-cpu:local sh -ec "pip install --target /tmp/lint --no-cache-dir --no-deps mypy==1.10.0 mypy-extensions==1.1.0 types-redis==4.6.0.20240417 && PYTHONPATH=/tmp/lint python -m mypy app --cache-dir=/tmp/types --ignore-missing-imports"
~~~

The local load harness also accepts the dedicated project atlas09secure.
Use an unused supported project name. Run the browser check only after an
offline evaluation archive exists and frontend dependencies are installed.
