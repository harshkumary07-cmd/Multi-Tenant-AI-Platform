# Milestone 09 local measurements

[Operating guide](operations.md) · [Earlier evaluations](analytics.md)

Synthetic loopback tests on Windows with Docker Desktop. Do not use these
results as internet capacity targets. Base ab8a469 and the uncommitted
candidate used the same two-thread OMP/MKL settings. The old image had a
source overlay, the new one bundled the workspace and used CPU-only wheels.
Scheduling, dependencies and process state differ. No statistical significance
claim. All ports were loopback-only.

## Matched comparison

| Measurement | Baseline | Candidate |
|---|---:|---:|
| Engine image size, bytes | 11020125022 | 2482067451 |
| No-cache build, seconds | previously blocked offline | 177.293 initial CPU build |
| Cached source rebuild, seconds | unavailable | 3.769 |
| Stack startup, seconds | about 17 from Compose age | 16.884 |
| Cache hit, 80 requests p50 / p95 ms | 10.914 / 11.938 | 8.118 / 9.314 |
| Cache miss, 48 requests | 23.346 / 30.135 | 21.462 / 38.838 |
| CSV upload, 20 requests | 25.334 / 28.604 | 23.581 / 31.477 |
| Analytics, 20 requests | 5.774 / 6.225 | 5.872 / 6.327 |
| App CPU delta, seconds | 2.653 | 2.672 |
| Telemetry file size delta, bytes | 440312 | 102448 |

Two instrumented tenant clients on each build used the measure_analytics
workload with project, port and both client flags redirected to that build.
The checked tenant reconciled 70 queries, 11 uploads and 12 lists. No canary
matches in its export, app logs or event files. The initial uncached build
installed system, npm and Python dependencies, acquired the existing pinned
MiniLM revision and verified offline encoding. It did not erase BuildKit
cache mounts. The subsequent dependency patch rebuild took 119.888 s.
After formatting and adding the schema option to host scripts, a separate
atlas09-reviewed:local rebuild measured 2482067597 bytes. The standard
build reused dependency layers. Building with --network=none failed.
The resulting standard build passed non-root CPU imports with networking
disabled at runtime. Integration timings refer to the earlier image. An earlier
source-mounted app sampled 583.7 MiB with docker stats after activity.
No matched idle RSS comparison was captured. The candidate recorded 6770.5
ms embedding startup, a mixed query/upload embedding median of 7.615 ms
(n=5), retrieval 8.044 (n=2), indexing 12.850 (n=3) and OCR 230.287 (n=1).
The tenant-scoped document revision check remains. Avoiding repeated
collection creation removed a request round trip. Miss and upload tails
worsened despite better medians.

## Early CPU build stress and soak

This run preceded final dependency, collection reuse and DNS changes. Two
tenants had overlapping questions with distinct expected voltages. The
harness checked positive answers, sampled cgroup memory and CPU, and stopped
on unexpected errors. Time includes refusals. CPU seconds cover the app
container only, including measurement overhead. Memory is end-of-phase
cgroup bytes including cache. Throughput includes rejections.

| Profile | Clients | OK / limited | requests/s | p50 / p95 / p99 / max ms | CPU s | Memory bytes | Hits |
|---|---:|---:|---:|---|---:|---:|---:|
| Identity | 1 | 12 / 0 | 227.92 | 4.20 / 5.26 / 5.26 / 5.26 | .123 | 811552768 | 0 |
| Cache hit | 1 | 12 / 0 | 66.97 | 13.14 / 32.67 / 32.67 / 32.67 | .182 | 810733568 | 12 |
| Cache miss | 1 | 12 / 0 | 32.70 | 29.99 / 35.22 / 35.22 / 35.22 | .521 | 811769856 | 0 |
| Duplicate upload | 1 | 12 / 0 | 77.72 | 12.63 / 17.16 / 17.16 / 17.16 | .158 | 812142592 | 0 |
| Analytics | 1 | 12 / 0 | 208.34 | 4.53 / 6.30 / 6.30 / 6.30 | .134 | 812224512 | 0 |
| General | 1 | 2 / 0 | .59 | 1695.73 / 3162.80 / 3162.80 / 3162.80 | .142 | 817995776 | 0 |
| Mixed | 1 | 80 / 0 | 75.00 | 12.00 / 28.25 / 60.17 / 60.17 | .844 | 816340992 | 30 |
| Mixed | 5 | 80 / 0 | 103.46 | 31.84 / 177.12 / 206.51 / 206.51 | 1.837 | 820125696 | 30 |
| Mixed | 10 | 57 / 23 | 89.23 | 48.22 / 370.72 / 851.20 / 851.20 | 2.396 | 825421824 | 20 |
| Mixed | 20 | 16 / 64 | 420.13 | 7.48 / 138.32 / 183.95 / 183.95 | .400 | 827875328 | 3 |

Login took 63.56 and 81.85 ms. Zero unexpected failures and zero observed
tenant drops. Twenty clients tested overload. Five was the largest tested
mixed burst without refusal. No application waiting queue was added.

After warmup, four clients sent four operations per second for 600 seconds.
All 2400 succeeded, 900 cache hits, p50 36.565, p95 96.274, p99 171.058,
max 1471.001 ms. Both tenants counted 902 operations including warmup,
450 hits and 151 misses each. Auth polling and analytics are excluded.
App CPU delta 34.460 s. Cgroup memory began at 824578048 bytes, sampled
peak 827822080 and ended at 716709888. Event files grew from 1053648 to
2028496 bytes. No app restart or observed drop. Concurrent host tasks
contributed noise. No leak-freedom, long-term saturation or database lock
guarantee. The load test excludes sustained generation and continuous OCR.

## Local Ollama probe

Previously documented supplied-record exact scores were TinyLlama 0/9,
Mistral 9/9 and Llama 3 6/9. Their valid structured counts were respectively
3/14, 14/14 and 11/14. Those are separate historical experiments.

The new experiment repeats one supported and one absent question. Use
scripts.profile_local with each approved tag, then repeat with --schema.
Each condition uses two unload cycles, two cold calls, four warm serial calls
and four calls in concurrent pairs. Cold means absent from Ollama memory,
not an empty filesystem cache. First is the first nonempty streamed content.
Throughput uses Ollama decode counts and durations. The plain JSON instruction
was ambiguous and scored 0/10 schema-valid on every model. That does not
establish incorrect factual content in every invalid response.

| Plain JSON model | Cold median / load / first ms | Warm median / first ms | Warm tokens/s | Concurrent median ms | Resident / VRAM MiB |
|---|---|---|---:|---:|---|
| TinyLlama | 2229 / 2062 / 2135 | 114 / 23 | 193 | 152 | 662 / 662 |
| Mistral | 6119 / 5351 / 5582 | 631 / 78 | 25.79 | 902 | 4588 / 3913 |
| Llama 3 | 7120 / 6530 / 6746 | 620 / 107 | 26.345 | 810 | 4857 / 4032 |

