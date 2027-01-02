# Atlas v1.0.0-beta.1 proposal

Unpublished. No tag, Docker registry publication or public hosting. The
supported demonstration is an isolated, single-worker Linux container stack
with synthetic data and a trusted operator. The [quick start](../README.md#quick-start)
uses Docker Desktop. The [runbook](operations.md) covers local TLS, backup,
restore and operator provisioning. The [demo](demo.md) takes about four
minutes after setup.

## Release notes

- Recognize two additional complete question forms for price and voltage.
  Advance the retrieval fingerprint so answers from the old grammar are
  not reused. Existing vectors and original documents need no migration.
- Allow up to 200 ms for the serialized telemetry writer instead of 50 ms.
  Preserve bounded failure, per-tenant gap reporting and fair eviction.
- Add a [versioned synthetic study](field-study.md), an [ungraded review
  worksheet](review.md), [architecture diagrams](architecture/atlas.md)
  and [interview exercises](interview.md). No frontend redesign.
- Preserve account roles, document ownership checks, server-side model
  policy, daily usage reservations, CPU model and default search settings.

The release remains beta because the frozen final set exposed poor recall
of answerable facts, particularly multi-attribute and conflict cases.
The system is useful for explaining the difference between retrieval,
evidence selection and generation. It is not a general-purpose factual
assistant. Do not treat the sample as a real-world accuracy estimate.

## Reproducibility record

The published baseline was c4feddf on main. Its
[CI run](https://github.com/harshkumary07-cmd/Multi-Tenant-AI-Platform/actions/runs/53187556412)
passed. The proposed changes have not run remotely. The initial local
baseline passed 859 tests at 91.25% coverage. Historical 91.20% coverage
was a separate run.

A separate local clone of c4feddf received the explicit candidate code
and tests. No private source documents, host .env, development database
or frontend build were required by the image. BuildKit reused package and
base caches, ran Linux dependency installation, fetched the pinned MiniLM
snapshot and checked offline encoding. The clean-copy build measured
2,484,694,741 bytes and the first isolated stack took 22.994 seconds to
become ready. The final cached rebuild included the clarified model probe
and release project allowlist. Its image ID was
`sha256:4395ad52addef95647b949c287bb2ad84237d7a7d45c58d70337d35fed6dae8a`
and engine size was 2,484,694,843 bytes. Compared to 11,020,125,022 bytes
for the historical GPU-heavy image, this is about 77.45% smaller.
The optimization was introduced in Milestone 09.

The clean-copy host suite reused the development virtual environment and
isolated security patch targets. This is not a new Windows Python install.
The Linux image installed its own dependencies. Neither air-gapped nor
empty-cache reconstruction was tested. Host evaluations used existing
approved model snapshots and English Tesseract. The Docker engine had
exhausted automatic network allocation. Fresh checked private subnets
were supplied in temporary Compose overrides. The HTTPS test used the
release image tag in both the service and offline snapshot helper.

| Local gate | Evidence |
|---|---|
| Full backend | 867 passed, 0 failed or skipped, 91.28% coverage |
| Python checks | Ruff, pip check and pinned Linux mypy on 67 files passed |
| Frontend | Node 22.24, npm ci, lint, strict typecheck, 8 unit tests, Vite build and 4 mocked Playwright tests passed |
| npm audit | Zero reported findings |
| Historical offline regression | 20/20 matching non-timing summaries including fingerprints and configuration |
| New study | 44/44 development and 17/44 final complete positive answers, 17/17 final negative abstentions |
| Real HTTPS recovery | Backup 0.562 s, restore 0.594 s, start and checks 18.031 s |

The restore used fresh synthetic identities and a new destination. It
verified HTTPS certificate trust, owner and viewer rights, second-tenant
isolation, three retained owner events, retrieval and citations, denial
of a quota-exhausted request, and invalidation of the old session.

### Telemetry incident

There is no asynchronous queue. Event writing runs after the response
inside the request lifecycle. A client can race that write. In an isolated
real SQLite store, preloading 89 events and pausing one writer for 95 ms
while three others waited reproduced 90 retained records and three counted
drops at the old 50 ms threshold. The 200 ms threshold retained 93/93
with no drops under the same experiment. A longer stall still triggers
the bounded drop path in the regression test. This shows a sufficient
mechanism, not proof of what happened in the original run. No original
lock-duration trace exists. Larger waits hold admission capacity longer.
A forced process exit can still lose an unflushed event.

### Security and dependency decision

The [security policy](../SECURITY.md) and [advisory register](measurements.md)
describe mitigations and open issues. No new dependency was introduced.
A fresh pip-audit on the application inventory found 56 records, 35 IDs
and 10 affected packages. The release image package list matched the audited
one. Local CPU torch builds need separate assessment. The previous Debian
review reported 352 open and four undetermined matches. That OS assessment
was not repeated. No comprehensive independent image clearance is claimed.

A separate audit of the 93 installed Python distributions in the private
Chroma service found 157 records, 101 IDs and 23 affected distributions.
Chroma 0.5.3 itself runs from source in that image, outside those 93 records.
PID 1 used UID 0. Its FastAPI 0.111.0, Starlette 0.37.2 and multipart 0.0.9
are distinct from the app's patched versions. Keep it inaccessible from
untrusted networks. Redis 7.4.9 ran under UID 999. Redis, nginx and the
host require further independent vulnerability review.

At review time PyPI still listed findings for the current orjson 3.13.0,
Pillow 13.0.0 and Chroma 1.5.9 releases. The available Starlette 1.x,
LangChain 1.x, Transformers 5.x and Sentence Transformers 6.x options
require coordinated API, parser, model and regression checks. setuptools
84.x changes packaging behavior. Do not replace the Chroma image against
an existing collection without copied-volume migration and rollback tests.
No compatible isolated fix was established during this pass. Review
[PyPI](https://pypi.org/), [OSV](https://osv.dev/) and the
[Debian tracker](https://security-tracker.debian.org/tracker/) again before
any release. Advisory matching is not a penetration test.

## Upgrade and rollback

1. Record image and configuration identifiers privately. Stop all writers.
   Take an offline snapshot and check the manifest.
2. Start the candidate on a new project with isolated volumes. Keep the
   original stopped stack. Check readiness, memberships, quota, sample
   evidence and analytics before using it.
3. On failure stop the candidate. Reopen the compatible original stack only
   after reconciling password, role, session and quota changes. Do not
   silently revert revocations. No destructive migration is required.
4. Keep one worker. Increasing worker count multiplies process-local limits
   and model memory. Do not provision paid inference or internet ingress.

## Resume bullets

- Built a FastAPI and React document workspace with authenticated tenant
  isolation, OCR, source-linked answers and durable inference reservations.
- Designed a 32-document, 126-question synthetic RAG benchmark that exposed
  a gap between 44/44 complete document retrievals and 17/44 complete
  held-out answers.
- Reduced the local Docker image from 11.02 GB to 2.48 GB using a CPU-only
  runtime and verified 867 backend tests at 91.28% application coverage.

## Final runtime evidence

An initial workload stopped after 90 seconds when Docker Desktop became
unavailable. It is excluded. The final image started in 22.076 seconds on a
new localhost project and completed 2,400/2,400 requests in 600.0 seconds
at 4.00 requests/s with four clients. Zero unexpected errors, controlled
refusals, observed telemetry drops or restarts during the sustained phase.
Both tenants had 902 counted application operations including warmup,
450 hits and 151 misses, with distinct expected answers. P50/P95/P99/max
were 23.939/55.583/90.261/1056.283 ms. CPU delta was 25.239 seconds.
App cgroup memory sampled every 30 seconds started at 1,258,037,248 bytes,
peaked at 1,288,290,304 and ended at 1,287,815,168. Other host checks
overlapped. No long-term leak or throughput guarantee follows.

In a separate sequential probe, P50/P95 in milliseconds were 5.81/11.36
for cache hits, 18.86/20.78 for misses, 6.00/10.11 for duplicate uploads
and 3.16/4.62 for analytics (12 calls each). Two general requests took
4590.80 and 208.82 ms. The duplicate path skips fresh indexing.

| Mixed clients | Successful / attempted | Controlled rejections |
|---:|---:|---:|
| 1 | 80/80 | 0 |
| 5 | 79/80 | 1 |
| 10 | 61/80 | 19 |
| 20 | 18/80 | 62 |

Only the single-client burst completed without rejection. The four-client
paced workload is a different test. No distributed, multi-worker or
sustained OCR/generation load is implied.

## Integrated checks

The real workspace probe measured one OCR operation at 224.14 ms, four
ingestions at 428.93 ms median and one generation at 475 ms. Redis loss
returned degraded HTTP 200 in 3.037 s and Chroma loss returned HTTP 503
in 2.02 s. Interrupted and invalid uploads, restart, concurrent access
and post-delete checks passed. A telemetry-enabled two-user probe reconciled
93 events (12 lists, 11 uploads, 70 queries including 40 hits, 29 misses
and one bypass). No test canaries appeared in the inspected telemetry.
This probe did not measure the disabled control.

The same live browser scenario passed with the clean archive and again
with the existing historical archive for the model panel. Seven local
screenshots are in the ignored data/atlas10-demo directory. The model
panel shows historical results. The author profile link returned 999
during automated validation and remains unverified.
