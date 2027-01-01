# Atlas knowledge workspace

## Windows CMD

Use Docker Desktop, Node 22.18+ on the 22.x line, npm and a fresh Compose
project name. The initial standard backend build needs network access for
dependencies and MiniLM. The optional local general mode and summary ranking
need Ollama running with tinyllama:latest already installed. Document
extraction works independently of Ollama.

```bat
cd /d "C:\DEV\Projects\Internship Project\Multi-Tenant AI Platform"
cd frontend
call npm ci && call npm run build
cd ..
set "PLATFORM_PORT=8000"
set "PLATFORM_ENV_FILE=%TEMP%\atlas-demo-%RANDOM%.env"
(echo APP_ENV=development&echo LLM_PROVIDER=local&echo LLM_API_KEY=changeme&echo AUTH_REGISTRATION_ENABLED=false&echo CLOUD_ENABLED=false&echo ORCHESTRATION=true)>"%PLATFORM_ENV_FILE%"
set "STACK=docker compose --env-file "%PLATFORM_ENV_FILE%" -p atlasdemo07 -f docker-compose.yml -f compose.workspace.yml"
%STACK% config -q
%STACK% up -d --build --wait
%STACK% exec app python -m scripts.manage_auth provision analyst
start "" http://127.0.0.1:8000/workspace/
```

Enter a unique 15–128 character password twice at the hidden prompt.
Provision once per account. Each gets a new empty tenant. The dummy API key
is a development placeholder. Do not use this setup for production.
The local provider is valid. With ORCHESTRATION=true managed requests use
LOCAL_MODEL (default tinyllama:latest) through the host Ollama endpoint.
Run `%STACK% stop` in the same CMD window to preserve volumes. For hot
reload, start `npm run dev` inside frontend and visit the printed local
/workspace/ URL. Vite proxies only the specified API paths to port 8000.
Use the built app for the security headers. Rebuild and restart the app
when introducing the first build into an existing backend.

## Boundaries and contracts

FastAPI mounts the read-only dist directory when present. The only public
workspace GETs are /workspace/ and generated JS and CSS assets. The CSP
allows same-origin resources, disables embedding and blocks form navigation.
No new cookies, cross-origin permissions or registration flow. A bearer
token, history and identity live in React memory. Sign in again after
reload. Sign out calls server revocation and clears local state even if
the network fails. Disconnected sessions may remain valid server-side until
expiry. Focus and 30-second checks revalidate membership without refreshing
idle time. An offline tab cannot learn about remote revocation until
reconnected. No sensitive response caching, analytics, HTML interpretation
or Markdown links. Treat answers and documents as untrusted text.

- GET /auth/me returns verified user ID, tenant ID, role, upload limit and
  general mode eligibility. Eligibility doesn't guarantee provider availability.
- GET /documents?offset=0&limit=20 returns a list of tenant document summaries
  from chunk zero. Offset 0–1000000, limit 1–50. No raw document endpoint.
  The UI requests one extra row for pagination and filters the visible page.
  Concurrent changes can shift pages. Warning lists cap at 20 entries of
  256 characters. Metadata may be absent on older protected records.
- DELETE /documents?document_id=doc_<32 lowercase hex characters> requires
  owner authorization. Missing and foreign records both return 404. Success
  returns 204 after tenant cache invalidation is requested and a scoped
  readback confirms no chunks remain. Failed verification returns 503.
  Refresh before retrying. Chroma mutations and Redis invalidation are
  separate operations. A concurrent query can finish with a pre-delete
  snapshot. Subsequent queries use the current tenant document revision.
  Pagination bounds the metadata returned, not database scan cost. Viewers can read and
  query. Editors can also upload. No role changes or member directory.
- POST /upload-doc accepts PDF, CSV, PNG and JPEG. Progress measures browser
  transfer only. Extraction is synchronous. Duplicate submissions may return
  201 with duplicate=true. Successful mutations reset local answer history.
- POST /query always sends local_only=true and explicit document or general
  mode. Document mode uses managed evidence extraction. Summary ordering
  may fall back to extraction. General is unverified and has no document
  context. Provider metadata comes from each response. No cloud activation,
  streaming, persistent chat, server cancellation or multi-turn memory.
  Existing API defaults remain unchanged outside the opt-in demo.

## Verification

From frontend run `npm run lint`, `npm run typecheck`, `npm test`,
`npm run build` and `npm run browser`. Browser tests use Edge on Windows,
Chromium elsewhere (install with `npx playwright install chromium`).
The default browser suite substitutes API responses. CI runs that suite.

For real integration, reserve a separate fresh project. Repeat the CMD
setup through the environment file step, then run the following from the
repository root with the existing development Python environment. This test
creates isolated synthetic accounts and files, exercises owner deletion
of its own test CSV and leaves synthetic volumes intact. Keep the project
name and port reserved for this test alone. For a different isolated project
set ATLAS_TEST_PROJECT to the matching Compose project name. It requires the local model.

```bat
set "PLATFORM_PORT=18473"
set "ATLAS_TEST_PROJECT=atlas07x73"
echo TELEMETRY_WORKLOAD=synthetic>>"%PLATFORM_ENV_FILE%"
set "LLM_PROVIDER=local"
set "LLM_API_KEY=changeme"
.venv\Scripts\python -m scripts.evaluate_atlas --split final
set "STACK=docker compose --env-file "%PLATFORM_ENV_FILE%" -p atlas07x73 -f docker-compose.yml -f compose.workspace.yml"
%STACK% up -d --build --wait
.venv\Scripts\python -m scripts.verify_workspace
%STACK% stop
start "" "%TEMP%\atlas07"
```

The test replaces the synthetic archive in this dedicated stack. See [analytics](analytics.md) for full prerequisites and additional screenshots. Screenshots are local only. Each run replaces login, workspace, documents,
evidence and settings PNGs at widths 360, 768 and 1440. Use synthetic data
only. Backend tests run with `python -m pytest --cov=app`. The workspace
API tests use real SQLite identities and substitute vector infrastructure.
No claims about live cloud adapters, high concurrency, external TLS or
production availability follow from these tests.
