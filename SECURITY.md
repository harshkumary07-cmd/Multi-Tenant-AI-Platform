# Atlas security and reporting

Atlas is a local beta for isolated synthetic demonstrations. No version is
cleared to handle sensitive production records or untrusted internet traffic.
There is no guaranteed support period or incident response SLA.

If you find a vulnerability, use GitHub private vulnerability reporting
if available. Otherwise contact the maintainer privately using the contact
information on their [profile](https://github.com/harshkumary07-cmd). Do not
publish a live endpoint, bearer token, personal record, model credential or
database. Include the revision, affected component, observed behavior and
a minimal synthetic reproduction. Revoke any exposed credentials promptly.
Retest the affected path and tenant-denial cases before release.

## Deployment boundaries

- Trust the host operator, Docker engine, local model cache and snapshot
  storage. An operator can access all tenant data. Restrict filesystem
  permissions. Never attach another workload to the private network.
- Keep authentication mandatory. Provision accounts through the interactive
  operator command. Disable registration, debug and cloud. Use unique
  passwords. The app hashes them with Argon2id and persists session digests.
  Membership is rechecked per request. Revocation cannot stop an operation
  that already passed authorization.
- Serve the workspace and API from the same trusted origin. Keep CORS
  restricted. Never persist a bearer in a URL or browser storage. React
  renders text and citations as data. Avoid raw HTML. The content policy
  complements escaping and cannot rule out XSS.
- Use TLS verification and loopback binding. Do not trust arbitrary forwarded
  identity headers. Proxy-level IP limits can affect users sharing a peer.
  Do not expose Ollama, Redis, Chroma or Docker sockets publicly.
- Treat PDFs, CSV fields, model output and embedded commands as untrusted.
  Parsing limits and process cleanup reduce resource exhaustion but do not
  sandbox every native library. Never load tenant-supplied checkpoints.
  Only use reviewed, pinned local assets. Restrict write access to model files.
- Select tenant scope before cache lookup and provider access. Cache revision
  checks do not cancel in-flight reads. Use a maintenance window for
  recovery. Verify snapshots against trusted records and invalidate sessions
  on the restored copy. Backups are sensitive and not intrinsically encrypted.
- Use allowlisted telemetry fields. Keep host logs and generated diagnostics
  private even when a synthetic canary test passes. Do not store user prompts
  or responses in the evaluation archive.

## Blocking findings

The [advisory register](docs/measurements.md#final-dependency-review-january-2-local-run)
covers the application packages and historical host audit. The
[current review](docs/release.md) separates the Chroma service and runtime.
Python package findings include critical advisories in the model stack,
vector stack and serialization. An unused feature is not a patch. The
Chroma sidecar is a separate root process with older dependencies. Evaluate
an unprivileged replacement against isolated copies, verify collection
compatibility and demonstrate rollback before changing the service.
Review Debian, nginx, Redis and the host independently. Cloud adapters
have contract tests only. No external penetration test or certification
has been performed.