Mistral had a 6929.97 ms warm outlier. With explicit schema, all models
returned 10/10 structurally valid results. Exact positive / correct negative
counts were 0/6 and 0/4 for TinyLlama, 6/6 and 4/4 for each larger model.
Warm serial median ms were 133.61, 404.57 and 523.23. These are repeated
measurements on two examples. They cannot replace held-out quality tests.
GPU utilization was sampled opportunistically, no isolated per-model CPU
or GPU utilization series. Keep deterministic extraction for factual work
and limit local generation to available memory. No default promotion.

## Failures, recovery and assurance

* Combined readiness plus query during stopped Redis took 20.802 s before
  DNS tuning and 3.040 s afterward. Degraded readiness, correct uncached 200.
  Chroma interruption returned unavailable and query 503, 7.846 then 2.017 s.
  Service resumes, invalid input, incomplete multipart disconnect, app restart,
  overlapping query/deletion and subsequent absence all passed. Linux alarm
  and renderer process group cleanup passed with a sleeping child process.
  A real stalled Chroma constructor was not independently simulated.
* Real local nginx HTTPS rehearsal verified trust with the generated certificate,
  session invalidation, owner and viewer rights, second-tenant separation,
  restored answer and citations, daily quota denial and three owner events.
  Offline backup took 0.906 s and restore 0.782 s. Startup plus checks took
  18.5 s. Recovery point was the stopped synthetic source. No guaranteed RTO.
* Python audit of installed image distributions initially reported 92 records
  across 14 packages. After updating python-multipart to 0.0.31, python-dotenv
  to 1.2.2 and builder environment pip to 26.3.1, the audit reported 64
  records across 11 packages (39 distinct reported IDs). These are advisory
  matches, not verified exploitability. Review chromadb, langchain-core,
  langchain-text-splitters, langsmith, orjson, pdfminer-six, pillow,
  sentence-transformers, setuptools, starlette and transformers before release.
  Several remedies entail coupled upgrades. npm audit reported zero. Docker
  Scout required sign-in, so no complete OS/container scan. No cloud calls.
  Nginx uses the BSD-licensed upstream server and an unprivileged image.
  The direct patch releases retain Apache-2.0 (multipart), BSD (dotenv) and
  MIT (pip) licensing. No full transitive license clearance.
* Local backend 857 passed, coverage 91.16%, one upstream multipart import
  deprecation warning. Host used the two updated Python packages in a temporary
  target on PYTHONPATH. The existing host venv was not overwritten. Ruff,
  mypy (67 files), pip check, npm ci, ESLint, TypeScript, 8 Vitest cases,
  build, 4 mocked workflows and one real Edge workflow passed. Twenty
  non-generation summaries reproduced with matching configuration, fingerprints
  and non-timing metrics. Reranked final retrieval p50/p95 108.978/240.820 ms
  (n=13), versus earlier 42.550/135.969 under different host conditions.
  No change to ranking settings. Updated remote CI remains unexecuted.

## Final dependency review (January 2 local run)

Scope is the application image. Package identifiers and versions were matched
against PyPI using pip-audit. Links below resolve to OSV records. Severity
prefers the GitHub-reviewed alias rating, otherwise the first available OSV
CVSS base rating. Missing fixes mean no fix listed in the audit. Records can
overlap, including aliases across packages. These are applicability judgments
from code and configuration review, not exploit tests.

Before closure the application image had 64 records, 39 IDs, 11 packages.
The PDF patch moved pdfplumber 0.11.0 to 0.11.11 and pdfminer.six to 20260107.
FastAPI 0.111.0 moved to 0.128.0 for Starlette 0.50.0. The first 0.48.0
candidate added a Range finding and was discarded. The final image has
56 records, 35 IDs, 10 packages. Of 130 installed distributions the local
torch 2.16.0+cpu build was skipped by pip-audit. Public torch 2.16.0 had
zero PyPI records when checked. That does not certify the CPU binary.
The unmodified host environment separately had 251 records, 188 IDs,
28 packages. Host tests used temporary patched package targets. Rebuild
the development environment before handling untrusted data.

### Application image advisory register

Fixed rows show the affected version before replacement. Starlette became
directly pinned during closure. Open includes mitigated paths. The last
column records reachability and the required control.

