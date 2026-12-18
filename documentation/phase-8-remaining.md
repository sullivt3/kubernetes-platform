# Phase 8 remaining work

Updated 2026-12-07 with GitOps/workflow/conversion extensions, external notifications,
bounded observability recovery and schedules, total-management-outage validation
and same-cluster Command Center endpoint cleanup recovery.
This is the implementation backlog for
the remaining Phase 8 capabilities discussed with the user. Items below are
planned unless their status states otherwise. Implement one feature at a time; finish
its tests, live checks and handoff before starting another. Documenting an item
does not implement it or authorize an infrastructure change needed later.

## Completed baseline

Monitoring/logging, approval-controlled stateless pod replacement and Deployment
restart, Helm management,
native platform GitOps manual/automatic reconciliation and pruning, CRD discovery
and reviewed lifecycle/CRUD, bounded custom workflows, storage migration and
existing-Service conversion configuration/probes are implemented. Command Center
provides reviewed summaries, selected mutations, full administrator and scoped
read-only operator sessions, approved public repository access and optional
encrypted terminal-output recording.
Their detailed guides remain authoritative about supported scope and limits.

Runtime distribution and the initial outage-recovery follow-up are **complete**:
public digest-pinned amd64/arm64 GHCR image, direct pulls on both Fedora nodes,
five real recovery scenarios, 26 session/migration regressions and a final live
browser check. See [distribution and recovery](command-center-recovery.md).
Do not reopen these as unfinished preload-only work.

## Delivery order

The user intends to finish the remaining capabilities one feature at a time.
The three interactive features and GitOps extensions through Flux are implemented
and validated within the documented supported scope. Typed custom workflow inputs,
branching and daily/weekly scheduling are also implemented. The selected
approval-controlled Deployment restart remediation runbook is implemented; further
runbooks require individual selection.
Deployment rollout undo, single-container image updates and CronJob-based Job execution
are implemented; further actions
still require individual selection.
The user can steer the proposed sequence below.

