# Production readiness review

**Reviewed:** December 7, 2026. **Source baseline:** `977912b9cdb2ba34f6c16b3df9225b84b9b18281`.
**Decision:** ready for continued controlled lab evaluation; **not approved for general
production or an HA availability claim**. The selected Phase 8 implementation and
local recovery milestones are complete within their documented scope. Release
engineering, a production deployment contract, independent recovery and target
qualification still need closure.

**December 8 functional milestone:** [Phase 1 is closed within its supported scope](phase-1-closure.md).
That documentation/evidence review did not rerun this dependency audit or close
any production finding below. The release decision remains unchanged.

This is a repository and read-only local-environment review. It is not a penetration
test, compliance certification, fresh full regression run or authorization to deploy.
No application dependencies/configuration were changed, no services were restarted,
no infrastructure drill was run, and no notifications were sent. The only installed
tool was `pip-audit` in an isolated ignored tool environment.

## Scope and decision criteria

The proposed first production scope is a trusted operating team, a separately hosted
management plane and explicitly qualified Kubernetes/provider/CNI/storage combinations.
No fleet size, concurrent-user target, availability SLO or platform-database recovery
objective has been approved. Those are decisions to make before a release gate can
be signed off. The existing observability targets (24-hour RPO / 30-minute RTO) are
specific to its bounded recovery contract; they are not platform-wide objectives.

The current lab has one native API, worker and scheduler, PostgreSQL/Redis/Keycloak
in the isolated test stack, a local frontend, and the original two-node Fedora
cluster. Two Ready nodes do not establish independent physical failure domains or
control-plane HA. Current settings are development/OIDC with loopback HTTP and
local test SMTP, and monitoring backup schedules are deliberately paused.
Production validators reject development authentication, insecure OIDC/public URLs,
inline operation execution and plaintext test SMTP when the environment is set to
staging/production. The lab settings must not be promoted unchanged.

**Priorities below describe release order, not CVSS severity.** P0 blocks a first
production release unless a narrower deployment-specific exception is documented.
P1 must be closed for the enabled workload/availability contract. P2 is a later
extension or capability outside the initial supported scope. A missing cloud
qualification does not block a Fedora-only release that keeps the cloud path preview.

## Evidence and checks

| Evidence | What it establishes | Boundary |
|---|---|---|
| [Configuration validators](../backend/app/core/config.py), [identity guide](enterprise-administration.md), identity tests | Fail-closed production settings; OIDC/PKCE, opaque sessions, CSRF, server permissions and tenant scopes are implemented | Intended production IdP, proxy path, MFA/administrative procedures and multi-replica deployment still need verification |
| [Connection recovery](command-center-connection-recovery.md) | 123 targeted backend regressions including 25 recovery cases; Mypy for 213 source files; frontend type/lint/49 tests/build; live admin and scoped operator endpoint recovery | These are prior recorded results, not a full suite rerun in this review |
| [Total management outage](command-center-total-outage.md) | Real local administrator and scoped operator deadlines, token expiry, unchanged grants and automatic cleanup after restart | Single-manager/Fedora case; measured token rejection about 65–67 seconds after JWT claim expiry, not an exact 600-second access cutoff |
| [Observability recovery](observability-recovery-plan.md), [original stack](fedora-monitoring-backups.md), [scheduling](observability-schedules.md) | Bounded encrypted cold recovery, retained data/dashboards, fresh collection; corrected browser/API/worker drill met its RPO/RTO; original-stack backup and schedule validation passed | Four supported single-replica components; no general stateful/HA recovery certification; schedule remains paused |
| [Platform recovery](backup-restore.md), `tests/test_platform_backup.py`, project handoff | Encrypted PostgreSQL/keyring archive, restore-copy/offline recovery and interrupted-operation handling are implemented and previously exercised | IdP data, deployment configuration, Redis, host disks, etcd and production storage have separate recovery obligations |
| Fresh read-only runtime snapshot | API/UI HTTP 200, readiness `ok`, database/Redis/workers/secret store `ok`, zero active operations/sessions, one process per role, two Ready nodes, 17 healthy active pods, zero enabled backup schedules | Current lab health only; no load, failover or production-network test |
| Fresh `npm audit --omit=dev --json` and installed dependency-path inspection | Five affected production-package entries: one critical and four moderate in npm's aggregate classification | Package findings are not proof of an exploitable application route; details below |
| Fresh `pip check` and isolated `pip-audit --path ... --skip-editable` | Installed backend dependencies are mutually consistent; audit reported `cryptography` advisories | Actual backend virtualenv, including tools; editable application skipped; release container/OS packages were not scanned |
| Source/deployment/workflow review | Specific packaging, healthcheck, perimeter, CI and operational gaps below | GitHub branch protection/account settings and deployed external infrastructure were not inspected |