| Package | Role | Advisory | Severity | Listed fix | Status | Exposure and control |
|---|---|---|---|---|---|---|
| chromadb 0.5.3 | direct | [PYSEC-2026-3813](https://osv.dev/vulnerability/PYSEC-2026-3813) | High | Unlisted | Open | Direct database reads and writes. Keep clients off the internal API and enforce tenant filtering at Atlas. |
| chromadb 0.5.3 | direct | [PYSEC-2026-3814](https://osv.dev/vulnerability/PYSEC-2026-3814) | Critical | Unlisted | Open | Server repository execution. No Atlas v2 model-management route or client-controlled model repository. Keep service private and verify server version separately. |
| chromadb 0.5.3 | direct | [PYSEC-2026-3815](https://osv.dev/vulnerability/PYSEC-2026-3815) | High | Unlisted | Open | Database RBAC scope. Atlas uses application ownership checks, not SimpleRBAC. Never grant direct network access. |
| langchain-core 0.2.43 | indirect | [PYSEC-2026-1518](https://osv.dev/vulnerability/PYSEC-2026-1518) | High | 0.3.80, 1.0.7 | Open | Template attributes. No dynamic prompt engine. Keep templates operator controlled. |
| langchain-core 0.2.43 | indirect | [PYSEC-2026-2193](https://osv.dev/vulnerability/PYSEC-2026-2193) | High | 1.2.22 | Open | Config file traversal. No prompt config loader. Disallow imported prompt manifests. |
| langchain-core 0.2.43 | indirect | [PYSEC-2026-2562](https://osv.dev/vulnerability/PYSEC-2026-2562) | Low | 1.2.11 | Open | Remote image counting. No ChatOpenAI image processing. Retain text-only input. |
| langchain-core 0.2.43 | indirect | [PYSEC-2026-2563](https://osv.dev/vulnerability/PYSEC-2026-2563) | Moderate | 0.3.84, 1.2.28 | Open | Template validation. Do not pass user templates to LangChain. |
| langchain-core 0.2.43 | indirect | [PYSEC-2026-2564](https://osv.dev/vulnerability/PYSEC-2026-2564) | High | 0.3.85, 1.3.3 | Open | Object reconstruction. No LangChain object imports. Keep archives plain typed data. |
| langchain-core 0.2.43 | indirect | [PYSEC-2026-373](https://osv.dev/vulnerability/PYSEC-2026-373) | Critical | 0.3.81, 1.2.5 | Open | Secret disclosure through deserialization. Do not accept serialized LangChain objects. |
| langchain-text-splitters 0.2.2 | direct | [PYSEC-2026-1520](https://osv.dev/vulnerability/PYSEC-2026-1520) | High | 0.3.9 | Open | XML entities. Only RecursiveCharacterTextSplitter used. Exclude HTML/XML splitters. |
| langchain-text-splitters 0.2.2 | direct | [PYSEC-2026-77](https://osv.dev/vulnerability/PYSEC-2026-77) | Moderate | 1.1.2 | Open | URL splitter. Keep URL ingestion disabled. |
| langsmith 0.1.147 | indirect | [CVE-2026-59152](https://osv.dev/vulnerability/CVE-2026-59152) | High | 0.8.18 | Open | Tracing middleware file read. Middleware absent. Keep tracing disabled. |
| langsmith 0.1.147 | indirect | [PYSEC-2026-2555](https://osv.dev/vulnerability/PYSEC-2026-2555) | High | 0.8.0 | Open | Untrusted prompt pull. No hub requests. Do not enable remote prompt sync. |
| langsmith 0.1.147 | indirect | [PYSEC-2026-2582](https://osv.dev/vulnerability/PYSEC-2026-2582) | High | 0.8.0 | Open | Untrusted manifest loading. Disallow prompt pulls. |
| langsmith 0.1.147 | indirect | [PYSEC-2026-2583](https://osv.dev/vulnerability/PYSEC-2026-2583) | Moderate | 0.7.31 | Open | Incomplete trace redaction. Keep LangSmith tracing disabled. |
| orjson 3.13.0 | indirect | [PYSEC-2026-4403](https://osv.dev/vulnerability/PYSEC-2026-4403) | High | Unlisted | Open | JSON key substitution. No direct Atlas orjson use. Restrict database input and review transitive consumers. |
| orjson 3.13.0 | indirect | [PYSEC-2026-4404](https://osv.dev/vulnerability/PYSEC-2026-4404) | High | Unlisted | Open | Compact encoding overflow. Internal vector/telemetry serialization requires review. Limit nested input. |
| orjson 3.13.0 | indirect | [PYSEC-2026-4405](https://osv.dev/vulnerability/PYSEC-2026-4405) | Moderate | Unlisted | Open | Released memoryview. No explicit buffer recycling. Avoid untrusted buffer adapters. |
| orjson 3.13.0 | indirect | [PYSEC-2026-4406](https://osv.dev/vulnerability/PYSEC-2026-4406) | Critical | Unlisted | Open | Nested array overflow. Restrict internal producers to known schemas. No assurance for transitive encoders. |
| pdfminer-six 20231228 | indirect | [PYSEC-2026-1761](https://osv.dev/vulnerability/PYSEC-2026-1761) | High | 20251230 | Fixed | Local CMap loading. Remove vulnerable pickle dependency and restrict parser files. |
| pdfminer-six 20231228 | indirect | [PYSEC-2026-1762](https://osv.dev/vulnerability/PYSEC-2026-1762) | High | 20251107 | Fixed | Untrusted PDFs reach extraction. Replace vulnerable CMap loader and retain subprocess limits. |
| pillow 13.0.0 | direct | [CVE-2026-137940](https://osv.dev/vulnerability/GHSA-rr9w-vmjp-9cg9) | Moderate | Unlisted | Open | ImageMath arithmetic. No expression evaluation. Maintain image and page caps. |
| sentence-transformers 3.0.1 | direct | [PYSEC-2026-4164](https://osv.dev/vulnerability/PYSEC-2026-4164) | Critical | 5.6.0 | Open | Local model modules can execute. Only pinned read-only snapshots from trusted sources. Never load tenant paths. |
| setuptools 79.0.1 | tool | [GHSA-xmj3-9gf7-h52w](https://osv.dev/vulnerability/GHSA-xmj3-9gf7-h52w) | Low | 84.1.0 | Open | Windows legacy wheel installation. Linux runtime excludes Windows path. Use trusted wheels only. |
| setuptools 79.0.1 | tool | [PYSEC-2026-3447](https://osv.dev/vulnerability/PYSEC-2026-3447) | Moderate | 83.0.0 | Open | Source builds. No runtime builds. Require trusted build inputs. |
| starlette 0.50.0 | direct | [PYSEC-2026-161](https://osv.dev/vulnerability/PYSEC-2026-161) | Moderate | 1.0.1 | Open | Untrusted Host. Fixed nginx Host and scope-based route checks. Keep direct app private. |
| starlette 0.37.2 | direct | [PYSEC-2026-1941](https://osv.dev/vulnerability/PYSEC-2026-1941) | Moderate | 0.47.2 | Fixed | Multipart spooling blocks event loop. Patched and upload concurrency bounded. |
| starlette 0.48.0 | direct | [PYSEC-2026-1942](https://osv.dev/vulnerability/PYSEC-2026-1942) | High | 0.49.1 | Fixed | Static Range merging. Intermediate candidate only. Removed before accepted run. |
| starlette 0.37.2 | direct | [PYSEC-2026-1943](https://osv.dev/vulnerability/PYSEC-2026-1943) | High | 0.40.0 | Fixed | Unbounded multipart fields. Patched and length checked after authorization. |
| starlette 0.50.0 | direct | [PYSEC-2026-2280](https://osv.dev/vulnerability/PYSEC-2026-2280) | Moderate | 1.1.0 | Open | Dynamic HTTPEndpoint dispatch. Atlas uses function routes. Keep method allowlist. |
| starlette 0.50.0 | direct | [PYSEC-2026-2281](https://osv.dev/vulnerability/PYSEC-2026-2281) | High | 1.1.0 | Open | Windows static paths. Linux runtime and asset allowlist. Do not serve public Windows assets. |
| starlette 0.50.0 | direct | [PYSEC-2026-248](https://osv.dev/vulnerability/PYSEC-2026-248) | Low | 1.3.0 | Open | Malformed request URL. No URL-derived authorization. Normalize at trusted ingress. |
| starlette 0.50.0 | direct | [PYSEC-2026-249](https://osv.dev/vulnerability/PYSEC-2026-249) | High | 1.3.1 | Open | URL-encoded form exhaustion. Reject non-multipart uploads before parsing. Other POST handlers use JSON. |
| transformers 4.57.6 | indirect | [CVE-2026-145808](https://osv.dev/vulnerability/CVE-2026-145808) | High | 5.25.0 | Open | Model pin bypass in serving API. No Transformers serving API. Keep local model allowlist. |
| transformers 4.57.6 | indirect | [PYSEC-2025-217](https://osv.dev/vulnerability/PYSEC-2025-217) | High 7.8 | Unlisted | Open | X-CLIP checkpoint converter absent from workflow. Never convert user models. |
| transformers 4.57.6 | indirect | [PYSEC-2026-2288](https://osv.dev/vulnerability/PYSEC-2026-2288) | Moderate | 5.0.0 | Open | Trainer RNG checkpoint loading. No training or resume. Accept no external checkpoints. |
| transformers 4.57.6 | indirect | [PYSEC-2026-2289](https://osv.dev/vulnerability/PYSEC-2026-2289) | High | 5.3.0 | Open | Attention configuration. Operator-only configuration and pinned model paths. Reject user model directories. |
| transformers 4.57.6 | indirect | [PYSEC-2026-2290](https://osv.dev/vulnerability/PYSEC-2026-2290) | High | 5.5.0 | Open | LightGlue loader. MiniLM only. Never import untrusted weights. |
| transformers 4.57.6 | indirect | [PYSEC-2026-3929](https://osv.dev/vulnerability/PYSEC-2026-3929) | High | 5.10.0 | Open | save_pretrained path traversal. No model export. Keep cache read-only. |
| transformers 4.57.6 | indirect | [PYSEC-2026-4174](https://osv.dev/vulnerability/PYSEC-2026-4174) | High | Unlisted | Open | Custom generation code download. Offline inference and safetensors only. Avoid remote repos. |

### Compatibility and deployment decisions

* Chroma requires a separately tested client/server transition including
  collection format, ownership filters, authentication and restored volumes.
  Its advisory matches are for the Python distribution. Affected v2 and
  RBAC features have not been verified on the separate 0.5.3 service.
  Never expose the service or treat network privacy as remediation.
* LangChain core, splitters and LangSmith have coupled version constraints.
  Moving major lines requires frozen chunk, retrieval and grounding comparisons.
  Existing code calls the recursive text splitter only.
* orjson and Pillow need compatible upstream fixes and tests covering
  vector serialization, OCR and image processing. Treat transitive use as
  unresolved. Do not accept arbitrary object graphs or model configuration.
* Sentence Transformers and Transformers require a coordinated model-stack
  migration. Check offline loading, embedding dimensions, reranker outputs,
  local-only settings and fingerprints. No remote execution was enabled.
* Starlette 1.x requires a framework compatibility review of middleware,
  forms, static routing, exception handling, Pydantic and authentication.
  The current ingress checks mitigate specific paths only. Revalidate PDF
  extraction, page limits and error handling after parser changes.
* setuptools changes can break legacy package metadata and build hooks.
  Do not perform package installation in the serving process.

### Original host environment

The following compact register includes host overlaps. Each entry lists
the ID, rating and first reported fixed release or a dash. Same-package
runtime controls above apply where relevant. Host-only versions were not
shipped in the image. All original host findings remain open on that host.
Use an isolated rebuilt environment, avoid untrusted fixtures and check
dependency resolution and the complete regression suite before replacing
it. Test tooling is development-only. Tool entries are packaging/build
risks, distinct from request handlers.

**aiohttp 3.14.0 (indirect)**. Async network clients. Review parsers and proxy handling.

- [PYSEC-2026-2107](https://osv.dev/vulnerability/PYSEC-2026-2107) / Moderate / 3.14.1
- [PYSEC-2026-2108](https://osv.dev/vulnerability/PYSEC-2026-2108) / Moderate / 3.14.1
- [PYSEC-2026-2109](https://osv.dev/vulnerability/PYSEC-2026-2109) / Moderate / 3.14.1
- [PYSEC-2026-2110](https://osv.dev/vulnerability/PYSEC-2026-2110) / Moderate / 3.14.1
- [PYSEC-2026-2111](https://osv.dev/vulnerability/PYSEC-2026-2111) / Moderate / 3.14.1
- [PYSEC-2026-2112](https://osv.dev/vulnerability/PYSEC-2026-2112) / Low / 3.14.1
- [PYSEC-2026-2113](https://osv.dev/vulnerability/PYSEC-2026-2113) / Low / 3.14.1
- [PYSEC-2026-237](https://osv.dev/vulnerability/PYSEC-2026-237) / Low / 3.14.1
- [PYSEC-2026-3545](https://osv.dev/vulnerability/PYSEC-2026-3545) / High / 3.14.3
- [PYSEC-2026-3546](https://osv.dev/vulnerability/PYSEC-2026-3546) / Moderate / 3.14.2
- [PYSEC-2026-3547](https://osv.dev/vulnerability/PYSEC-2026-3547) / Moderate / 3.14.2
- [PYSEC-2026-4365](https://osv.dev/vulnerability/PYSEC-2026-4365) / Moderate / 3.14.4
- [PYSEC-2026-4366](https://osv.dev/vulnerability/PYSEC-2026-4366) / High / 3.14.4
- [PYSEC-2026-4367](https://osv.dev/vulnerability/PYSEC-2026-4367) / Moderate / 3.14.4
- [PYSEC-2026-4368](https://osv.dev/vulnerability/PYSEC-2026-4368) / High / 3.14.4
- [PYSEC-2026-4369](https://osv.dev/vulnerability/PYSEC-2026-4369) / Moderate / 3.14.4
- [PYSEC-2026-4370](https://osv.dev/vulnerability/PYSEC-2026-4370) / Low / 3.14.4
- [PYSEC-2026-4371](https://osv.dev/vulnerability/PYSEC-2026-4371) / Moderate / 3.14.4
- [PYSEC-2026-4389](https://osv.dev/vulnerability/PYSEC-2026-4389) / High / 3.14.4
- [PYSEC-2026-4391](https://osv.dev/vulnerability/PYSEC-2026-4391) / High / 3.14.4
- [PYSEC-2026-4392](https://osv.dev/vulnerability/PYSEC-2026-4392) / Moderate / 3.14.4
- [PYSEC-2026-4393](https://osv.dev/vulnerability/PYSEC-2026-4393) / High / 3.14.4
- [PYSEC-2026-4394](https://osv.dev/vulnerability/PYSEC-2026-4394) / High / 3.14.4
- [PYSEC-2026-4395](https://osv.dev/vulnerability/PYSEC-2026-4395) / High / 3.14.4
- [PYSEC-2026-4397](https://osv.dev/vulnerability/PYSEC-2026-4397) / High / 3.14.4
- [PYSEC-2026-4398](https://osv.dev/vulnerability/PYSEC-2026-4398) / High / 3.14.4
- [PYSEC-2026-4399](https://osv.dev/vulnerability/PYSEC-2026-4399) / High / 3.14.4
- [PYSEC-2026-4400](https://osv.dev/vulnerability/PYSEC-2026-4400) / High / 3.14.4

**anyio 4.13.0 (indirect)**. ASGI cancellation and threading. Verify middleware deadlines.

- [PYSEC-2026-4024](https://osv.dev/vulnerability/PYSEC-2026-4024) / Moderate / 4.14.2
- [PYSEC-2026-4025](https://osv.dev/vulnerability/PYSEC-2026-4025) / Critical / 4.14.2

**certifi 2026.5.20 (indirect)**. TLS roots. Refresh and verify outbound trust.

- [PYSEC-2026-4320](https://osv.dev/vulnerability/PYSEC-2026-4320) / Critical / 2026.10.18

**chromadb 0.5.3 (direct)**. See runtime controls and compatibility notes above.

- [PYSEC-2026-3813](https://osv.dev/vulnerability/PYSEC-2026-3813) / High / -
- [PYSEC-2026-3814](https://osv.dev/vulnerability/PYSEC-2026-3814) / Critical / -
- [PYSEC-2026-3815](https://osv.dev/vulnerability/PYSEC-2026-3815) / High / -

**cryptography 48.0.0 (indirect)**. TLS and PDF crypto. Check binary and certificate compatibility.

- [GHSA-537c-gmf6-5ccf](https://osv.dev/vulnerability/GHSA-537c-gmf6-5ccf) / High / 48.0.1
- [PYSEC-2026-3552](https://osv.dev/vulnerability/PYSEC-2026-3552) / High / 50.0.0
- [PYSEC-2026-3553](https://osv.dev/vulnerability/PYSEC-2026-3553) / High / 49.0.0
- [PYSEC-2026-3554](https://osv.dev/vulnerability/PYSEC-2026-3554) / Moderate / 49.0.0

**dnspython 2.8.0 (indirect)**. Resolver input. Limit external lookups.

- [CVE-2026-114605](https://osv.dev/vulnerability/CVE-2026-114605) / High / 2.9.0
- [CVE-2026-128089](https://osv.dev/vulnerability/CVE-2026-128089) / High / 2.9.2

**filelock 3.29.1 (indirect)**. Local filesystem locks. Use private cache directories.

- [CVE-2026-112907](https://osv.dev/vulnerability/CVE-2026-112907) / Low / 4.2.1
- [CVE-2026-112909](https://osv.dev/vulnerability/CVE-2026-112909) / Moderate / 4.2.1
- [CVE-2026-112910](https://osv.dev/vulnerability/CVE-2026-112910) / Moderate / 4.2.1
- [CVE-2026-112913](https://osv.dev/vulnerability/CVE-2026-112913) / Low / 4.2.1
- [CVE-2026-112915](https://osv.dev/vulnerability/CVE-2026-112915) / Moderate / 4.2.1
- [CVE-2026-112935](https://osv.dev/vulnerability/CVE-2026-112935) / Moderate / 4.2.1
- [CVE-2026-112936](https://osv.dev/vulnerability/CVE-2026-112936) / Moderate / 4.0.9
- [CVE-2026-112939](https://osv.dev/vulnerability/CVE-2026-112939) / Moderate / 4.2.1
- [CVE-2026-112940](https://osv.dev/vulnerability/CVE-2026-112940) / High / 4.2.1
- [CVE-2026-144333](https://osv.dev/vulnerability/CVE-2026-144333) / Low / 4.3.0
- [CVE-2026-144334](https://osv.dev/vulnerability/CVE-2026-144334) / Moderate / 4.3.0
- [CVE-2026-144335](https://osv.dev/vulnerability/CVE-2026-144335) / Moderate / 4.3.0
- [CVE-2026-144336](https://osv.dev/vulnerability/CVE-2026-144336) / Low / 4.3.0
- [CVE-2026-144338](https://osv.dev/vulnerability/CVE-2026-144338) / Low / 4.3.0
- [CVE-2026-144339](https://osv.dev/vulnerability/CVE-2026-144339) / Low / 4.3.0
- [CVE-2026-144340](https://osv.dev/vulnerability/CVE-2026-144340) / Moderate / 4.3.0
- [CVE-2026-144342](https://osv.dev/vulnerability/CVE-2026-144342) / Low / 4.3.0
- [CVE-2026-144352](https://osv.dev/vulnerability/CVE-2026-144352) / Low / 4.3.0
- [CVE-2026-144353](https://osv.dev/vulnerability/CVE-2026-144353) / Low / 4.3.0
- [CVE-2026-144381](https://osv.dev/vulnerability/CVE-2026-144381) / Low / 4.3.0
- [CVE-2026-144382](https://osv.dev/vulnerability/CVE-2026-144382) / Low / 4.3.0
- [CVE-2026-144383](https://osv.dev/vulnerability/CVE-2026-144383) / Low / 4.3.0
- [CVE-2026-144384](https://osv.dev/vulnerability/CVE-2026-144384) / Low / 4.3.0
- [CVE-2026-144385](https://osv.dev/vulnerability/CVE-2026-144385) / Low / 4.3.0
- [CVE-2026-144386](https://osv.dev/vulnerability/CVE-2026-144386) / Low / 4.3.0
- [CVE-2026-144387](https://osv.dev/vulnerability/CVE-2026-144387) / Low / 4.3.0
- [CVE-2026-144388](https://osv.dev/vulnerability/CVE-2026-144388) / Low / 4.3.0
- [CVE-2026-144389](https://osv.dev/vulnerability/CVE-2026-144389) / Low / 4.3.0
- [CVE-2026-144391](https://osv.dev/vulnerability/CVE-2026-144391) / Low / 4.3.0
- [CVE-2026-144392](https://osv.dev/vulnerability/CVE-2026-144392) / Low / 4.3.0
- [CVE-2026-144393](https://osv.dev/vulnerability/CVE-2026-144393) / Low / 4.3.0
- [CVE-2026-144394](https://osv.dev/vulnerability/CVE-2026-144394) / Low / 4.3.0
- [CVE-2026-144395](https://osv.dev/vulnerability/CVE-2026-144395) / Moderate / 4.3.0
- [CVE-2026-144403](https://osv.dev/vulnerability/CVE-2026-144403) / Low / 4.3.0
- [CVE-2026-144404](https://osv.dev/vulnerability/CVE-2026-144404) / Low / 4.3.0
- [CVE-2026-144405](https://osv.dev/vulnerability/CVE-2026-144405) / Low / 4.2.12

**fsspec 2026.4.0 (indirect)**. File adapters. Restrict paths and remote schemes.

- [PYSEC-2026-4217](https://osv.dev/vulnerability/PYSEC-2026-4217) / High / 2026.6.0

**langchain-core 0.2.43 (indirect)**. See runtime controls and compatibility notes above.

- [PYSEC-2026-1518](https://osv.dev/vulnerability/PYSEC-2026-1518) / High / 0.3.80
- [PYSEC-2026-2193](https://osv.dev/vulnerability/PYSEC-2026-2193) / High / 1.2.22
- [PYSEC-2026-2562](https://osv.dev/vulnerability/PYSEC-2026-2562) / Low / 1.2.11
- [PYSEC-2026-2563](https://osv.dev/vulnerability/PYSEC-2026-2563) / Moderate / 0.3.84
- [PYSEC-2026-2564](https://osv.dev/vulnerability/PYSEC-2026-2564) / High / 0.3.85
- [PYSEC-2026-373](https://osv.dev/vulnerability/PYSEC-2026-373) / Critical / 0.3.81

**langchain-text-splitters 0.2.2 (direct)**. See runtime controls and compatibility notes above.

- [PYSEC-2026-1520](https://osv.dev/vulnerability/PYSEC-2026-1520) / High / 0.3.9
- [PYSEC-2026-77](https://osv.dev/vulnerability/PYSEC-2026-77) / Moderate / 1.1.2

**langsmith 0.1.147 (indirect)**. See runtime controls and compatibility notes above.

- [CVE-2026-59152](https://osv.dev/vulnerability/CVE-2026-59152) / High / 0.8.18
- [PYSEC-2026-2555](https://osv.dev/vulnerability/PYSEC-2026-2555) / High / 0.8.0
- [PYSEC-2026-2582](https://osv.dev/vulnerability/PYSEC-2026-2582) / High / 0.8.0
- [PYSEC-2026-2583](https://osv.dev/vulnerability/PYSEC-2026-2583) / Moderate / 0.7.31

**multidict 6.7.1 (indirect)**. HTTP headers. Update with aiohttp.

- [PYSEC-2026-4244](https://osv.dev/vulnerability/PYSEC-2026-4244) / Moderate / 6.9.1

**oauthlib 3.3.1 (indirect)**. OAuth client parsing. No Atlas OAuth login.

- [CVE-2026-49272](https://osv.dev/vulnerability/CVE-2026-49272) / High / 4.0.1
- [PYSEC-2026-4114](https://osv.dev/vulnerability/PYSEC-2026-4114) / Moderate / 4.0.0

**opentelemetry-api 1.42.1 (indirect)**. Instrumentation. Keep external export disabled.

- [CVE-2026-114603](https://osv.dev/vulnerability/CVE-2026-114603) / Moderate / 1.45.1
- [CVE-2026-126360](https://osv.dev/vulnerability/CVE-2026-126360) / Moderate / 1.45.2

**orjson 3.11.9 (indirect)**. See runtime controls and compatibility notes above.

- [PYSEC-2026-4403](https://osv.dev/vulnerability/PYSEC-2026-4403) / High / -
- [PYSEC-2026-4405](https://osv.dev/vulnerability/PYSEC-2026-4405) / Moderate / -
- [PYSEC-2026-4406](https://osv.dev/vulnerability/PYSEC-2026-4406) / Critical / -

**pdfminer-six 20231228 (indirect)**. See runtime controls and compatibility notes above.

- [PYSEC-2026-1761](https://osv.dev/vulnerability/PYSEC-2026-1761) / High / 20251230
- [PYSEC-2026-1762](https://osv.dev/vulnerability/PYSEC-2026-1762) / High / 20251107

**pillow 12.2.0 (direct)**. Image processing. Use patched host target and pixel limits.

- [CVE-2026-112390](https://osv.dev/vulnerability/CVE-2026-112390) / High / 13.0.0
- [CVE-2026-112391](https://osv.dev/vulnerability/CVE-2026-112391) / Moderate / 13.0.0
- [CVE-2026-112393](https://osv.dev/vulnerability/CVE-2026-112393) / Critical / 13.0.0
- [CVE-2026-112395](https://osv.dev/vulnerability/CVE-2026-112395) / Moderate / 13.0.0
- [CVE-2026-112399](https://osv.dev/vulnerability/CVE-2026-112399) / High / 13.0.0
- [CVE-2026-112400](https://osv.dev/vulnerability/CVE-2026-112400) / High / 13.0.0
- [CVE-2026-112401](https://osv.dev/vulnerability/CVE-2026-112401) / Moderate / 13.0.0
- [CVE-2026-112404](https://osv.dev/vulnerability/CVE-2026-112404) / High / 13.0.0
- [CVE-2026-112406](https://osv.dev/vulnerability/CVE-2026-112406) / High / 13.0.0
- [CVE-2026-112891](https://osv.dev/vulnerability/CVE-2026-112891) / Moderate / 13.0.0
- [CVE-2026-112892](https://osv.dev/vulnerability/CVE-2026-112892) / High / 13.0.0
- [CVE-2026-112893](https://osv.dev/vulnerability/CVE-2026-112893) / High / 13.0.0
- [CVE-2026-112894](https://osv.dev/vulnerability/CVE-2026-112894) / High / 13.0.0
- [CVE-2026-112895](https://osv.dev/vulnerability/CVE-2026-112895) / High / 13.0.0
- [CVE-2026-112897](https://osv.dev/vulnerability/CVE-2026-112897) / High / 13.0.0
- [CVE-2026-112899](https://osv.dev/vulnerability/CVE-2026-112899) / Moderate / 13.0.0
- [CVE-2026-112900](https://osv.dev/vulnerability/CVE-2026-112900) / Critical / 13.0.0
- [CVE-2026-128066](https://osv.dev/vulnerability/CVE-2026-128066) / Moderate / 13.0.0
- [CVE-2026-128067](https://osv.dev/vulnerability/CVE-2026-128067) / High / 13.0.0
- [CVE-2026-137940](https://osv.dev/vulnerability/GHSA-rr9w-vmjp-9cg9) / Moderate / -
- [CVE-2026-96638](https://osv.dev/vulnerability/CVE-2026-96638) / Moderate / 13.0.0
- [CVE-2026-96640](https://osv.dev/vulnerability/CVE-2026-96640) / High / 13.0.0
- [CVE-2026-96778](https://osv.dev/vulnerability/CVE-2026-96778) / High / 13.0.0
- [GHSA-78g4-xqwv-q3g8](https://osv.dev/vulnerability/GHSA-78g4-xqwv-q3g8) / High / 13.0.0
- [PYSEC-2026-2253](https://osv.dev/vulnerability/PYSEC-2026-2253) / High / 12.3.0
- [PYSEC-2026-2254](https://osv.dev/vulnerability/PYSEC-2026-2254) / High / 12.3.0
- [PYSEC-2026-2255](https://osv.dev/vulnerability/PYSEC-2026-2255) / High / 12.3.0
- [PYSEC-2026-2256](https://osv.dev/vulnerability/PYSEC-2026-2256) / High / 12.3.0
- [PYSEC-2026-2257](https://osv.dev/vulnerability/PYSEC-2026-2257) / Moderate / 12.3.0
- [PYSEC-2026-3451](https://osv.dev/vulnerability/PYSEC-2026-3451) / High / 12.3.0
- [PYSEC-2026-3452](https://osv.dev/vulnerability/PYSEC-2026-3452) / Moderate / 12.3.0
- [PYSEC-2026-3453](https://osv.dev/vulnerability/PYSEC-2026-3453) / High / 12.3.0
- [PYSEC-2026-3454](https://osv.dev/vulnerability/PYSEC-2026-3454) / High / 12.3.0
- [PYSEC-2026-3493](https://osv.dev/vulnerability/PYSEC-2026-3493) / High / 12.3.0
- [PYSEC-2026-3494](https://osv.dev/vulnerability/PYSEC-2026-3494) / Moderate / 12.3.0
- [PYSEC-2026-3495](https://osv.dev/vulnerability/PYSEC-2026-3495) / High / 12.3.0
- [PYSEC-2026-3496](https://osv.dev/vulnerability/PYSEC-2026-3496) / High / 12.3.0
- [PYSEC-2026-4326](https://osv.dev/vulnerability/PYSEC-2026-4326) / High / 13.0.0
- [PYSEC-2026-4327](https://osv.dev/vulnerability/PYSEC-2026-4327) / Moderate / 13.0.0
- [PYSEC-2026-4328](https://osv.dev/vulnerability/PYSEC-2026-4328) / Moderate / 13.0.0
- [PYSEC-2026-4329](https://osv.dev/vulnerability/PYSEC-2026-4329) / High / 13.0.0
- [PYSEC-2026-4330](https://osv.dev/vulnerability/PYSEC-2026-4330) / Critical / 13.0.0
- [PYSEC-2026-4331](https://osv.dev/vulnerability/PYSEC-2026-4331) / High / 13.0.0
- [PYSEC-2026-4332](https://osv.dev/vulnerability/PYSEC-2026-4332) / Critical / 13.0.0
- [PYSEC-2026-4333](https://osv.dev/vulnerability/PYSEC-2026-4333) / High / 13.0.0
- [PYSEC-2026-4334](https://osv.dev/vulnerability/PYSEC-2026-4334) / High / 13.0.0
- [PYSEC-2026-4335](https://osv.dev/vulnerability/PYSEC-2026-4335) / Moderate / 13.0.0
- [PYSEC-2026-4336](https://osv.dev/vulnerability/PYSEC-2026-4336) / Moderate / 13.0.0
- [PYSEC-2026-4337](https://osv.dev/vulnerability/PYSEC-2026-4337) / Moderate / 13.0.0
- [PYSEC-2026-4338](https://osv.dev/vulnerability/PYSEC-2026-4338) / High / 13.0.0
- [PYSEC-2026-4339](https://osv.dev/vulnerability/PYSEC-2026-4339) / Critical / 13.0.0
- [PYSEC-2026-4340](https://osv.dev/vulnerability/PYSEC-2026-4340) / Moderate / 13.0.0
- [PYSEC-2026-4341](https://osv.dev/vulnerability/PYSEC-2026-4341) / High / 13.0.0
- [PYSEC-2026-4342](https://osv.dev/vulnerability/PYSEC-2026-4342) / High / 13.0.0
- [PYSEC-2026-4343](https://osv.dev/vulnerability/PYSEC-2026-4343) / High / 13.0.0
- [PYSEC-2026-4363](https://osv.dev/vulnerability/PYSEC-2026-4363) / High / 13.0.0

**pip 26.1.2 (tool)**. Installation only. Restrict indexes and wheels.

- [PYSEC-2026-3721](https://osv.dev/vulnerability/PYSEC-2026-3721) / Moderate / 26.2.0

**pytest 8.2.0 (dev)**. Local test collection. Trusted repositories only.

- [PYSEC-2026-1845](https://osv.dev/vulnerability/PYSEC-2026-1845) / Moderate / 9.0.3

**python-dotenv 1.0.1 (direct)**. Configuration parsing. Only trusted configuration.

- [PYSEC-2026-2270](https://osv.dev/vulnerability/PYSEC-2026-2270) / Moderate / 1.2.2

**python-multipart 0.0.9 (direct)**. Upload parsing. Use patched runtime version.

- [PYSEC-2026-1851](https://osv.dev/vulnerability/PYSEC-2026-1851) / High / 0.0.18
- [PYSEC-2026-1852](https://osv.dev/vulnerability/PYSEC-2026-1852) / High / 0.0.22
- [PYSEC-2026-3036](https://osv.dev/vulnerability/PYSEC-2026-3036) / High / 0.0.30
- [PYSEC-2026-3037](https://osv.dev/vulnerability/PYSEC-2026-3037) / Low / 0.0.30
- [PYSEC-2026-3038](https://osv.dev/vulnerability/PYSEC-2026-3038) / Moderate / 0.0.26
- [PYSEC-2026-3039](https://osv.dev/vulnerability/PYSEC-2026-3039) / High / 0.0.27
- [PYSEC-2026-3040](https://osv.dev/vulnerability/PYSEC-2026-3040) / Low / 0.0.31

**sentence-transformers 3.0.1 (direct)**. See runtime controls and compatibility notes above.

- [PYSEC-2026-4164](https://osv.dev/vulnerability/PYSEC-2026-4164) / Critical / 5.6.0

**setuptools 81.0.0 (tool)**. See runtime controls and compatibility notes above.

- [GHSA-xmj3-9gf7-h52w](https://osv.dev/vulnerability/GHSA-xmj3-9gf7-h52w) / Low / 84.1.0
- [PYSEC-2026-3447](https://osv.dev/vulnerability/PYSEC-2026-3447) / Moderate / 83.0.0

**starlette 0.37.2 (direct)**. See runtime controls and compatibility notes above.

- [PYSEC-2026-161](https://osv.dev/vulnerability/PYSEC-2026-161) / Moderate / 1.0.1
- [PYSEC-2026-1941](https://osv.dev/vulnerability/PYSEC-2026-1941) / Moderate / 0.47.2
- [PYSEC-2026-1943](https://osv.dev/vulnerability/PYSEC-2026-1943) / High / 0.40.0
- [PYSEC-2026-2280](https://osv.dev/vulnerability/PYSEC-2026-2280) / Moderate / 1.1.0
- [PYSEC-2026-2281](https://osv.dev/vulnerability/PYSEC-2026-2281) / High / 1.1.0
- [PYSEC-2026-248](https://osv.dev/vulnerability/PYSEC-2026-248) / Low / 1.3.0
- [PYSEC-2026-249](https://osv.dev/vulnerability/PYSEC-2026-249) / High / 1.3.1

**torch 2.12.0 (indirect)**. Model deserialization. Only approved safetensors.

- [PYSEC-2025-194](https://osv.dev/vulnerability/PYSEC-2025-194) / Low / 2.13.0

**transformers 4.57.6 (indirect)**. See runtime controls and compatibility notes above.

- [CVE-2026-145808](https://osv.dev/vulnerability/CVE-2026-145808) / High / 5.25.0
- [PYSEC-2025-217](https://osv.dev/vulnerability/PYSEC-2025-217) / High 7.8 / -
- [PYSEC-2026-2288](https://osv.dev/vulnerability/PYSEC-2026-2288) / Moderate / 5.0.0
- [PYSEC-2026-2289](https://osv.dev/vulnerability/PYSEC-2026-2289) / High / 5.3.0
- [PYSEC-2026-2290](https://osv.dev/vulnerability/PYSEC-2026-2290) / High / 5.5.0
- [PYSEC-2026-3929](https://osv.dev/vulnerability/PYSEC-2026-3929) / High / 5.10.0
- [PYSEC-2026-4174](https://osv.dev/vulnerability/PYSEC-2026-4174) / High / -

**ujson 5.12.1 (indirect)**. Optional JSON codec. Avoid untrusted payloads.

- [CVE-2026-145573](https://osv.dev/vulnerability/CVE-2026-145573) / Low / 6.0.0
- [PYSEC-2026-2294](https://osv.dev/vulnerability/PYSEC-2026-2294) / Moderate / 5.13.0

**urllib3 2.7.0 (indirect)**. HTTP client. Restrict destinations and test redirects.

- [PYSEC-2026-4175](https://osv.dev/vulnerability/PYSEC-2026-4175) / High / 2.8.0
- [PYSEC-2026-4176](https://osv.dev/vulnerability/PYSEC-2026-4176) / Moderate / 2.8.0
- [PYSEC-2026-4177](https://osv.dev/vulnerability/PYSEC-2026-4177) / High / 2.8.0

## Final image verification

The final local application index and image ID are both
`sha256:dbd552061181da2eddc0a3d056c6d9b4bd846ff343832ba6a12562bc0a0be41e`.
The Linux manifest uses configuration
`sha256:747a57aa5f9244c71746de5f8254b5c6e7b99de42770e6b4bee72bb5cb96d797`.
Engine size was 2,484,647,928 bytes. Cached rebuild with dependency
acquisition during patching. No final clean-room or air-gapped build.
The earlier no-cache build measured the earlier candidate only.

Compared 97 bundled source, script and frontend files with the workspace
after line-ending normalization. Only identity and uploads volumes mounted
in the application workload. Offline UID 999, CPU-only torch, 384-dimensional
MiniLM, Tesseract 5.5.0, pip check and optional read-only local reranker
prediction passed. The model cache contained no Python files.

A local offline layer scan inspected 15 layers and 38,432 file entries.
Seven pattern matches were in libraries, including a PEM-shaped object
embedded in the packaged GnuTLS binary. Package verification did not flag
the binary as modified. No Atlas credential or operator key was identified.
Pattern checks cannot guarantee absence. No private image upload.

Instead of authenticated Scout, compared installed dpkg source versions
locally with the [Debian tracker](https://security-tracker.debian.org/tracker/data/json)
using trixie release status and dpkg version comparison. Across 112 source
packages, 352 open and four undetermined matches remained. Urgencies were
264 not yet assigned, 90 unimportant and two low (cairo and openjpeg2).
This is advisory matching, not exploit assessment or a complete container
scan. Sidecar images and non-dpkg components require separate review.

The host suite passed 859 tests at 91.20% coverage. Pinned mypy 1.10.0
crashed on Windows in Transformers SAM HQ. The same checker passed on the
final Linux Python 3.11 image using temporary lint tools and the repository
configuration, all 67 application files. Ruff, dependency checks and Node
22.24 lint, typecheck, eight Vitest cases, build, four mocked Playwright
workflows and npm audit passed.

A real Chroma HttpClient connected to a silent isolated TCP listener and
failed closed in 20.003 seconds. Linux renderer timeout reaped its sleeping
child. AnyIO cancellation kept the admission lease through thread completion.
An isolated 20-request occupancy check rejected request 21. This does not
guarantee cleanup after forced task termination or process death.

Docker exhausted its automatic network pool during the first restore attempt.
A new HTTPS rehearsal used explicit non-overlapping private subnets with no
changes to historical networks or data. Backup 0.813 s, restore 0.922 s,
startup and checks 23.312 s. Verified role and tenant separation, old session
invalidation, restored citations and quota rejection and three telemetry
events. Separate checks rejected checksum tampering, invalid names, busy
sources and existing destinations.

### Final ten-minute workload

The exact image above ran on Docker Desktop with three app CPUs, 2800 MiB
and OMP/MKL set to two. Same synthetic mix and tenants, four clients at
4.00 requests/s for 600.0 s after warmup. All 2400 requests succeeded,
zero controlled rejections, unexpected failures, observed drops or restarts.
The two tenants had different voltage answers and each reported 902 events
including warmup, 450 hits and 151 misses. The harness checked both expected
and forbidden answers on positive queries. P50/P95/P99/max were
39.998/110.328/141.503/1445.801 ms. CPU delta 28.991 seconds. Cgroup bytes
initial/peak/final were 1010728960/1018179584/951611392 sampled every 30 s
and at completion. Other host checks overlapped. P95 rose versus 96.274 ms
on the earlier CPU candidate. This is neither a saturation test nor a
generation or OCR soak.

### Repeated performance checks

Used ab8a469 application source mounted on a separate fresh control stack
with identical final dependencies. The control's old API lacked /ready so
the new health probe reported unhealthy. Its old /health and authenticated
workflows worked. The candidate used its own bundled code. Both used
telemetry. Five paired alternating-client rounds with warmup and fresh
tenants yielded the following medians of round percentiles in milliseconds.

| Path | Total per side | Control P50 / P95 | Final P50 / P95 |
|---|---:|---:|---:|
| Hit | 200 | 10.591 / 11.355 | 8.005 / 9.077 |
| Miss | 120 | 23.127 / 25.175 | 20.959 / 23.950 |
| CSV | 50 | 24.866 / 27.249 | 23.184 / 26.581 |
| Analytics | 100 | 4.854 / 5.405 | 5.352 / 6.098 |

The first separate attempt reconciled only 90/93 expected events. A
read-only check found nine list records for twelve successful lists.
Cause unconfirmed. Five subsequent rounds each reconciled 93/93 and
passed the canary checks. Telemetry is best effort. One candidate CSV
round reached 201.129 ms P95. The earlier miss and upload tail regressions
were not consistent across rounds. Analytics remained slower, with a
larger existing event history on the candidate after the soak.

Four offline processes ran baseline, candidate, candidate, baseline under
the same host libraries and thread limits. Three final passes per process
gave six runs of 13 reranked retrieval cases per side. Median run P50/P95
was 103.174/124.817 ms on baseline and 106.541/115.402 ms on candidate.
The historical 42.550 ms median was not typical even on baseline.
Per-run P95 reached 318.47 and 276.84 ms respectively. Repeated runs
included cold and warm model states. Scheduling, storage contention and
admission overhead were not independently isolated. No basis for changing
ranking defaults. All 20 development/final summaries matched on dataset
fingerprints, configuration and non-timing metrics. Archives stayed temporary.

### Live post-soak checks

The integrated browser test passed with 13 owner events, zero drops and
one observed TinyLlama generation. Three additional fresh synthetic accounts
each uploaded a scanned PDF and requested a local answer. End-to-end upload
times were 976, 911 and 983 ms. Generation requests took 299, 279 and
294 ms. No quality conclusion follows from these smoke checks.

Redis outage readiness plus query took 3.042 s, degraded with correct
uncached HTTP 200. Chroma interruption returned 503 in 2.021 s for the
combined check. Both recovered. Interrupted upload, invalid PDF, session
continuity across app restart, query/delete overlap and post-delete absence
passed. A crash can still leave partial vector batches despite best-effort
cleanup. No historical migration or external network deployment was tested.