| Order | Feature | Status |
|---|---|---|
| 1 | Namespace-scoped read-only operator sessions | Implemented; 34 scoped/session/migration tests, 29 frontend tests and live operator browser/token/revocation checks passed |
| 2 | Controlled external repository access in interactive sessions | Implemented; 25 repository/scoped tests and live HTTPS/OCI, default-deny and destination checks passed |
| 3 | Opt-in terminal transcript recording | Implemented; live encrypted recording, authorization, download/delete, real scheduled expiry and combined browser controls passed |
| 4 | GitOps SSH repository authentication | Implemented; encrypted keys/passphrases, pinned host keys, bounded fetches and live manual/automatic sync verified |
| 5 | GitOps Helm rendering | Implemented; pinned offline chart/values rendering, vendored exact dependencies and encrypted native reviews |
| 6 | GitOps Kustomize rendering | Implemented; pinned local overlays/bases, bounded inputs and remote/plugin/path-escape refusal |
| 7 | GitOps webhook triggers | Implemented; GitHub/GitLab/generic authentication, replay receipts and approved-policy scheduling |
| 8 | Argo CD integration | Implemented; existing scoped Application registration, status and reviewed controls; real v3.6.3 delivery/drift/failure/suspension/release verified |
| 9 | Flux integration | Implemented; existing scoped Kustomization/GitRepository registration, status and reviewed controls; real v2.9.6 delivery/drift/failure/suspension/release verified |
| 10 | Custom workflow typed variables | Implemented; strict scalar schemas/defaults/bounds, safe parameter references, encrypted frozen plans and dynamic UI; live Fedora/OIDC run and access checks passed |
| 11 | Custom workflow branching | Implemented; bounded typed predicates, reviewed correlated paths, durable decisions/skips and retry; both live Fedora paths and failed-wait recovery verified |
| 12 | Custom workflow scheduling | Implemented; administrator-approved timezone/day/time rules, frozen inputs/target identities, fresh per-run reviews, pause/reapproval and skip-on-missed/busy policy; 31 final scheduling/schema checks and real Fedora beat/worker/OIDC validation passed |
| 13 | Additional workflow actions | Deployment rollout undo, image updates and CronJob-based Job execution implemented with review, confirmation, completion and recovery; 381 combined checks and real Fedora completion/failure/retry verified; choose further actions individually |
| 14 | Additional remediation actions | Approved stateless Deployment restart implemented with sustained detection, typed approval, shared cooldown, daily attempt budgets and content-bound recovery; 101 final backend checks, live Fedora/UI recovery and PDB/access refusal verified; further runbooks selected individually |
| 15 | Generate/package/deploy CRD conversion services | Implemented for explicit reversible scalar mappings between two versions; reviewed source/image, TLS lifecycle, scaling, rollback and guarded cleanup; 37 final converter cases and full live Fedora lifecycle/CA-cutover/orphan cleanup passed; application-specific transforms remain separate |
| 16 | External alert notifications | Implemented; local SMTP/HTTPS delivery and authorization validated |
| 17 | Observability host-loss recovery | Implemented bounded cold recovery; destructive drill verified data/dashboards; reviewed Grafana tuning, capacity and diagnostics implemented; fresh browser/API/worker drill passed RPO (14m18s) and RTO (~2m35s); broader deployment certification remains |
| 18 | Backend-provisioned pinned GitOps/Helm tools | Planned (added December 18, 2026); see [18–19](#1819-pinned-tool-provisioning) |
| 19 | One Helm version across the platform | Planned (added December 18, 2026); see [18–19](#1819-pinned-tool-provisioning) |

## 1. Scoped operator interactive sessions

The full-access shell deliberately grants cluster-admin to acknowledged platform
administrators. Do not enable it for operators by simply relaxing the platform
permission check. Kubernetes credentials must enforce the selected scope.

First slice: an administrator assigns permitted namespaces; an operator opens a
short-lived session for one permitted namespace with an explicit read-only resource
allowlist. Namespace assignment must be distinct from merely selecting a project
or having `clusters.write`. The exact assignment UI/model is a design decision.

Acceptance criteria:

- Authorize organization, project, cluster, namespace and session ownership on
  creation, preparation, attachment and heartbeat. Revoke the session when those
  grants change. Do not trust namespace names supplied only by the browser.
- Issue a pod-bound short-lived token with a namespace Role/RoleBinding, never
  cluster-admin or a copy of the management kubeconfig. Separate the runtime's
  disposable namespace from the allowed workload namespace where appropriate.
- Allow only chosen reads. Deny Secrets, workload mutations, RBAC changes,
  impersonation, TokenRequests, other namespaces, privileged session resources,
  pod exec/attach, port forwarding and API proxy escape paths. Logs require an
  explicit decision because application logs can contain sensitive values.
- Preserve admin sessions, image pinning, lease limits, single attachment,
  revocation, quotas, identity guards, finalizer preservation and cleanup recovery.
- Tests must attempt forbidden actions through the delegated Kubernetes credential,
  not just check hidden UI controls. Live operator/admin/viewer checks must prove
  allowed reads, denied mutations/Secret access, cross-namespace denial and cleanup.

Later write-capable scoped profiles require their own resource/verb design and
review; they are not part of this first read-only slice.

## 2–3. Interactive repository access and transcripts

Implemented choices and verification are in [the interactive guide](interactive-command-center.md).
Repository rules approve pinned public IPs over HTTPS, not HTTP hostname isolation.
Recording captures output (including any echoed input), defaults off, requires
consent, encrypts before display and expires after 24 hours. The combined milestone
passed 359 shared backend regressions plus two additional cleanup safety cases,
29 frontend tests, full Mypy for 180 files with strict changed-module checks,
lint/format/type checks, both production builds and live Keycloak/Fedora UI tests.
Remaining operational boundaries are tracked at the bottom of this document.

**External repositories:** add opt-in administrator-managed destinations for chart
downloads. Decide how DNS, destination pinning, redirects and registry layer hosts
are handled before widening egress. Preserve default API-only networking. Never
expose management credentials or put registry passwords in public operation data.
Test approved HTTPS/OCI downloads and denial of metadata, loopback, unauthorized
private endpoints and redirects. Verify actual network enforcement on the Fedora
CNI and clean up temporary access/credentials on close and failure.

**Transcripts:** current audit records lifecycle metadata only. Decide input/output
capture, consent, authorization, encrypted storage, retention, deletion and audited
download before implementation. Terminal output can include arbitrary Secrets;
redaction cannot guarantee safe content. Keep recording off by default, surface its
state, define behavior if recording fails, and test access isolation, bounds,
retention and absence from shared caches/application logs. Kubernetes API auditing
is separate and must not be presented as a terminal transcript.

## 4–9. GitOps extensions

Implemented through Flux on 2026-11-30. [Integration setup, ownership and limits](gitops-integrations.md)
and [native GitOps](gitops.md) are authoritative. Controller installation is separate;
this milestone registers existing resources, never installs or upgrades controllers.
The following acceptance criteria are retained for context and future regression checks.

Build on existing pinned reviews, encrypted credentials/plans, target identity
guards, ownership, pruning safeguards, drift detection and operation recovery.

- **SSH:** encrypted key handling and rotation, explicit host-key verification,
  bounded isolated Git execution and network policy equivalent to HTTPS. Test
  private repository fetch, wrong/changed host-key refusal, auth failure and
  credential redaction. Never accept an unknown host key silently.
- **Helm rendering:** pin chart/source/dependency versions and reviewed values;
  render within time/output limits without arbitrary plugins or repository code.
  Feed rendered objects through existing scope validation and dry-run/review rules.
  Test source/dependency drift, Secret handling and unsafe rendered inventories.
- **Kustomize rendering:** use a pinned tool and bounded input/output. Define remote
  bases and dependency pinning; reject exec plugins and unrestricted filesystem or
  network access. Test overlays, source drift and attempted path/remote escapes.
- **Webhooks:** verify provider signatures, source/application binding, replay and
  delivery deduplication. Trigger the approved reconciliation policy rather than
  bypassing it. Test forged/duplicate events, paused apps and queue failures.
- **Argo CD, then Flux:** each needs controller discovery/version support,
  authentication, tenant/project scoping, actual application/source status and
  documented create/import/sync/suspend ownership. Decide which controller owns
  each application's writes/pruning; never reconcile the same objects with both
  the platform loop and an external controller. Live-test each integration with
  its actual controller, including drift, failures, suspension and uninstall or
  disconnect behavior. Choose supported APIs before coding; installation itself
  is a separately reviewed infrastructure operation.

Git write-back is also a documented future extension in [GitOps](gitops.md), but
was not in the user's selected remaining-feature table. Keep it deferred unless
the user adds it; it needs a separate reviewed write/branch/PR design.

## 10–13. Custom workflow extensions

Typed variables, branching and daily/weekly scheduling are implemented. See [typed run variables](custom-workflows.md#typed-run-variables)
and [conditional branches](custom-workflows.md#conditional-branches) for syntax,
non-secret input limits, encrypted review binding, durable recovery and validation
evidence. [Recurring schedules](custom-workflows.md#recurring-schedules) documents
explicit recurring authority, DST, missed runs and recovery. Reviewed Deployment
image updates and rollout undo are implemented; further actions require individual
selection.
The acceptance criteria below are retained for future regressions/extensions.

- **Variables:** typed schemas, defaults, required/range/enum validation and bounded
  substitution into supported action parameters. Define secret inputs separately;
  never introduce shell interpolation. Bind resolved values to the encrypted run
  review so a retry cannot silently execute changed inputs.
- **Branching:** bounded, validated conditions over explicit step results; reject
  cycles/unbounded loops. Journal branch decisions for retry and define skip,
  cancellation and failure behavior. Preserve permission/state checks per action.
- **Scheduling:** administrator-managed timezone-aware schedules, pause/resume,
  concurrency limits and defined missed-run behavior. Scheduled mutation authority
  must be explicit and rechecked at execution; an expired human review must not
  become permanent authority. Test duplicate scheduler delivery, permission loss,
  template edits and restart recovery.
- **Actions:** choose one action at a time with supported targets, permissions,
  preconditions, dry-run/confirmation behavior, postconditions, timeout, retry and
  cancellation semantics. Preserve accepted-change versus readiness distinctions.
  Do not turn the bounded catalog into arbitrary shell or arbitrary API execution.

For each slice, exercise real operation checkpoints, encrypted snapshots, stale
reviews, access changes, retry-after-acceptance and live UI/worker execution.

## 14. Additional remediation

The approved stateless Deployment restart runbook complements the existing
PDB-aware individual pod replacement. It requires explicit opt-in, a healthy
sibling, zero unavailable replicas with positive surge, no matching PDB, healthy
nodes/API and sustained failure. Every attempt requires typed administrator
confirmation. Shared cooldowns and per-Deployment rolling daily attempt budgets
bound proposals/approvals; encrypted plans, content CAS and fixed markers preserve
accepted rollouts on retry. Policy changes and permission loss stop further work.
Failure retains accepted changes and directs manual investigation; no automatic
rollback or repeating restart. See [monitoring](monitoring.md#approved-deployment-restart-runbook).

Further remediation actions remain individually selected. Stateful deletion,
node drain/reboot, storage actions and unattended mutation authority remain outside
this milestone. External notifications and bounded host-loss observability recovery
are now implemented; see items 16–17 below.

## 15. Conversion service generation and deployment

The generated service workflow packages explicit reversible scalar mappings for two
versions, pins source/image and schema identity, deploys TLS/least-privilege resources,
and manages serving renewal, parallel CA replacement, scaling, installed-revision
rollback, interrupted-install and orphan cleanup. Deployment remains separate from
enabling/probing the CRD. See [the supported contract and sample](generated-conversion-services.md).

It refuses inferred/lossy conversions, nested/array transforms and arbitrary
application semantics. Existing external Service configuration remains available
for application-owned converters. Native storage migration certification and API
version retirement remain separate guarded operations, not implied by conversion
service readiness. Broader HA/provider validation remains separate.

## 16–17. End-of-phase observability items

**External notifications are implemented:** reviewed email/HTTPS destinations,
encrypted credentials, pinned network trust, routing, firing/resolved episodes,
durable retries, idempotency keys, rate limits, delivery history and explicit
uncertain-delivery retry. Local SMTP capture, a real HTTPS receiver, outage/retry,
and administrator/viewer/operator checks passed. Public email delivery needs a
real relay and its own verification. See [external notifications](external-notifications.md).

**Bounded host-loss recovery is implemented:** encrypted off-host filesystem
archives, cold consistency, guarded source resume, manual retention, fresh
replacement volumes, offline tools and reviewed retained-restore verification.
A disposable Fedora source's data was destroyed after backup and restored to a
separate Kind node. Historical metrics/logs, fresh collection, SQLite integrity
and two Grafana dashboards passed app verification; fixtures were removed.
The 24-hour RPO passed. The 30-minute RTO did not pass: elapsed time includes a
usage-limit pause, slow startup and failed attempts. An uninterrupted rerun also failed on Grafana readiness after 31m05s, with no
usage pause and with images prepared before timing. Its final application/dashboard
checks did not complete. The December 6 investigation confirmed
resource stalls and an undersized fixture; its proposed sizing/readiness/diagnostic
fix is documented in [the recovery plan](observability-recovery-plan.md#grafana-investigation-and-proposed-fix--december-6-2026).
The subsequently authorized focused Grafana test passed (30 seconds to Ready,
78 seconds through initial verification, plus a successful short stability check),
without WAL. The subsequent full engine drill passed all four services and
verification in **3m05s**, meeting its 30-minute RTO. The unchanged archive was
~4d2h old, so that run failed the 24-hour RPO age check. Candidate overrides were
applied only by the private drill harness at that stage. Reviewed product
settings, capacity admission and safe diagnostics are now implemented. The fresh
browser/API/worker drill subsequently passed **both** targets: backup age 14m18s
and complete restore/verification ~2m35s, including deliberate loss of the isolated
source volumes, dashboard identities and fresh collection checks. Original Fedora
Loki WAL/Alloy Service maintenance passed on December 6 with historical/fresh data,
collector-policy/grant and PVC identity checks. Its first real browser/API/worker
backup also passed after explicit payload/destination approval: encrypted archive,
decryption/content hashes, Grafana SQLite/two dashboards, source resumption and
historical/fresh collection verified. See [original-stack status](fedora-monitoring-backups.md). Filesystem
replication and broader HA/provider certification are separate. Administrator-reviewed
daily/weekday cold-backup schedules, pause/reapproval, source binding and overlap/missed-run
safeguards, backup-age visibility and outbox failure/staleness notifications are
implemented; see [scheduled backups](observability-schedules.md). Retention remains manual.
See [recovery guide](observability-recovery.md) and [drill evidence](observability-recovery-plan.md).

## 18–19. Pinned tool provisioning

Planned, added December 18, 2026, after moving the project to a new machine. GitOps
rendering and the Helm runtime require exact versions on the API and worker host
(Helm 4.3.2, kubectl 1.37.2 with Kustomize 5.8.1) and refuse anything else. The exact
versions stay: a different Helm or Kustomize can render the same source differently,
which shows up as drift or wrong pruning. Today a host gets them from
`scripts/install-tools.sh` and `scripts/tools.lock` (development machines only);
`backend/tests/test_tools_lock.py` keeps the lock and the code in step.

- **18. Backend-provisioned tools.** Have the backend fetch the pinned binaries
  itself, as the CNI step already does for its Helm (`cni_steps.py`: download,
  checksum, cache under `~/.cache/kubernetes-platform/tools/`). GitOps rendering, the
  Helm runtime and the Command Center would then work on a fresh host or in the
  backend container with no manual install. Needs: checksums per platform in one
  place shared with `tools.lock`, an offline or air-gapped option (a pre-seeded cache
  or a configured mirror), concurrency-safe caching shared by API and worker, and an
  honest error when the download is unavailable.
- **19. One Helm version.** CNI installs pin Helm 3.19.0 (`cni_steps.py`) while GitOps
  and the Helm runtime pin 4.3.2. Settle on one version unless a tested reason
  requires both; re-verify CNI install, GitOps Helm rendering and Helm releases on
  the live Fedora cluster afterwards.

## Validation and operational boundaries still open

### Production readiness review — December 7, 2026

The [completed readiness review](production-readiness-review.md) records the
release decision and acceptance criteria as `PR-01` through `PR-10`. Selected
Phase 8 features and local recovery drills are complete within their supported
scope; general production and HA approval remain blocked. The recommended next
implementation is dependency remediation (`PR-01`), followed by PR CI/release
gates (`PR-02`) and production packaging/proxy/probes (`PR-03/04`). Audit findings
need reachability/range triage; an affected package alone does not prove an
exploitable web request. Keep destination-dependent recovery work deferred as
below. This review does not authorize beginning those implementation tasks.

### Repository replication — explicitly deferred

On December 6, 2026, Thomas deferred replication because no independent storage
destination is available. Do not implement or configure it until he resumes this
item. Existing encrypted archives on the management Mac protect against Fedora
source-host loss, but not loss of the Mac or its archive disk. A second directory
or storage container on that Mac would not establish an independent backup copy.
Revisit when a separate server, NAS or object-storage destination is available;
then define destination trust, transfer/checksum verification, reporting and a
recovery test using only the replicated copy. Keep the backup schedule paused.

Thomas subsequently authorized and completed the bounded Command Center
[total management outage drill](command-center-total-outage.md) on December 6,
2026. Actual pod deadlines and token expiry enforcement passed while API, worker
and scheduler were all stopped; restart triggered automatic owned cleanup.
Credential rejection was observed about 65 seconds after its JWT expiry claim,
so an exact 600-second denial bound is not established. The original Fedora
environment and local services were healthy afterwards. This closes the local
administrator-session validation gap. A separate December 7 namespace-scoped
operator total-outage drill also passed: scoped restrictions and unchanged grants
through token expiration, actual/runtime-control pod deadlines, automatic cleanup
and namespace preservation. First expiration-category denial was observed 66.770
seconds after the JWT claim expiry. These qualify local administrator and scoped
cases, not broader HA/provider or physical-host-loss certification.

### Other open validation

- HA replicas, managed clouds and other CNI implementations need their own live
  session/cleanup/egress verification; Fedora simulator/local checks do not certify
  those environments. Record tested combinations rather than a global ready flag.
- Broader total-outage cases (HA replicas, other clusters and physical
  management-host loss) remain separate from the completed local administrator
  and namespace-scoped operator drills. Account for measured expiry-validation leeway
  when defining security timing requirements.
- Active session cleanup still blocks ordinary cluster connection changes.
  [Same-cluster endpoint recovery](command-center-connection-recovery.md) adds a
  separate platform-administrator review and confirmation flow for closing
  sessions, retaining stored TLS trust, cluster/resource identity checks and
  pending cleanup until owned resources actually disappear. It does not migrate
  cluster networking or qualify additional HA/provider topologies. December 7
  validation passed 123 combined backend regressions and a real administrator
  browser recovery/cleanup test through a disabled disposable forwarding address;
  operator/viewer refusal and original Fedora postflight passed. The subsequent
  real namespace-scoped operator browser/credential drill also passed: assigned
  reads, ten forbidden requests, administrator-only recovery, scoped grant
  revocation, finalizer-safe pending cleanup and application namespace preservation.
  Both fixtures were removed and Fedora postflight passed. This closes scoped
  endpoint-recovery validation. Scoped total-management-outage validation also
  subsequently passed on December 7; broader HA/provider cases remain separate.
- Other operator/controller integrations and application-specific conversion logic
  need their own live fixtures. The generated scalar-mapping sample is validated;
  do not infer arbitrary business conversion or broader topology certification.

Keep earlier-phase deployment/provider hardening in its existing backlog in
[AGENTS.md](../AGENTS.md); this document does not claim those items are complete.
After each feature, update this checklist, the relevant guide, README and AGENTS
with implemented behavior, automated checks, live results and any remaining limits.