Raw dependency inventories, audit output and allowlisted runtime metadata are ignored
under `.tools/production-readiness-review/`. No passwords, raw kubeconfigs, private
keys or archive contents were printed or copied into this report. Audit services
received public package inventory, not application secret files.
The runtime snapshot was collected at 16:25 UTC. Audit tooling was Python 3.13.18,
npm 11.19.1 and pip-audit 2.10.1; tool versions are retained with the private evidence.
Audit commands returned findings (exit 1), rather than failing to contact the
advisory services. `pip check`, document link/finding-ID checks, credential-pattern
checks and final UI/API availability checks passed. Full-history secret scanning
and full regression execution are outside this review's fresh checks.

## Release gates and findings

| ID | Priority / status | Finding and production consequence | Evidence / closure |
|---|---|---|---|
| PR-01 | **P0 — open, local work** | Dependency advisories need explicit triage and a reproducible patched dependency set. Backend ranges and mutable image tags do not define a repeatable release. | [Backend dependencies](../backend/pyproject.toml), [frontend manifest](../frontend/package.json), [lock](../frontend/package-lock.json), audits below. Remove unnecessary runtime CLI dependencies, update affected packages after compatibility review, lock the backend resolution, rerun audits and security/recovery regressions, then record image digests and remaining accepted findings. |
| PR-02 | **P0 — open, local work** | No tracked PR/push regression pipeline exists. The only tracked Actions workflow manually publishes the Command Center tools image. A passing local milestone does not enforce checks on later commits. | [.github workflow](../.github/workflows/command-runtime.yml), [checks script](../scripts/checks.sh). Add isolated PostgreSQL/Redis migration/backend checks, frontend checks/build, dependency and secret scans, and release-image builds. Configure required checks/branch protection separately and retain results tied to an exact commit. |
| PR-03 | **P0 — open, local work** | Deployment packaging is a development reference. There is no complete production frontend/edge bundle. Worker and scheduler inherit the backend image's API-only HTTP healthcheck; their own containers do not serve that port and would be reported unhealthy. API replicas also each run migrations in their Compose startup command. | [Compose](../infrastructure/deployment/docker-compose.yml), [backend image](../infrastructure/containers/backend.Dockerfile), [frontend check image](../infrastructure/containers/frontend-checks.Dockerfile). Add non-root production frontend packaging with build/runtime configuration defined; separate the migration job, give every role an appropriate probe, add restart/resource/storage/secret contracts and validate a clean installation, upgrade and rollback. |
| PR-04 | **P0 — open, local work plus deployment inputs** | Production HTTPS/reverse proxy, trusted forwarding, API request/concurrency limits and public surface restrictions are not supplied as a tested deployment contract. Default development Compose publishes DB/Redis/API ports broadly; its Redis command has no authentication/TLS. | [Compose](../infrastructure/deployment/docker-compose.yml), [Next proxy](../frontend/next.config.ts), [auth/rate-limit guide](enterprise-administration.md). Publish only the intended TLS edge; isolate DB/Redis/API, configure data-service trust and edge limits, verify OIDC cookies/CSRF/callbacks/SSE/WebSockets and supported long operations. Evaluate security headers/CSP against the actual app. Restrict detailed readiness/OpenAPI to intended clients. Test origin/forwarding spoofing and rate-limit failures. |
| PR-05 | **P0 for host-loss recovery — deferred infrastructure** | Archives on the management Mac cannot protect against loss of that Mac/archive disk. Existing platform/monitoring recovery does not include IdP state and all deployment dependencies. Backup schedules are paused by instruction. | [Deferred replication](phase-8-remaining.md#repository-replication--explicitly-deferred), [backup scope](backup-restore.md). Preserve the deferral and paused schedule. When an independent destination is available, verify archive/key custody, checksums, retention, external freshness alarms and recovery using only surviving copies. Set a separate platform/IdP recovery objective and rehearse cutover. Another directory/container on the Mac does not close this gate. |
| PR-06 | **P0 for HA; conditional for a bounded single-manager deployment — open** | A single-manager process restart drill is not API/worker/DB/Redis/IdP failover or physical-host resilience. Shared local volumes and one scheduler remain operational dependencies. | [Architecture](architecture.md), [Celery periodic roles](../backend/app/orchestration/celery_app.py), [atomic operation claims](../backend/app/orchestration/executor.py), [recovery](../backend/app/orchestration/service.py). Existing claims, checkpoints and reviewed-schedule locks are useful safeguards. Define one active scheduler or a proven fenced failover contract; then test multiple API/workers, duplicate delivery, dependency failover, network partitions and host loss without duplicate mutations, lost audit/authority or premature cleanup. |
| PR-07 | **P1 — open, local work plus delivery provider** | Management self-monitoring is incomplete: API readiness checks workers, not scheduler freshness; Redis/worker loss can correctly return HTTP 200 with a degraded body so troubleshooting remains possible. Monitoring only the status code misses loss of orchestration. Local SMTP capture is not production email delivery. | [Readiness](../backend/app/api/routes/health.py), [notifications](external-notifications.md). Monitor component state, queue age/depth, stale operations and scheduler heartbeat; define SLOs and escalation. Add a watcher outside the management failure domain. Configure a real approved delivery service and verify firing/resolved/retry/outage behavior without requiring the failed management stack to send its own outage notice. |
| PR-08 | **P1 — open, local work** | Fleet-size, concurrent-user, stream/session and API-outage capacity are unmeasured. Audit/operation growth, recovery-repository capacity and broad retention/archival policies are not qualified. | [Operation engine](../backend/app/orchestration/executor.py), [audit storage](../backend/app/modules/auditing/models.py), [reviewed manual retention](observability-recovery.md), [transcript expiry](interactive-command-center.md). Set target sizes and latency/error budgets; load/soak test reads, queues, SSE/WebSockets and slow/unreachable clusters. Measure connection pools, disk/DB growth and recovery headroom; define archival/retention and disk-full behavior while preserving audit requirements. Transcript expiry is implemented and should not be confused with general retention. |
| PR-09 | **P1 for each enabled integration — open, target infrastructure** | Cloud/vSphere/Proxmox/distribution/CSI/CNI qualification is capability-specific. Velero API simulation and successful monitoring recovery do not prove workload-volume recovery for a production storage class. | [Integration boundaries](cluster-integrations.md), [Velero scope](backup-restore.md). Keep unqualified paths preview/disabled for the release. For each promoted combination, record exact versions, provisioning ownership, scale/upgrade/delete/failure recovery, network enforcement and restore/data checks; verify quorum and independent failure domains where HA is promised. |
| PR-10 | **P1 — open, policy plus targeted validation** | Security controls are implemented but deployment trust, least privilege, credential lifecycle and audit custody still need a production sign-off. Namespace-scoped interactive sessions constrain that credential; they do not turn the platform's ordinary operator role into namespace-only administration. | [Role boundaries](enterprise-administration.md#roles-and-project-boundaries), [policy](../backend/app/modules/organizations/policy.py), [audit writes](../backend/app/modules/auditing/service.py), [key configuration](configuration.md). Review intended IdP/MFA and local account-disable procedure, project isolation across HTTP/streams/workers, least-privilege provider/cluster credentials, administrator access review, key rotation across encrypted payload types, off-host audit retention/export and response to historical credential exposure. Verify known exposed credentials were rotated; this review did not inspect full Git history or certify that response. |

The broad port publication above describes the **development reference Compose**.
The isolated local test Compose uses loopback bindings; the review did not find or
create a public production deployment. Production safety validators are a positive
control, but only apply when the environment is actually set to staging/production.

### PR-01 dependency details and reachability

**Frontend.** The lock/installed tree contains `cross-spawn 7.0.6`, including
`shadcn 4.23.0 → execa → cross-spawn` and
`shadcn → @dotenvx/dotenvx → execa → cross-spawn`. It also contains
`shadcn → ts-morph → @ts-morph/common → minimatch 10.2.6`.
`shadcn` is currently in `dependencies`, and these entries are not marked dev-only.
The npm audit's five affected-package entries include propagation through
`shadcn`, `ts-morph` and `@ts-morph/common`; they are not five independent
application vulnerabilities.

The relevant maintainer advisories describe Windows command/argument handling
when untrusted input reaches command execution. No such web-request exploit path
was established in this review, and those Windows conditions are not a demonstrated
Linux runtime exploit. Preserve that distinction while fixing the dependency graph.
The aggregate npm severity calls `cross-spawn` critical; the maintainer advisory
page uses a different severity label. The later related fix is `7.1.1`/`6.0.8`,
so an update that stops at `7.1.0` is insufficient for all reported cross-spawn issues.
See [batch-file advisory](https://github.com/moxystudio/node-cross-spawn/security/advisories/GHSA-ghv9-86vm-4v8m)
and [subsequent command-form fix](https://github.com/moxystudio/node-cross-spawn/security/advisories/GHSA-w3gc-668g-rf8f).

The minimatch result also includes a glob-pattern escape issue; application impact
depends on how matching is used. See the
[maintainer advisory](https://github.com/isaacs/minimatch/security/advisories/GHSA-c859-jr93-m5j4).
Move CLI-only tools out of production dependencies where appropriate, update
transitive resolutions, and audit **both** runtime and build/tooling graphs. Removing
an entry from `--omit=dev` output alone is not closure for the build environment.

**Backend.** `pip-audit` examined 73 installed dependency records and reported six
records against `cryptography 48.0.1`, corresponding to **three unique PYSEC IDs**
(the output repeats each ID). These are point-in-time environment findings, not
an audit of the eventual release image:

| Audit ID / maintainer advisory | Audit-proposed fixed release | Reachability / triage note |
|---|---|---|
| `PYSEC-2026-3552` / [GHSA-g6cj-pr64-35w5](https://github.com/pyca/cryptography/security/advisories/GHSA-g6cj-pr64-35w5) | `50.0.0` | PKCS#7 EnvelopedData decryption error/timing behavior. No direct application calls to the named `pkcs7_decrypt_*` APIs were found. |
| `PYSEC-2026-3553` / [GHSA-jwv3-5hgf-82ww](https://github.com/pyca/cryptography/security/advisories/GHSA-jwv3-5hgf-82ww) | `49.0.0` | Certificate path-building resource amplification. No direct use of `x509.verification.PolicyBuilder` was found. Transitive reachability remains unverified. |
| `PYSEC-2026-3554` / [GHSA-m2h6-j472-rp4c](https://github.com/pyca/cryptography/security/advisories/GHSA-m2h6-j472-rp4c) | `49.0.0` | Wildcard/name-constraint verifier issue. The maintainer page lists an affected range through `48.0.0`, while the audit flags `48.0.1` using a broader range. Preserve this discrepancy for triage rather than asserting confirmed applicability. |

The project uses Fernet, certificate construction/parsing and related cryptographic
primitives. These advisories do not establish a Fernet encryption break. Absence
of direct calls is not proof that dependencies never reach an affected API. Evaluate
a compatible release satisfying all applicable fixes, pin it, and retest encrypted
credential/review/transcript handling, key rotation/recovery, OIDC/SSH/TLS and
conversion-certificate workflows. Do not apply an unreviewed major update to the
running test services as part of this review.

## Deployment and qualification plan

### Work that can start on the existing environment

1. **Dependency remediation (PR-01):** isolate CLI/build tooling, resolve and pin
   frontend/backend findings, document reachability/range exceptions, rerun
   audits and relevant regressions, and rebuild artifacts. This is the recommended
   first implementation task because the findings are current and local to the repo.
2. **Repeatable CI/release checks (PR-02):** enforce tests/migrations/type/lint/build,
   dependency/secret scans and artifact identity on PRs. Scan release OS/images and
   record the dependency inventory/SBOM; repository branch controls need owner setup.
3. **Production deployment baseline (PR-03/04):** first target a single documented
   Linux management deployment, with non-root frontend, role probes, serialized
   migrations, private data services, TLS edge and a tested secret/storage contract.
   Verify fresh install plus upgrade/rollback and same-origin auth/streams end to end.
4. **Operational limits and security qualification (PR-07/08/10):** define capacity,
   load/soak and failure tests; scheduler/queue alerts; operator/tenant boundaries;
   audit/credential/key lifecycle and narrowly scoped release permissions.

### Work that requires a destination, account or additional failure domains

- **PR-05:** independent backup/key destination and a recovery host. Explicitly
  deferred until Thomas supplies suitable storage; leave the validated schedule paused.
- **PR-06:** multiple management instances and independent DB/Redis/IdP/storage
  failure domains for HA/failover certification. Start with a written topology and
  failure matrix; local process kills are supporting evidence, not a substitute.
- **PR-07:** real SMTP/HTTPS delivery provider and an independent outage observer.
  Local Mailpit remains the approved test destination; do not send real mail yet.
- **PR-09:** the specific cloud/vSphere/Proxmox/CNI/CSI/Velero environments selected
  for the supported release. Unselected preview integrations do not need immediate work.

## Acceptance before a production go decision

- Name the deployment owner, supported topology/version matrix, trusted user model,
  enabled providers and availability/RPO/RTO/capacity objectives.
- Close PR-01 through PR-04, or record a narrowly scoped, time-bounded accepted
  exception with evidence and owner. Close applicable PR-07 through PR-10 gates.
- Produce immutable release artifacts, a successful exact-commit CI record, tested
  installation/upgrade/rollback and a documented security/dependency exception list.
- Demonstrate independently recoverable application DB/keys, IdP/configuration and
  required monitoring/workload data. Close PR-05 before claiming management-host
  loss recovery; close PR-06 before claiming HA availability.
- Validate the intended TLS/proxy/IdP path, least-privilege credentials, resource and
  rate limits, alert delivery and an operator-run failure/restore procedure.
- Obtain deployment-owner sign-off. Until then, retain **lab/evaluation** status.

## Review limits and next refresh

The fresh checks were dependency audits/compatibility and allowlisted read-only
runtime observations. Earlier regression counts/builds/drills are cited evidence;
they were not rerun here. No physical failure, new recovery drill, cloud access,
Velero restore, load test, live penetration attempt, full Git-history scan, image/OS
vulnerability scan, license review or external-account/branch-protection audit was
performed. No service configuration or backup schedule was changed.

Refresh this review after remediation or a dependency/security advisory change,
and before release. Record findings by ID, evidence, actual remaining scope and
accepted exceptions; do not replace the independent-destination deferral with a
same-host workaround or label preview providers production-ready.
