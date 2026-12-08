# Kubernetes Platform — project context and working guidance

## Start here

This is an existing, substantially implemented project. **Do not restart, scaffold a replacement, or revert to Phase 0.** Continue from the current code, preserve working functionality, and scope implementation to the user's current request. The original master prompt's instruction to implement “Phase 0 only” was the historical starting instruction, not the current task.

This file applies throughout the repository. Also read any more specific `AGENTS.md` in the area being changed. In particular, `frontend/AGENTS.md` requires consulting the installed Next.js documentation before writing frontend code.

Before making changes:

1. Check Git status and preserve existing user changes.
2. Read this file, the relevant module, its tests, and applicable documentation.
3. Distinguish implemented behavior, simulator coverage, live validation, and planned work. Do not infer production readiness from a completed roadmap entry.
4. Continue the existing architecture and patterns; do not implement all remaining phases in one pass.

**Current status (December 7, 2026):** notifications, bounded observability
recovery, administrator-approved backup schedules and reviewed same-cluster
Command Center endpoint recovery are implemented. Local administrator and scoped
operator total-outage drills passed. Read the latest December 7 scoped-outage and
recovery handoffs below, plus
`documentation/observability-recovery-plan.md`; earlier dated
entries are historical and their pending-work instructions are superseded by
Thomas’s authorization of these features. Migration head is 0023.

**Phase 1 closure update (December 8):** all ten steps and 39 criteria are complete
within `documentation/phase-1-closure.md`. See the latest Step 10 handoff below.
This is functional closure, not production/HA approval; await Thomas's next instruction.

**Phase 2 Step 2 update (December 8):** Steps 1–2 are complete in the 14-step plan.
`documentation/phase-2-acceptance-checklist.md` has four checked core-workspace
criteria and 52 pending. Read `documentation/phase-2-workspaces.md` and the latest
handoff below. Steps 3–14 are unstarted; await instruction before Step 3.
Local UI/API run the Step 2 changes; no live Fedora workload drill was performed.

## Product goal

Build a production-capable, extensible infrastructure provisioning and Kubernetes management platform, comparable in scope to a combination of Rancher, Portainer, Kubernetes Dashboard, and infrastructure automation tools.

The primary interface is a unified web GUI: provision machines, prepare Linux, install Kubernetes, manage highly available control planes and workers, connect existing clusters, deploy workloads, configure networking/storage/security, monitor, troubleshoot, upgrade, and recover environments. Advanced users should eventually have kubectl and Helm access through a command center.

Target environments include existing physical Linux servers over SSH, local Docker environments, Proxmox, VMware vSphere, AWS, Azure, and GCP. Distribution paths include kubeadm, Kind, k3d, K3s, RKE2, EKS, AKS, and GKE. Support is capability-specific; consult the provider/distribution registry and integration documentation rather than assuming every combination works.

## Architecture and code map

- **Frontend:** Next.js 16 App Router, React 19, TypeScript, Tailwind CSS 4, shadcn/ui, Lucide, TanStack Query. `frontend/app/` contains thin routes; `features/` contains feature UI; `components/` contains shared UI, layout and providers; `lib/api/` contains typed clients/hooks. `frontend/lib/navigation.ts` drives navigation and planned-feature pages.
- **Backend:** Python 3.12+, FastAPI, Pydantic 2, SQLAlchemy 2, Alembic, PostgreSQL. Modular monolith under `backend/app/`; `main.py` wires routes and authentication, `api/` holds HTTP/WebSocket endpoints, and `core/` holds configuration, errors, principal and encrypted secret storage.
- **Domain modules:** `backend/app/modules/` contains organizations/identity, credentials, auditing, providers, infrastructure, cluster lifecycle, Kubernetes access and workloads. Networking/storage functionality currently shares the Kubernetes/workload modules; do not create parallel modules just to match a suggested directory tree.
- **Orchestration:** `backend/app/orchestration/` uses Celery and Redis with PostgreSQL-backed operations, steps, checkpoints, logs and recovery. API, worker and scheduler are separate process roles from the same backend codebase. SSE supplies operation/log updates; WebSockets bridge pod terminals.
- **Infrastructure:** provider implementations live in `modules/providers/implementations/`; SSH execution and inventory live in `modules/infrastructure/`. Distribution plans and installers live in `modules/cluster_lifecycle/distributions/`.
- **Persistence:** Alembic migrations live in `backend/migrations/`. Current migration head is `0023` (reviewed observability backup schedules); `0022` added external notification destinations/delivery outbox;
  `0021` added approved Deployment restart episodes;
  `0020` added recurring workflow schedules; `0019` added GitOps hooks/replay receipts/controller reservations: `0016` added interactive session leases, `0017` explicit user/namespace grants and `0018` encrypted transcript chunks.
- **Deployment:** `infrastructure/deployment/docker-compose.yml` supplies PostgreSQL/Redis and optional backend API/worker/scheduler services. The frontend runs separately. `infrastructure/containers/backend.Dockerfile` packages the backend.

Keep infrastructure provisioning, host execution, and Kubernetes distribution installation separate. Add capabilities through the existing provider/distribution contracts and registries instead of scattering provider conditionals through services or UI.

Conventional Fedora 43/44/45 hosts are supported by inspection and the SSH installer.
Registered SSH machines can change their endpoint through the Machines **Update
address** action (`PATCH /machines/{id}/address`). This preserves the machine and
cluster binding and pinned SSH key, audits the change, and queues inspection in
the same transaction. Active machine/cluster operations block updates. This does
not migrate Kubernetes node networking, API endpoints or certificates, and is not
offered for provider-provisioned machines. Tests: `tests/test_machine_addresses.py`.
Machine connection health is observed separately from preparation and cluster
membership (`modules/infrastructure/health.py`, task `machines.probe`). Beat
defaults to 30 seconds, the UI polls at 10 seconds, and observations expire after
three intervals. Probes require a pinned host key and use an unprivileged SSH
`true`; they never accept keys or change the target. Offline machines stay in
inventory and show **Unavailable**; unassigned machines show **Unassigned**.
Tests: `tests/test_machine_health.py`. Apply migration `0006` and restart API,
worker and beat when deploying this change.
Kubeadm creation can opt in to local kubectl access with
`options.kubectl_username`. The account must exist on the first control plane.
After node/DNS/smoke checks, `kubectl_config.sh` merges administrator credentials
as that user into `~/.kube/config` (700 directory, 600 file), retaining the current
context and a private backup. The option is off by default; old operation plans
stay unchanged. It grants the shared bootstrap admin identity, not a separate
person's certificate. See `tests/test_kubectl_config.py` and the cluster integration
guide. Never merge a user's existing kubeconfig as root or print raw credentials.
Kubeadm now verifies the exact kubeadm/kubelet/kubectl versions and starts a real,
short-lived host-network CRI sandbox on every node before init/join. The packaged
`runtime_check.sh` uses systemd cgroups and cleans up only its own sandbox.
Containerd enables synchronized image extraction (and local pulls where exposed);
this prevents publishing undurable new layers but does not repair existing caches.
The initial CNI step precedes worker joins: its successful rollout alone cannot
prove worker networking works. `wait-ready` also requires a Ready CNI pod on every
selected node, reports init/container failures, and allows a 120-second startup
grace before failing a persistent fatal CNI error. Creation then runs a real DNS
pod on each selected node, including control planes, with cleanup on failure.
Tests: `tests/test_installation_verification.py`, `tests/test_linux_installers.py`.
A live Fedora worker incident exposed empty unpacked pause/Calico executables even
though compressed image hashes were valid. An explicitly approved cache rebuild
restored its runtime. Live pod DNS then passed on both nodes after an explicitly
approved peer-only protocol-4 allowance and pod-CIDR forwarding policy, preserving
libvirt interface bindings through a normal firewalld reload. Use numeric `4`,
not the ambiguous protocol name `ipip` (94 on Fedora). Firewalld preparation is now automated by `kubeadm/scripts/firewall.sh`, invoked
within the existing prepare/reset/release workflow keys. Each cluster owns a
host-input policy (`kh-<12 UUID hex>`) and pod-forwarding policy (`kp-...`) with
full UUID ownership metadata. Node add reconciles every joined host's peer list;
node removal revokes departed peers and reset removes only owned policies.
The manager uses the host's firewalld Python/D-Bus client, locks across reloads,
preserves runtime zone/policy settings and VM interface bindings, rolls back on
failure, and skips reloads when already correct. It refuses ownership collisions
and runtime-only zones/policies/direct rules that cannot be safely reloaded.
Inactive firewalls remain untouched; UFW retains the prior port preparation and
does not receive these firewalld policies. Tests: `tests/test_firewall_policies.py`
and `bash scripts/check-firewall.sh` (real isolated Fedora daemon, not a VM cluster). Validation of this automation passed 111 installer/lifecycle
regressions, 24 final policy/node tests, Ruff/mypy, and a real Fedora firewalld
integration run covering apply, retry without reload, peer replacement, runtime
bridge/port preservation and owned-policy removal. Subsequent live validation applied the owned policies to both Fedora hosts and
verified a second apply skipped reloading on each; full zone/bridge preservation
checks passed. The first attempt hit the preservation guard and rolled back; a
repeat succeeded without source changes. Control-plane DHCP had returned as .13 while Kubernetes expected .11; the user
restored a persistent manual .11/24 profile. A subsequent detached worker1 tap
(vnet0) was reattached to its libvirt-declared br0 bridge with explicit approval.
Final live validation passed on both hosts: pinned SSH, persistent owned policies,
repeat runs without reload, Node Ready, healthy Calico/CoreDNS, API /readyz, and a
real DNS pod per node (all probes cleaned up). Do not silently migrate the app
endpoint or Kubernetes certificates to follow DHCP. The existing
failed creation was resumed from its checkpoint and completed successfully with
real per-node DNS checks and encrypted kubeconfig registration. Validation: 99
installer/lifecycle tests plus 47 final verification/configuration/plan/API tests
(overlapping coverage), Ruff and mypy passed; local API/worker were restarted.
Containerd repositories are selected by OS ID (Fedora/RHEL/CentOS-compatible
Rocky/Alma/Ubuntu/Debian); DNF5 has separate Kubernetes query/exclude handling.
Shared swap preparation lives in `distributions/scripts/swap.sh` and masks Fedora's
zram generator when swap is disabled. See `documentation/fedora.md` and the real
package smoke test `bash scripts/check-fedora.sh 45`. Its Fedora 45 package/CRI
check passed (containerd 2.4.2; Kubernetes packages 1.36.6 → 1.37.2). Full Fedora VM
cluster/boot validation remains distinct; do not claim it from container tests.
The Fedora change passed a 343-test backend regression run and all 40 final
installer cases in a subsequent targeted run. The running local API/worker/UI
were updated, and the existing Fedora 45 Workstation machine passed a fresh
read-only SSH inspection with DNF5 detected and no failing checks.

The management plane must remain independent of the clusters it manages. An unavailable cluster must not make the management application inaccessible.

### Existing technology decisions

- kubeadm automation uses packaged, idempotent Bash scripts over SSH instead of Ansible, principally for Windows control-host compatibility. See `automation/README.md`.
- Provisioning uses provider APIs; Terraform/OpenTofu integration is not implemented.
- Kubernetes access uses a custom REST client rather than the Kubernetes Python SDK. Discovery supports generic YAML apply, but this is not yet a complete dynamic resource explorer.
- Secret storage uses encrypted Fernet payloads with key IDs and rotation behind an abstraction. A Vault adapter is not implemented.

These are existing decisions/deviations from the original prompt. Do not replace working implementations merely to match the originally suggested tools or directory names.

## Current status

Context reviewed **2026-11-30**. The monitoring/logging milestone is implemented and live-validated. Phase 8 remains in progress. Check current HEAD and update this file when milestones change.

| Phase | Implemented scope / remaining boundary |
|---|---|
| 0 — Foundation | API/UI foundations, database/migrations, provider contracts, encryption, audit, orchestration and test foundations implemented. |
| 1 — Connectivity | Cluster import, live health/nodes/namespaces/pods/events, dashboard, CPU/memory utilization and cluster detail views implemented. |
| 2 — Workloads | Dedicated resource lists/details, workload actions, YAML dry-run/diff/apply, deployment creation form, logs and pod terminals implemented. Broader forms and dynamic resource browsing remain incomplete. |
| 3 — Infrastructure | SSH registration/inspection/discovery, local Docker provisioning, Proxmox and cloud foundations implemented. Several providers remain preview. |
| 4 — Installation | kubeadm OS/runtime preparation, installation, CNI, validation, logs and recovery implemented; HA and node lifecycle were also implemented ahead of the original phase order. |
| 5 — Lifecycle | Node add/remove, HA, load balancing, upgrades/deletion, cloud VM provisioning, managed EKS/AKS/GKE lifecycle and additional distribution paths implemented, with preview boundaries. |
| 6 — Networking/storage | Services, Ingress, Gateway API, NetworkPolicies, DNS diagnostics, PV/PVC/StorageClasses/attachments/CSI inventory, NFS CSI lifecycle, quotas and limits implemented. Dedicated CSI integrations beyond NFS are absent. |
| 7 — Enterprise | **In progress.** OIDC, browser sessions, database-controlled organization/project memberships, application permissions, tenant scoping and administration UI implemented. Validation and further features remain pending. |
| 8 — Advanced operations | **In progress.** Monitoring/logging, approval-controlled stateless pod replacement and Deployment restart remediation, and Helm release management implemented. Helm covers public/private HTTPS repositories and OCI registries, encrypted authentication, chart/version browsing, editable values reviews and install/upgrade/rollback/uninstall. GitOps HTTPS/SSH sources, manual sync, opt-in automatic reconciliation and guarded pruning are implemented; installed CRD discovery and reviewed instance CRUD are implemented; guarded lifecycle of platform-installed definitions is implemented; reviewed custom workflows with typed run inputs, durable conditional branches, approved daily/weekly schedules, Deployment image updates, rollout undo and CronJob-based Job execution, native/manual storage migration, Service-backed conversion configuration and generated reversible scalar conversion services with reviewed TLS lifecycle are implemented; a focused Command Center summary runner is implemented; selected reviewed command mutations are implemented; interactive administrator and namespace-scoped read-only operator sessions, opt-in approved public HTTPS/OCI access and encrypted output recording are implemented; GitOps Helm/Kustomize rendering, signed webhooks and scoped existing Argo CD/Flux controls are implemented; write-capable scoped profiles and broader workflow actions remain planned. External notifications and bounded observability recovery are implemented; uninterrupted timed RTO certification remains open. |

Preview integrations perform real operations; they are not demonstrations. Documentation records live local Docker/kubeadm validation, including HA failover. Cloud providers, Proxmox, vSphere, newer distribution paths and NFS CSI still require relevant live validation. Simulator tests do not establish production readiness.

Initial Phase 7 implementation left automated testing and live OIDC validation
pending. The identity regression suite subsequently added 35 Phase 7 cases in
`backend/tests/test_identity.py`; the full backend suite passed 305 tests against
isolated Docker PostgreSQL/Redis. Ruff, Mypy, frontend type checking/lint and 27
frontend tests passed. The frontend production build passed in the Linux check
image; the host build hit a Turbopack worker socket permission error. Check
`documentation/local-testing.md` for the configured environment and browser harness.
The real local Keycloak browser harness also passed administrator/viewer/operator
login, role checks, cookie assertions, UI logout and the real worker self-check.
Do not confuse these local checks with production or live provider validation.

The Phase 7 permissions pass aligns viewer controls with the existing API
permissions. Resource list actions and mutation dialogs use the session's write
grants, page search follows the same permission mapping as the sidebar, and
viewing provider inventory cannot queue discovery without infrastructure write
access. On 2026-11-18, the local Keycloak browser checks passed for viewer and
operator controls, search, the deployment form and provider discovery. Live
Fedora node and DNS views passed for both roles. The Docker frontend build,
29 frontend tests and 36 backend identity tests passed.

Phase 7 now has read-only Kubernetes Roles & bindings and Service accounts pages.
They use the scoped cluster resource APIs and support built-in RBAC names such
as `system:kube-proxy`. Details show permission rules, grant scope, binding
subjects, token automount, and Secret references without retrieving Secret values.
These pages inspect Kubernetes RBAC declarations and do not calculate effective access.
The 67 targeted backend tests, 29 frontend tests and Docker build passed. Live
Keycloak viewer and operator browser sessions verified both pages against the
Fedora cluster.

The read-only Security policies page shows explicit Pod Security Admission
namespace labels and v1 ValidatingAdmissionPolicy objects and bindings. It
distinguishes unlabeled modes, empty policy inventory, and an unavailable API.
It uses cluster read access and does not evaluate CEL, resolve parameter objects,
or infer cluster admission defaults or exemptions. The 68 targeted backend tests,
29 frontend tests, and Docker build passed. Live viewer and operator sessions
verified Fedora namespace labels and admission inventory. Browser fixtures
verified policy details, binding actions, type warnings, and the unavailable API state.

The **Security → Security reporting** page generates a timestamped, read-only
Kubernetes posture report with severity filters, resource details, per-source
coverage, and JSON export. Checks examine declared RBAC grants, Pod Security
enforce labels, default service account token automount, and admission policy
type warnings. Sources are capped at 1,000 objects each. The API uses
`clusters.read` and the selected project scope, and reads no Secrets.
The 110 backend regression tests, 29 frontend tests and Docker build passed.
Live Fedora reports passed for Keycloak viewer and operator sessions, including
resource details, refresh and JSON download. Browser fixtures also covered
incomplete coverage, severity filters, pagination and a failed refresh.

Platform backup and restore now uses age-encrypted PostgreSQL archives with credential key recovery,
an offline recovery CLI, and optional administrator-triggered recovery into a fresh database.
The cluster workflow uses Velero v1 resources and reports actual controller phases and storage readiness.
Setup, coverage and cutover are documented in [Backup and restore](documentation/backup-restore.md).
The recovery drill uses PostgreSQL and age with disposable databases. It covers credential
key recovery, interrupted operation handling, encrypted downloads and a retried restore.
The local Keycloak browser check verified administrator backup and download on the real worker,
plus operator and viewer access boundaries. The Fedora test cluster currently has no Velero
controller. Automated tests exercise Velero request submission and status retrieval using the
simulated Kubernetes API.

Phase 8's first slice adds cluster-scoped Prometheus connections and historical
node and pod CPU and memory charts under **Operations → Monitoring**. Migration
`0007` stores the selected Service. The dashboard uses fixed range queries
through the Kubernetes API Service proxy. The local Fedora cluster has four
healthy scrape targets with TLS verification for both kubelets. Live Keycloak
operator and viewer browser checks passed. The 104 targeted backend tests,
29 frontend tests, and Docker frontend build passed.
[Monitoring setup](documentation/monitoring.md)

The Grafana integration stores an optional per-cluster dashboard base URL and
links from Monitoring with the selected time range and pod namespace. The
Kubernetes provisioning manifests ship node and pod dashboards backed by the
existing Prometheus Service. Live Fedora browser checks verified operator and
viewer links, Grafana sign-in, and matching samples across all four panels.
The 81 targeted backend tests, 29 frontend tests, and Docker frontend build passed.

Loki log search under **Operations → Logs** uses a cluster-scoped Service
connection stored by migration `0008`. The Fedora lab runs Loki and Alloy in
`kplatform-monitoring`. The shipped collector covers that namespace. The
initial live lab also included `default/loki-log-test` through a pod-scoped Role.
The Namespace dropdown queries the selected Loki Service for the selected
lookback and preselects a sole result. Live operator and viewer checks found logs from both UIDs of a
disposable, replaced pod. The 83 backend tests, 29 frontend tests and Docker
frontend build passed. [Logging setup](documentation/logging.md)

## Remaining work and priorities

The user intends to finish Phase 8 extensions **one feature at a time**. The
complete remaining-work plan is `documentation/phase-8-remaining.md`, including
scope, proposed sequence, security decisions, acceptance criteria and validation
gaps. Namespace-scoped read-only operator access, approved public repository access
and opt-in encrypted output recording are now implemented; see the current
interactive handoff below. Do not start the next GitOps/workflow extensions until
the user directs it. Preserve the full-access administrator guard.
Runtime GHCR distribution and the five-scenario recovery drill are already done.

The user has progressed into Phase 8. Monitoring/logging, the first bounded
remediation runbook, Helm release management and initial GitOps manual sync/drift
reviews, opt-in automatic reconciliation and guarded pruning are implemented.
GitOps Helm/Kustomize rendering, signed webhooks and scoped existing Argo CD/Flux
registration/status/reviewed controls are implemented; see the current integration handoff.
External alert notification delivery and observability host-loss recovery are
explicitly scheduled towards the end of Phase 8 (see the README roadmap).
The Phase 7 items below remain hardening and integration-validation boundaries.

### Phase 7

- Authentication/session tests: OIDC login/callback/logout, token validation, expiry/revocation, CSRF and browser behavior, plus live identity-provider validation.
- Expand authorization/isolation coverage for organization/project selection, memberships, read/write roles, detail lookups, linked resources, workers, streams, secret reveals and terminal access. The original suite predominantly uses the development administrator; the new identity suite uses real OIDC authentication with a simulated provider transport.
- Further platform audit log filtering/reporting, credential access review and any selected external secrets-store integration.
- Validate Velero recovery against the deployment’s storage provider and application volumes.
- General API rate limiting and production TLS/reverse-proxy deployment guidance. Login-start rate limiting already exists.

### Requirements not fully represented by “completed” earlier phases

- Global search currently covers pages and recent operations, not live clusters/nodes/pods/deployments/namespaces/services/infrastructure.
- CRD discovery/schema guidance, reviewed instance CRUD and guarded definition lifecycle are implemented. A generic explorer for all API resource types and richer graphical schema forms remain incomplete.
- Deployment creation has a dedicated form; other workload creation primarily uses YAML/templates. Advanced scheduling and broader graphical creation need requirement-by-requirement review.
- Monitoring/logging's CPU, memory, disk/network metrics, operational findings,
  investigation guidance and five sustained Prometheus rules are implemented.
  External notification delivery remains separate work; the initial remediation
  runbook covers approved replacement of repeatedly failing stateless pods.
- Creation-time storage is centered on the NFS CSI integration, not a broad CSI vendor catalog.
- Some UI descriptions are stale: the Cloud Resources page still describes managed Kubernetes as planned. Follow code and current integration/auth documentation when resolving inconsistencies. The backend example environment now includes the implemented OIDC settings.

### Delivery and integration validation

- Validate preview integrations against real target systems before promoting them to available/production-ready.
- Establish reproducible checks and CI; no tracked CI workflow was found at the snapshot.
- Complete deployment packaging/documentation and operational recovery validation before describing the product as production-capable.

## Rules to preserve

- Never simulate successful infrastructure actions or present sample data as live. Mark unavailable/planned/preview capabilities honestly; no inert action buttons.
- Use proper loading, error, empty and success states, validate input, and keep long-running work observable and recoverable through tracked operations.
- Keep steps idempotent, checkpointed and safe to retry; retain cancellation checks, target exclusivity and crash recovery.
- Never send infrastructure credentials, SSH private keys or unrestricted kubeconfigs to the browser. Kubernetes Secret values require explicit authorized, audited reveal.
- Encrypt secrets at rest; redact them from logs and operation outputs. SSH installer secrets travel through stdin rather than command-line arguments.
- Preserve SSH host-key pinning and TLS verification. Require explicit confirmation for destructive actions on the server as well as in the UI.
- Preserve ownership checks: provisioning integrations must not adopt or destroy unrelated resources.
- Enforce authorization and organization/project boundaries server-side, including detail access, linked resources, workflows and streams. UI visibility alone is insufficient.
- Preserve safe Kubernetes scheduling/drain semantics and etcd/control-plane sequencing.
- Add meaningful tests for important behavior and regressions; keep API/configuration documentation current. Do not call a phase complete solely because its UI routes exist.


Phase 8 monitoring/logging follow-up (2026-11-18): disk usage, disk I/O and
network throughput use existing root-cgroup kubelet cAdvisor metrics; no new
host filesystem mounts or node-exporter permissions are required. The node
Grafana dashboard includes matching panels. Operations → Alerts checks node
conditions, container waiting and failed termination states, deployment failures,
API readiness, storage/network events, metric thresholds, and verified API
serving certificate expiry. It reports incomplete coverage and investigation
steps. Five native Prometheus rules expose inactive/pending/firing state; external
notification delivery is not configured. The remediation follow-up below adds
an opt-in, approval-controlled runbook; it is disabled by default.

Logs → Collected namespaces queues `cluster.logs.collection`, requiring cluster
write permission and an explicitly registered Alloy Deployment. The manager uses
versioned configuration, ownership-checked namespace Roles/RoleBindings, rollout
verification and owned-grant revocation. The Fedora lab collects `default` and
`kplatform-monitoring`; removing a namespace preserves stored history.

Grafana/Loki/Alloy manifests use PVCs; Prometheus claim/patch and alert rules are
under `infrastructure/monitoring/prometheus`. The live lab migrated all four data
directories to retained local PVs on tsnode1 and verified history/preferences
survive replacing every pod. These volumes remain node-local and require separate
host-loss recovery. See the monitoring and logging guides for setup and limits.
Final verification passed 48 targeted backend tests, Ruff/format/Mypy,
29 frontend tests, frontend lint/type checking and the Docker production build.
Live operator/viewer checks covered collection authorization, disk/network charts,
certificate coverage and five healthy Prometheus rules. A temporary failing pod
and unreachable scrape target verified actionable findings and a rule reaching
firing after its two-minute hold. All fixtures were removed. Both Fedora nodes
and monitoring pods were Ready, all four claims Bound, four scrape targets up,
and all six Grafana node panels returned data. The local UI and API run this code.

On 2026-11-23 the original prompt's monitoring/operations requirements were
checked against the implementation. Live checks verified administrator/operator/
viewer login, the real worker pipeline, both Ready Fedora nodes, per-node pod DNS,
fresh Loki ingestion from temporary probes on each node, all eight metric panels,
five healthy rules, all alert-source coverage and four Bound observability claims.
The temporary probes were removed. The original default logging pod is no longer
present; do not treat its absent logs as collector failure. The UI's Docker port
mapping and loopback Grafana tunnel were restored. Worker1 has about 1 GiB free
disk (83% used), limiting additional test workload capacity. Monitoring/logging is
complete for the current milestone, with external notifications, broader PKI
expiry coverage and host-loss storage recovery outside that milestone.

Remediation follow-up (2026-11-23): migration `0009` adds cluster policy JSON and
`RemediationRequest` observations/approvals. `modules/kubernetes/remediation.py`
registers the PDB-aware `cluster.remediation.replace_pod` workflow; Celery beat
runs `remediation.scan` every minute. Only explicitly enabled namespaces are
observed. Repeated failure (three restarts plus a stability window) creates a
proposal, never an eviction. Organization/platform administrators approve each
attempt on Alerts by typing the cluster name. Approvals expire, configuration
edits revoke unexecuted approvals, and each Deployment has a cooldown. The worker
revalidates UID/owner templates/current failure and verifies recovery. Stateful,
standalone, protected, privileged, host-coupled and data-volume pods are excluded.
Operation retries are administrator-only. Other alert types remain guidance.

Validation passed 90 targeted backend regressions including schema consistency,
a final 19-case remediation suite (one additional observation-gap case), Ruff,
format/Mypy, 29 frontend tests and the Docker production build. A real isolated
Fedora Deployment verified policy configuration through the UI, sustained failure
detection, operator/viewer denial, typed administrator confirmation, PDB refusal,
and a retried eviction followed by a Ready replacement. The fixture's ConfigMap
was corrected before retry; the runbook itself does not repair configuration.
The validation namespace was removed, default detection restored to disabled,
and the updated local API/worker/scheduler/UI are running. The operation history
retains the actual failed-then-succeeded drill for review. Helm was added in the
subsequent implementation below.

Helm follow-up (2026-11-23): **Workloads → Helm releases** implements public
HTTPS repository setup, chart/version browsing, values editing and expiring review
plans, release inventory/history, and tracked install/upgrade/rollback/uninstall.
`modules/helm/` contains bounded DNS-pinned catalog downloads, digest/archive
checks, isolated Helm subprocesses and workflow execution. Migration `0010`
stores per-cluster repositories and `HelmPlan` records; values are encrypted using
the existing SecretStore and never included in operation params/results/logs.
Helm 4.3.2 is checksum-pinned by `backend/tools/install_helm.py`, included in the
backend container, and installed locally under ignored `.tools/helm/bin`.

Mutations require cluster write access. Reviewed plans are user/project-bound,
expire after fifteen minutes and snapshot release revision/head Secret UID.
Upgrade, rollback and uninstall require typed release-name confirmation. The
worker checks the snapshot again after chart download; operation markers avoid
repeating an already committed successful action after recovery. Hooks are off
by default, Helm waits for readiness, and install/upgrade roll back on failure.
No ownership-taking, force replacement or automatic pending-release unlock is
exposed. Public history omits values/notes/descriptions; previews return resource
names/kinds only. See `documentation/helm.md` for offline-review/reused-values
limits, cancellation semantics, and repository trust/credential handling.

Validation: 82 targeted backend regressions (Helm, migrations, identity and
orchestration), plus the final 18-case Helm-specific suite and a queued-expiry check, frontend
checks (29 tests/type checking/lint/build) and both container builds. Real operator/viewer browser validation used Bedag's public
`raw` 2.0.2 chart in an isolated namespace: install created revision 1, upgrade
changed ConfigMap data at revision 2, rollback restored data at revision 3, and
uninstall removed the release and ConfigMap. Viewer mutation denial, encrypted
values and sanitized history/operation payloads passed. A delayed-response browser
check verified that editing values discards an in-flight older preview. All drill namespaces and
repository changes were cleaned up. Migration `0010` is applied locally and the
API/worker/scheduler/UI run this integration. GitOps remains unstarted.


Helm private-source follow-up (2026-11-23): migration `0011` adds encrypted,
revocable repository credentials. HTTPS indexes and full OCI chart URLs support
Basic/password-token and direct Bearer authentication. Read APIs expose only opaque
auth references. OCI token exchanges request chart-specific pull access, require
explicit trust before forwarding credentials to another token-service origin, and
pin manifest/layer digests. Credential rotation/removal and source configuration
changes invalidate affected new install/upgrade reviews. Public `0010` plans retain
their compatibility path. Rollback/uninstall do not require the chart source.

Organization/platform administrators control private RFC1918/ULA endpoints,
custom TLS ports, CA bundles and exact OCI token-service trust; operators can use
configured sources. TLS verification remains enabled; metadata/link-local/loopback
addresses are blocked and cross-origin redirects drop credentials/custom trust.
The GUI supports source editing/credential rotation and explicit OCI versions when
tag listing is unavailable. See `documentation/helm.md` and `test_helm_sources.py`.

Validation: 94 targeted backend tests, Ruff/format/Mypy, 29 frontend tests,
frontend lint/type checking and both production container builds passed. Real
TLS/Basic-protected HTTPS and OCI fixtures verified discovery, chart defaults,
write-only encrypted credentials and source editing in the browser. An operator
installed/removed the HTTPS chart, then installed/upgraded/rolled back/removed the
OCI chart on the Fedora cluster; rollback restored the original ConfigMap data.
The temporary namespace and registry were removed, repository settings restored,
and fixture credentials revoked. No fixture password was found in publishable
files or application logs. Migration `0011` is applied locally; API/worker/scheduler
and UI run this integration. GitOps remains unstarted.


GitOps follow-up (2026-11-23): **Workloads → GitOps** now connects an HTTPS Git
repository/branch/manifest directory to one existing namespace. Migration `0012`
stores scoped applications and encrypted, user-bound fifteen-minute commit reviews.
Review shows names/actions, records manual drift observations and flags foreign
field ownership as Conflict. Typed confirmation queues `cluster.gitops.sync` with
cluster exclusivity. The worker applies the encrypted snapshot, revalidates live
UID/state, records inventory after each write and recognizes its own partial writes
on retry. Resources outside the app's ownership are never adopted; foreign SSA
conflicts block sync. Creation uses POST to refuse concurrent adoption, then a
UID/resource-version-guarded handoff relinquishes only its own POST manager after
non-forced apply establishes shared ownership. Other managers are preserved.

Git 2.46+ is required on API/worker hosts and included in the backend image; local
Git is installed under ignored `.tools/git`. Fetches pin DNS and TLS through a
one-destination CONNECT tunnel, isolate Git configuration, disable redirects/local
protocols/hooks/submodules, and bound time/network/repository/manifest sizes.
Credentials are write-only/encrypted. Administrators control private endpoint/CA
trust; operators can use existing profiles. Plain YAML/JSON only: no render/build
execution. Sync completion means Applied, not workload readiness. Drift checks
are manual reviews, not background reconciliation. No pruning: removed manifests
and forgotten application registrations leave Kubernetes resources in place.
Automatic reconciliation and SSH transport were implemented in subsequent
milestones below; external controllers and rendering were implemented in the current integration handoff. See `documentation/gitops.md`, `modules/gitops/` and `test_gitops.py`.


GitOps validation: the final 27-case GitOps/migration suite passed, after the wider
backend run passed 107 cases and exposed one missing test import that was corrected
and rerun in the final suite. Private Helm-source regressions also passed in the
preceding combined run. Ruff/format, full Mypy (156 files), an additional check of
untyped GitOps function bodies, 29 frontend tests, frontend lint/type checks and
both production builds passed. A real public anonymous Git fetch and TLS/Basic
private Git fetch passed, including the packaged backend. Browser/operator/worker
validation on Fedora verified source setup, blank credential readback, immutable
review execution after branch movement, next-commit updates, InSync observations,
blocked foreign field conflicts, missing-resource recreation, per-review typed
confirmation and registration removal retaining its resources. Viewer read/write
boundaries and encrypted credential/history checks passed. Only the owned fixture
namespaces/repository were removed; fixture credentials and registrations were
deleted, with no password found in publishable files or application logs. Both
Fedora nodes and all active pods were Ready afterwards. Migration `0012` is applied
locally and API/worker/UI run the implementation.


Automatic GitOps/pruning follow-up (2026-11-23): migration `0013` adds the
per-application automation JSON and persisted next due time. Both automation and
pruning default off. Administrators approve a generation-bound policy by typing
the app name (60–3,600 second interval, default 300); a stale generation cannot be
approved. Operators may pause or request a check under an active policy. Policy
changes/pause advance generation and revoke pending reviews/further mutations;
source/credential edits pause automation and require administrator reapproval.

Celery beat dispatches `gitops.reconcile` every 30 seconds. A due app queues
`cluster.gitops.reconcile` with fetch/review and apply/prune checkpoints, project
scope and cluster exclusivity. Source failures and conflicts do not prune. No-op
checks do not rewrite objects. The UI exposes policy, next due time, last operation,
automatic/manual history and explicit manual prune/allow-empty review options.

Pruning uses only recorded inventory absent from the pinned commit. Ownership,
UID, namespace, canonical API path, live state and API discovery are revalidated;
DELETE includes UID/resource-version preconditions. Only explicit built-in stateless
kinds/versions are eligible. PVCs, StatefulSets, custom resources and live retention
annotations are retained. Desired supported workloads must be ready before deletion;
Jobs need completion, with a 120-second gate. Deletion waits up to 120 seconds per
resource, retains pending inventory, records retry progress and never strips
finalizers. Empty sources fail closed unless separately approved, and the Git
directory must still exist (for example with `.gitkeep`). Forgetting registration
still retains resources. Pausing cannot undo requests already accepted by Kubernetes.
See `documentation/gitops.md`, `automation.py`, `pruning.py` and
`tests/test_gitops_automation.py`. Argo CD/Flux integrations were added subsequently.


Automatic reconciliation/pruning validation: 146 targeted backend regressions
passed sequentially, including policies, scheduler, pruning, legacy reviews,
Helm, identity, orchestration and model/migration consistency. Ruff/format,
full Mypy (159 files) plus checking untyped GitOps bodies, 29 frontend tests,
frontend type checking/lint and both production builds passed. The real TLS/Basic
Git fixture and actual Celery beat/worker/Fedora cluster verified scheduled initial
sync, branch updates, retention with pruning off, owned pruning with it on, no-write
unchanged checks, protected/untracked retention, operator pause across a scheduler
tick, administrator-only approval, default empty-source refusal, separately approved
empty-source pruning, manual prune review/typed confirmation and viewer boundaries.
Source failures appear in actual operation history without raw output. All fixture
registrations/namespaces were removed; private Git credentials/certificates were
cleaned up and secret checks found no matched local secrets in publishable files
or fixture passwords in application logs. Final Fedora nodes and active pods were
Ready. Migration `0013` is applied locally; API, worker, scheduler and UI run the
new integration. Protected data kinds, readiness/finalizer failure paths and UID/
ownership races have simulator coverage; live pruning used isolated ConfigMaps.

Custom resources initial integration (2026-11-23): **Configuration → Custom
resources** discovers installed definitions, versions/scopes and safe schema
field guidance, then lists metadata/conditions and offers reviewed instance
create/update/delete. Migration `0014` stores author-bound encrypted reviews with
15-minute expiry. Full schema/resource YAML requires an explicit audited
`secrets.reveal` action; ordinary queries omit spec/status values, defaults,
examples and condition messages. Revealed YAML stays outside the shared query
cache. Server dry runs validate manifests; delete dry runs set `dryRun: [All]`
in the DeleteOptions body (the live custom-resource endpoint did not honor the
query alone when a body was supplied). Every execution requires the object name.
Definition UID/spec and resource identity/content are rechecked; edits require
an unchanged revealed snapshot while status-only updates remain permitted.
Writes preserve finalizers, owners and reserved ownership markers; deletion
requests foreground cleanup and never strips finalizers. API acceptance is not
resource health or completed deletion. Definition installation/upgrades/removal,
conversion-webhook management and operator integrations remain separate work.
See `documentation/custom-resources.md`, `custom_resources.py` and
`tests/test_custom_resources.py`.

CRD validation: 140 backend regressions passed, followed by 32 final CRD cases
including two live-discovered corrections (edit snapshot copy isolation and
body-bound delete dry runs). The frontend's 29 tests, type checking, lint and
production build passed. Full Mypy passed across 162 files, and the final CRD service/routes passed
with untyped function bodies checked; Ruff/format passed. Both production images
built successfully.
Live Keycloak operator/viewer browser checks on isolated Fedora CRDs covered
schema rejection, encrypted reviews, stale in-flight previews, metadata-only
viewer access/reveal denial, served/unserved versions, namespaced/cluster CRUD,
status/ownership preservation and finalizers. Delete reviews were explicitly
checked to leave both resources unchanged before confirmation. Fixtures/reviews
were removed with UID checks; both nodes and all 17 active pods were Ready.
Publishable-file and application-log secret checks passed. Migration `0014` is
applied locally; API, worker, scheduler and UI run the integration. Third-party
operators and conversion webhooks still require relevant live validation.

CRD definition lifecycle follow-up (2026-11-23): `definition_lifecycle.py`
adds administrator-only reviewed install/update/remove using the encrypted `0014`
review table, separated by category and execution endpoint from instance reviews.
No new migration is needed. UI actions live on Configuration → Custom resources.
Definitions installed here carry cluster-bound ownership labels; existing,
Helm/GitOps/controller-owned definitions are never adopted. Full definition YAML
is an explicit audited reveal outside shared query caches. Updates bind that
snapshot, preserve ownership/finalizers/status and recheck stored versions.
Only None conversion is supported. Group/names/scope, storage version and old
version entries are retained; previously served versions stay served. Any spec
change requires zero instances, while metadata-only changes can retain instances.
Removal repeats all-namespace inventory checks at review and execution, fails
closed on incomplete/unavailable inventory, uses body-bound dry run and UID/RV
preconditions, and preserves finalizers. Inventory and deletion are separate API
requests: concurrent writers are not fenced, and Kubernetes can delete instances
created in the gap. The UI prompts users to pause writers first. API
establishment and deletion cleanup remain separate observed conditions.
Storage migration, webhook/operator installation and custom workflows remain
separate milestones. See `documentation/custom-resources.md` and
`tests/test_definition_lifecycle.py`.

Definition lifecycle validation: 136 backend regressions passed, followed by all
35 definition cases against final source. Full Mypy passed for 163 files with
untyped bodies checked for the definition service and routes. Ruff/format,
frontend type checking/lint, 29 frontend tests and both production images passed.
Live Keycloak/Fedora browser validation covered administrator/operator/viewer
boundaries, encrypted non-mutating install review, typed confirmation, explicit
reveal, storage-version refusal, empty schema update with an additional served
version, nonempty removal refusal, instances created between review/execution,
non-mutating delete previews, pending deletion and finalizer preservation.
Only isolated platform-owned fixtures were changed; their UID-matched resources
and review rows were removed. Both Fedora nodes and all 17 active pods were Ready.
Publishable-file/application-log secret checks passed; private fixture state was
removed. API, worker, scheduler and production UI run the integration locally.
Custom workflows and advanced CRD operations were subsequently implemented below;
external notifications and observability host-loss recovery remain scheduled towards the end.

Custom workflows and advanced CRD operations (2026-11-23): migration `0015`
adds encrypted tenant/cluster-scoped `CustomWorkflow` definitions; immutable runs
reuse `CustomResourceReview` with separate categories and execution routes. See
`modules/custom_workflows`, `kubernetes/reviewed_operations.py`, `crd_operations.py`,
`documentation/custom-workflows.md` and `documentation/crd-operations.md`.

Operations → Custom workflows supports reusable YAML sequences (1–20 steps):
cluster readiness check, Deployment/StatefulSet scale, Deployment restart, and
bounded readiness waits for Pods/Jobs/Deployments/StatefulSets/DaemonSets. Admins
manage definitions; cluster writers review/run. Reviews pin generation, UID and
content, dry-run mutations, encrypt full plans and require typed confirmation.
Each step is an operation checkpoint with cluster exclusivity, cancellation,
retry and history. Worker guards re-resolve the requesting user's current database
permissions before each action/wait. Template edits/deletion revoke further work.
No shell, arbitrary expressions/manifests, branching or schedules. Typed parameter
variables were added in the later milestone below.
Completed actions remain on later failure/cancellation; drift can require a fresh
review. Wait start times survive retry. Full definitions require audited reveal.

CRD migration certification requires native storagemigration.k8s.io/v1 resources,
with UID/spec/condition checks and retained diagnostics. Other active migrations
for the resource block approval. Cancellation requests deletion of only the
owned native job; accepted controller writes remain. Explicit rewrite-only
maintenance is separately named, requires one observable mirrored API server and
control-plane node, uses the already selected storage version, and always retains
old storedVersions with RewrittenUncertified output. It never certifies encoding
from a manual pass/discovery hash. Inventory caps are 5,000 objects/100 pages.
None conversion requires identical schemas. Native partial failures retain the
selected storage and writes; only native success permits history cleanup.
Status PUT must preserve full metadata: live testing found a minimal metadata
body erased ownership labels; this is fixed and covered by a realistic status fake.

Conversion operations configure an existing Service-backed TLS ConversionReview
v1 server, requiring current certificate-only PEM CA input, Service UID, selected
TCP port and Ready EndpointSlices. No arbitrary URL/ExternalName, private keys or
traversal paths. Configuration waits for a unique temporary short-name discovery alias in the
same spec update before probing, then removes that alias with observation. The
barrier observes API discovery before probing; it does not attest all HA backends. Existing
instances (up to 200) are probed via every served API and unchanged dry-run writes. Failure/cancellation attempts conditional restoration
of the prior spec; concurrent changes can block rollback. Zero-instance results
explicitly lack protocol proof. These features do not generate/deploy business
conversion logic or retire API versions. Encrypted plans/config stay out of public
operation parameters, logs, histories and shared query caches; worker API clients
are reused/closed per step. See `tests/test_advanced_automation.py`.

Automation validation: all 171 final backend regressions passed (workflow/CRD,
identity, orchestration and migration suites), along with Ruff/format and Mypy
for 169 files with untyped bodies checked in the new services/routes. The 29
frontend tests, type checking/lint and both production image builds passed.
Migration `0015` is applied locally; API, worker, scheduler and UI run the feature.
Real Keycloak browser/Celery/Fedora validation completed a four-step workflow on
a zero-replica fixture Deployment (no workload image pulls), operator/viewer
boundaries, CA/SAN-verified TLS ConversionReview v1 via a temporary scoped Service,
native storage migration/certification from v1 to v2 with UID/content retained,
a deliberately failing conversion server causing conditional restoration, and a
successful post-restoration protocol probe. The HTTP test server must parse the
request path separately from Kubernetes' timeout query parameter; earlier exact
URI matching falsely accepted the intended failure route. This was a fixture
issue, not evidence of stale converter caching. All live fixtures/review rows were
removed by UID. API-level/native-controller proof is distinct from reading etcd;
HA/multi-provider validation and arbitrary business conversion semantics remain
separate. Final publishable-file/application-log secret checks passed; private TLS
material and fixture state were removed. Both Fedora nodes and all 17 active pods
were Ready at final verification. Inspect the Git history for the recorded
automation milestone and any subsequent changes.


Command Center first stage (2026-11-23): Operations → Command center provides
reviewed, read-only summary commands: `kubectl get` for an explicit built-in
resource allowlist and `helm list`/`helm history`. Kubernetes syntax uses the
existing REST client (no kubectl executable); Helm uses the pinned private runner.
See `documentation/command-center.md`, `modules/command_center/service.py` and
`tests/test_command_center.py`. Reviews/results reuse the encrypted `0014` table;
no migration. The worker rechecks the original human's current permissions and
expiry; output/history are author-bound. Ordinary operation data contains only
execution metadata. Output is explicitly fetched outside the shared query cache.
The parser rejects arbitrary flags, Secrets/configuration, endpoints, kubeconfigs,
impersonation, files, shell syntax and mutations. Lists/output/network reads and
Helm execution are bounded; cancellation uses the existing operation engine.
The staged roadmap is in README: focused summaries first, then selected reviewed
mutations, then separately designed isolated interactive sessions. Broader CLI
compatibility, streaming and interactive shell access are not implemented here.
Validation: 112 final Command Center/Kubernetes/Helm backend tests passed; the
preceding shared regression run also passed identity, orchestration and advanced
automation cases (its two Command Center fixture failures were corrected and
rerun). Ruff/format and full Mypy for 172 files passed, with untyped bodies checked
in the new service/routes. Frontend type checks/lint, 29 tests and both production
image builds passed. Actual Keycloak operator browser/Celery/Fedora validation
passed review, typed confirmation, node-summary retrieval, edited-preview
invalidation, viewer denial and cross-author output isolation. Real pinned Helm
list passed. The user subsequently confirmed successful live Helm history
retrieval through Command Center on the Fedora test cluster; this closes the
initial history-validation gap (user-reported verification). Both Fedora nodes and all 17 active pods were
Ready afterwards; local platform readiness passed. API, worker, scheduler and
production UI run this slice. Publishable-file local-secret checks passed.
Read-only command history from the live drill is retained; no cluster workloads
were created or changed. Inspect Git history/status for this milestone and later
changes.


Command Center reviewed mutations (2026-11-24): supports Deployment/StatefulSet
scale (0–1,000 replicas), Deployment rollout restart and Helm rollback to an
explicit older successful revision. Parser remains a strict allowlist with no
shell, credentials/context flags, arbitrary files, hooks, force or deletion.
Reads retain cluster-name confirmation; mutations require target workload/release
name confirmation and display cluster, namespace, identity and intended changes.
Mode is selected from the stored review and uses `cluster.command.mutate`.

Kubernetes commands share `prepare_mutation`/`apply_mutation` with custom workflows:
review server dry-run, UID/content binding, repeat dry-run before mutation,
resourceVersion CAS and exact recovery marker/content recognition. Version 2
mutation fingerprints additionally bind UID and last-applied annotations omitted
from display diffs. Older pending mutation reviews require a fresh review; reads
and completed results remain usable. Admission drift
now prevents a custom-workflow write rather than only reporting a changed accepted
write; the regression assertion was updated accordingly. Results report Accepted,
not rollout readiness. Whole reviewed objects remain encrypted, never public logs.

Helm rollback reuses `HelmPlan` and the existing executor via `execute_plan` with a
final command guard. Current/target revision Secret contents and plan spec are
bound. Review displays target inventory and current resources absent from it.
Review/execution use Helm server simulation with hooks disabled. This does not
prove admission on every resource or all deletion effects; external Helm writers
must be paused, because revision checks do not fence them. Current human access,
review expiry and revision content are rechecked before mutation. Existing owned
revision recovery avoids repeating a completed rollback. Accepted changes remain
on failure/cancellation. Install/upgrade/uninstall remain on Helm management UI;
initial interactive sessions were subsequently implemented below. See `documentation/command-center.md` and
`tests/test_command_mutations.py`. No new migration is required.
Validation: 80 final mutation/workflow tests passed, including all new parser,
confirmation, encryption, UID/spec/admission drift, resourceVersion race,
StatefulSet, retry-after-acceptance, role revocation (queued and after dry run),
Helm history-content and review-error redaction cases. The earlier broad run
passed 209 backend cases; its obsolete admission-after-write expectation was
updated and passed in the final run. Ruff/format, Mypy for 173 files (untyped
bodies checked in command services/routes and shared workflow helpers), frontend
type checks/lint, 29 frontend tests and both production images passed. Built
backend and running frontend hashes match final source.

Actual Keycloak GUI/worker/Fedora validation passed typed target confirmation,
non-mutating Kubernetes review, scale/restart at zero replicas, stale-content
refusal, Helm server simulation without revision writes, and rollback of a new
isolated zero-replica chart from revision 2 to revision 1 creating deployed
revision 3. Viewer mutation review was denied. No fixture pods were started.
The UID-owned temporary namespace/release and private fixture reviews/plans were
removed; operation/audit history remains. Both Fedora nodes and all 17 active
pods were Ready after cleanup; platform readiness and publishable-file/log secret
checks passed. API, worker, scheduler and production UI run this milestone.
Inspect Git status/history for this milestone and subsequent work.


Interactive Command Center (2026-11-24): `sessions.py`, `session_models.py`,
`api/routes/command_sessions.py` and migration `0016` add author/tenant/project-bound
leases and tracked `cluster.command.session.prepare` operations. Platform-admin
access plus terminal/write/reveal permissions, explicit full-cluster acknowledgement
and typed cluster name are required. Operators retain reviewed commands only.
Ordinary management API paths hide/reject UUID-shaped session namespaces and
grants (`kubernetes/reserved.py`); generic pod exec and rendered Helm inventories
are also guarded. Session lifecycle handlers explicitly opt out after admin/author
authorization. The reviewed command runner retains bounded-response reads through
the guard. The interactive shell intentionally has cluster-admin access and bypasses per-change
reviews; it is for trusted administrators, not a hostile-code sandbox. User-created
resources/grants are not rolled back on session close.

Each session gets a unique restricted namespace, non-root read-only tools pod,
service account, owned grant, API-only NetworkPolicy and ephemeral credential
Secret. Only a short-lived TokenRequest bound to the pod UID is mounted, never the
parent client key/token; responses exceeding the requested expiry bound fail closed.
The supplied runtime image contains checksum-pinned kubectl 1.37.2/Helm 4.3.2;
`COMMAND_CENTER_RUNTIME_IMAGE` is required and must pin a trusted image digest.
`COMMAND_CENTER_KUBECTL_MINOR` must match that image; observed server skew >1 minor
or unknown versions are refused. Runtime CPU/memory/storage and input/output are
bounded. API-only egress requires a NetworkPolicy-capable CNI and limits external
Helm repository operations. No backend Docker socket or host-shell access is used.

Sessions are single-attach, at most 10 minutes, with a 60-second Ready attachment
window and 2-minute input-idle limit. Current auth/context/lease is checked every
5 seconds. Disconnect/cancellation writes durable Closing state under cancellation
shielding. Cross-replica advisory locks serialize provisioning/cleanup; row locks
preserve newly recorded UIDs and recheck reaper eligibility. Cleanup binds the
cluster's kube-system namespace UID, revokes owned grant subjects, and removes only
UID-owned grant/namespace objects, preserving finalizers. Closed requires observed
absence of both. Beat reaps every 10 seconds, including heartbeat abandonment after
20 seconds; unavailable targets retain cleanup-pending state for retry. Token expiry
and pod active deadline are independent backstops. Deletion, unregister and connection
changes are blocked until sessions are closed. Closed history cascades with cluster
unregistration. The original slice audited lifecycle metadata only; the later
opt-in encrypted output recording below supersedes its no-transcript limitation.
Provisioning never copies the parent key/token, and terminal content stays out of
ordinary logs.

See `documentation/interactive-command-center.md`, the reviewed runner guide and
`tests/test_command_sessions.py`. Local testing builds the public tools image and
preloads its digest on both pinned Fedora nodes; it is not published to a registry.
The ignored backend `.env` now enables that exact cached image. Other/new nodes need
a trusted registry image or the same preload. Migration `0016` is applied locally;
API, worker, scheduler and production UI run the session implementation. The real
Keycloak GUI/Pod exec drill passed kubectl nodes, Helm version/list, operator denial,
full target confirmation, grant/namespace cleanup and delegated-token revocation.
Closed validation leases/audit history are retained; no active validation grants or
runtimes remain.

Final validation: 189 targeted backend regressions passed (session leases, reserved
resource paths, reviewed commands/mutations, workloads/terminals, Helm, GitOps and
migration consistency). Earlier identity/orchestration/lifecycle regressions also
passed; the local-image setting required correcting the disabled-feature fixture
and the corrected session/migration suite passed. Ruff/format, full Mypy for 177
files with untyped new services/routes/reserved API bodies checked, frontend type
checks/lint, 29 frontend tests and all three production/runtime image builds passed.
Built backend and running frontend source hashes match final implementation.

Live Keycloak/Fedora checks additionally denied ordinary Secret/pod-detail/pod-exec
access to an active privileged runtime, verified actual browser-navigation cleanup,
confirmed signed-token expiry/Pod UID claims, and exercised the real beat/worker
cleanup task with an accelerated unattached lease. Final checks found no active
leases, runtime namespaces or grants, both Fedora nodes and all 17 active pods Ready,
healthy platform readiness, and no matched local secrets/JWTs in publishable files
or application logs. This is local Fedora validation, not HA/cloud/CNI certification.
Inspect Git status/history for this milestone and subsequent work.

Command Center distribution/recovery follow-up (2026-11-24): the manually
dispatched `.github/workflows/command-runtime.yml` publishes checksum-verified
amd64/arm64 tools to GHCR with a short-lived Actions package token and pinned
action commits. Publishing commit `b12f378`, run `45423664082`, produced public
`ghcr.io/sullivt3/kubernetes-platform/command-runtime@sha256:7393b4a2cf2247d624278ab19ddee1e3100069a023e9b4e043266da389614a20`.
Anonymous manifest access and direct CRI pulls on both pinned Fedora nodes passed;
Docker executed kubectl/Helm for amd64 and emulated arm64. The private backend
configuration and API/worker/scheduler now use this digest, superseding the earlier
preload-only limitation. Future nodes need registry access; no private pull token
is needed for this public tools image.

`scripts/check-command-recovery.py` passed five live scenarios with real timers:
SIGKILL API during browser attachment, worker/beat loss, real Redis pause during
close, interruption of a temporary registration's TLS pass-through connection,
and a binding finalizer. Durable Closing state survived outages; cleanup preserved
finalizers, revoked subjects before deletion and completed after recovery. The
delegated token lost authorization. Normal cluster connectivity and Fedora hosts
were not disrupted. The fixture registration/runtimes/grants were removed, native
processes restored, platform readiness passed and both nodes/all 17 active pods
were Ready. The 26 session/migration regressions passed. New local process logs
are in ignored `.tools/command-recovery/`; they use `python -m celery` rather than
the older CLI executable form. Do not run tests while this drill pauses Redis.
See `documentation/command-center-recovery.md` for the repeatable harness and
limits: single local replica/Fedora only, no HA/cloud/host-loss certification.
The feature extensions and two end-of-Phase-8 items in the roadmap remain planned.

Interactive extensions (2026-11-24): `command_center/access.py` and migration
`0017` add platform-admin-managed user/namespace assignments bound to cluster,
project and namespace UID. Operators receive a separate disposable runtime SA and
namespaced read-only Role/RoleBinding, with an explicit resource allowlist. Secrets,
logs, writes, RBAC, nodes, exec/attach, port forwarding, proxy and TokenRequests
are excluded. Grant/current membership is checked at start, preparation, attach
and heartbeat. Revocation commits Closing leases with assignment deletion and
queues owned grant/Role/runtime cleanup. Ordinary resource routing also reserves
UUID-shaped session Role/RoleBinding names. Full administrator sessions remain
acknowledged cluster-admin; broader platform operator permissions outside the shell
are unchanged. Existing cluster grants to authenticated SA groups can augment RBAC.

`command_center/repositories.py` adds admin-managed per-cluster public hostnames,
explicit per-session opt-in, public-only DNS checks, pinned host aliases and TCP443
NetworkPolicy rules. No general DNS is opened. Mixed/private/metadata/mapped answers
fail closed. Saving policy closes opted-in leases; worker/attach/heartbeat recheck
policy. This is an IP allowlist, not an HTTP hostname firewall: shared/CDN IPs may
serve other hosts. Private network targets/custom CA and stored credential copying
are excluded; full cluster administrators can deliberately alter network policies.
Real Fedora checks passed default internet denial, approved Bedag HTTPS index and
GHCR podinfo OCI chart downloads, metadata/unlisted destination denial and cleanup.
The original repository policy was restored.

`command_center/transcripts.py` and migration `0018` add explicit-consent terminal
output recording, off by default. Raw input events are not hooked, but TTY output
can echo commands/passwords and any printed Secret. Encrypt each frame before
browser delivery; recording failure closes the session. Bounds: 2MiB/4096 frames,
24h from session creation. Author/current terminal+reveal permissions or scoped
platform admin access govern audited no-store JSON export; metadata is paginated,
admin can include other authors, closed recordings can be deleted. Expiry denies
reads immediately; the ten-second session reaper purges expired ciphertext when
services return. Keep encryption keys for retained data/backups. Downloads/backups
have independent retention, and abrupt API loss can truncate output. All session
history/operation/audit payloads retain metadata only, except the separate encrypted
chunk table. Native live checks passed real recording, ciphertext persistence,
operator/viewer denial, export/deletion and real beat purge with an accelerated
owned expired recording. Validation recordings were removed; closed audit retained.

Scoped access passed 34 scoped/session/migration tests, 29 frontend tests and real
Keycloak/Fedora operator browser, delegated-token denial and admin revocation checks.
Repository/scoped tests passed 25 cases. The initial combined suite passed 56 tests;
the final shared regression suite passed 359 tests, followed by two additional
namespaced binding-finalizer/Role-UID cleanup tests. Full Mypy passed 180 files with
strict changed-module checks; Ruff/format, frontend type/lint/29 tests and both
production builds passed. Final real UI checks covered assignment/revocation,
operator confirmation/shell, repository policy/opt-in and Helm HTTPS download,
recording consent/status and JSON download/delete. Native dependencies and both
Fedora nodes/all 17 pods were healthy, with no active validation resources or
recording chunks; source hashes matched built backend/running UI. Private-secret
and JWT scans found no matches in publishable files or native/build/live logs.
See the interactive guide for exact validation boundaries. Migration `0018` is applied locally, native API/worker/beat
run the new backend; logs remain in ignored `.tools/command-recovery/`. The runtime
image digest is unchanged. The recovery harness now skips unrelated process lines
that cannot be parsed as shell arguments. Local Fedora evidence does not certify
HA, managed clouds, other CNIs or arbitrary cluster RBAC policies.

GitOps SSH source milestone (2026-11-24): `gitops/ssh_source.py` adds in-memory
Ed25519/ECDSA/RSA-2048+ key authentication with optional encrypted-key passphrases,
and an exact server public-key pin checked before client-key authentication.
`source.py` accepts explicit ssh:// URLs and common user@host:path URLs, preserving
SCP-relative versus explicit absolute paths (SCP URLs are retained rather than
normalized into absolute URLs). SSH username comes from the URL.
Administrators control new/changed host trust, private targets and custom ports;
operators may reuse existing trusted sources and rotate encrypted credentials.
Blank editing fields preserve the key/passphrase; URL changes require re-entry.
SSH credentials cannot be removed without switching to HTTPS. No schema migration;
GitOps existing encrypted credential JSON and generation/automation invalidation
are reused. Existing HTTPS Basic/Bearer behavior is preserved.

The bridge connects only to the DNS-pinned approved address and offers the key
only after host verification. Private key/passphrase never reach disk or child
environment/argv. Git's helper is a capability-authenticated binary loopback relay;
its destination/user/upload-pack command are fixed by the parent, without system
SSH, agents, SSH config, forwarding, password fallback or remote code execution
beyond upload-pack. Existing 120s/128MiB/output/manifest limits and cancellation
apply. Production loopback/metadata policy stays intact; unit loopback exceptions
exist only in explicitly patched fixture tests. Git 2.46+ and the existing Paramiko
dependency suffice. Host certificates/agents/Git write-back remain out of scope.

Live Keycloak/browser/private-address SSH fixture/Fedora validation passed encrypted
key/passphrase form submission, commit-pinned review, manual worker sync, credential
preservation and blank readback, wrong server-key refusal before auth, and actual
automatic reconciliation of a second commit. Test repository/server/key/application,
reviews and UID-owned Fedora namespace were removed; operation/audit metadata stays.
One interrupted attempt left a temporary namespace after a connection reset; it
was identified and removed with its exact UID. A clock jump expired a test JWT;
the identity regression passed on rerun, with no authentication behavior changes.
Final source hashes matched the built backend/running frontend. Platform readiness,
both Fedora nodes and all 17 active pods were healthy; no SSH fixtures remained.
Private credential/JWT/key scans passed, excluding only the unchanged nonparseable
fake-key marker in `test_cluster_lifecycle.py` from the key-header check.
Validation: 74 GitOps/SSH/automation/schema cases, 94 overlapping shared
SSH/identity/orchestration/HTTPS/schema cases, two focused policy/cancellation
cases and nine URL-validation cases passed. Mypy checked 181 files with GitOps
untyped bodies included; Ruff/format, frontend type/lint/29 tests and production
backend/frontend builds passed. RSA and Ed25519 encrypted/plain keys were exercised
through actual Git/SSH transfers, and a capability-less local relay connection was
refused before key use. See `documentation/gitops.md` for live evidence and limits. The subsequent GitOps integration milestone is recorded below.

## GitOps integrations — current handoff (2026-11-30)

The user authorized completing the remaining GitOps features, then explicitly authorized
committing and pushing the completed milestone.
Implemented: native Helm/Kustomize rendering; signed GitHub/GitLab/generic hooks;
registration, observation and reviewed refresh/sync/suspend/resume for existing Argo CD
Applications and Flux Kustomizations/GitRepositories. Installation remains separate;
Git write-back remains deferred. Typed workflow variables were added subsequently;
branching was implemented subsequently; schedules and other Phase 8 extensions still require direction. Full setup, examples and limits:
`documentation/gitops-integrations.md`; backlog `documentation/phase-8-remaining.md`.

Migration `0019` adds encrypted hook secrets, seven-day replay receipts and tenant/project
controller reservations. Beat purges old receipts even without deliveries. Public
`/api/v1/gitops/hooks/{id}` uses provider signatures instead of OIDC/CSRF; only already
approved automation can be scheduled. All other GitOps routes remain protected.
Controller writes require organization.manage, encrypted author-bound 15-minute reviews,
server dry-run, typed confirmation, scope/UID/spec/annotation guards and conditional patches.
Status-only resourceVersion changes do not invalidate a review; a fresh version test at
execution prevents concurrent overwrite. Durable markers/results make retries idempotent.
Use a separate review category so generic custom-resource actions cannot reuse these plans.

Native and controller modes reserve namespaces against each other, serialized by cluster
row locks. External registration rejects native apps and retained supported native-owned
workloads. Release requires the external resource to be absent, never strips finalizers
or deletes workloads. Argo uses a dedicated project with one repo/destination and explicit
safe kinds, no cluster grants or pruning. Flux uses local restricted SA/Role grants;
standard public discovery/trust-bundle reads are inspected and allowed, broad grants rejected.
Source refresh rechecks known consumers. Controller credentials remain externally managed.

Rendering uses pinned Helm 4.3.2 and kubectl 1.37.2/Kustomize 5.8.1, isolated homes/envs,
empty kubeconfig and bounded private trees/output. Vendor exact Helm dependencies/lock;
remote Kustomize bases/plugins and symlinks are refused. Existing encrypted native reviews,
ownership, automation and guarded pruning remain authoritative. Backend image installs both
tools; local dev-env adds `.tools/kubectl/bin`; installer supports Linux/macOS amd64/arm64.

Live Argo CD 3.6.3 and Flux 2.9.6 passed real delivery, drift repair, suspend/resume,
source-failure and guarded release/retention checks on disposable Kind Kubernetes 1.37.0,
with smart-HTTP Git fixtures and a separate temporary database. Test controllers were
removed with the disposable cluster; Fedora was not modified. This is local integration
evidence, not production/HA certification. Nonsecret results: ignored
`.tools/gitops-validation/controller-results.json`.

Final validation: 68 focused GitOps/rendering/automation/schema checks, 49 native/SSH
regressions and an overlapping 65-case shared custom-resource run passed; full Mypy
185 files, strict GitOps/routes 15 files, Ruff/format, frontend type/lint/29 tests and
both production builds passed. Packaged source hashes matched the checkout. Browser
checks used real OIDC/Fedora for forms, webhook proxy/auth and viewer restrictions;
controller confirmation UI used isolated browser fixtures. Temporary app registrations
were removed. Migration 0019 is applied locally. Native PIDs: API 5498, worker 5499,
beat 5500; UI image `kplatform-frontend-checks:phase8-gitops-integrations`, backend
verification image `kplatform-backend-checks:phase8-gitops-integrations` (local only).
Both Fedora nodes and all 17 active pods were Ready. Implementation was validated
locally before the user authorized publishing this milestone.

## Typed custom workflow inputs — current handoff (2026-11-30)

The user requested the next feature after the GitOps milestone: typed variables only.
Branching was subsequently authorized and implemented; see its handoff below.
Schedules, extra actions and secret inputs still require direction.
The user subsequently authorized committing and pushing this completed feature.

`custom_workflows/inputs.py` now owns concrete Step validation, bounded template steps,
variable schemas, document parsing and data substitution. `service.py` re-exports
Step/Document/parse_document for existing callers, preserving shared Command Center
mutation helpers. Existing literal workflows and empty-body review requests remain
compatible; definitions still use encrypted JSON and migration head remains 0019.

Up to 32 named string/integer/boolean inputs support defaults, required flags, enums,
numeric/string bounds and labels/descriptions. References `${{ inputs.name }}` can
fill namespace/name, scale replicas and wait timeouts. Actions/kinds stay literal;
references in ignored parameters are refused. Whole references preserve types;
embedded name/namespace references stringify primitives once. No expression/shell,
recursive expansion, environment lookup, null/object/list values or secret inputs.
Declared inputs must be used. Input strings max 253, enum max 32; source YAML stays
128 KiB/20 steps. Existing Kubernetes name/namespace/action bounds apply after resolution.

Writer-only audited POST `/{workflow_id}/inputs` returns generation and non-secret
schema/defaults (not full YAML). Variable reviews must send the loaded generation
and `inputs`; stale schemas are rejected. Resolved inputs and concrete steps are
sealed into the existing review payload. Public summaries/history show input names
and existing action parameters, not a raw input map. Run accepts only review ID and
confirmation, rejecting overrides. Workers/retries never resolve inputs again;
existing UID/content, generation, revocation, checkpoints and cancellation guards remain.

The UI adds a variable example and dynamic run fields, default reset and validation.
Schema/draft data remain in component state outside shared caches/storage. Changing
an input clears review/confirmation; editing after submission cannot change queued
work. Readers cannot load input schemas or see run controls. Full YAML reveal retains
its separate audited permission gate. Inputs are explicitly non-secret: resolved
resource names/replica counts appear in reviews/history. Future credential actions
need a separate secret reference/input design.

Validation: combined workflow/input/Command Center/schema suite 124 passed, plus
34 final typed-input cases after restricting ignored parameters. Frontend 40 tests,
type/lint, Ruff/format, full Mypy 186 files and strict changed modules passed.
Both production images built; packaged source matched the checkout. Real OIDC/UI
created a variable workflow, checked integer/boolean/default handling, invalidated
an old review on edit, required typed confirmation and completed three worker steps
against disposable Fedora Deployments. Changing the draft to two replicas after
submission left the reviewed Deployment at one; the unselected target stayed zero.
Viewer schema access/controls were denied. See `documentation/custom-workflows.md`.
Local result artifacts: ignored `.tools/workflow-input-validation/`.

Local API PID 7937 and worker 7938 run the new code; beat 5500 is unchanged. UI and
backend verification images use tag `phase8-workflow-inputs` (local only). Test definitions
and the dedicated UID-bound namespace are removed after live checks; final readiness
and cleanup evidence are in the ignored result directory. No user workloads or host
configuration were changed. Branching was subsequently implemented as recorded below.

## Custom workflow branching — current handoff (2026-11-30)

The user authorized completing workflow branching. It is implemented and validated;
the user subsequently authorized committing and pushing it with scheduling.
Workflow scheduling was subsequently implemented (see below).
Additional actions and secret inputs still require direction.

`custom_workflows/conditions.py` defines strict nonrecursive input/earlier-result
predicates (`eq/ne`, integer ordering, flat all/any up to eight). Explicit or generated
step IDs are unique and backwards-only. Result fields are allowlisted; skipped
sources have only status and missing comparisons are false even for ne. Failures
halt the run rather than selecting a failure fallback. All inputs are checked upfront.

`branching.py` reviews feasible correlated paths using bounded integer regions,
separate simulated snapshots and existing mutation dry runs/identity guards. Limits:
32 paths, 128 regions, 128 dry runs, 4 MiB clear plan, 30 seconds between API calls.
Encrypted branch_plan=2 payloads freeze conditions/inputs/variants; linear old plans
remain compatible. Decisions are locked/journaled before action and never reevaluated
on retry. Terminal outputs and final counts survive checkpoint/recovery gaps.
No database migration; head stays 0019. Restart API/worker and replace UI to deploy.

The common executor supports explicit StepSkipped outputs/checkpoints; retry retains
skips and their outputs. Existing cancellation, revocation, generation/target/content
checks and accepted-write recovery remain. Reviews show predicates/path counts;
history shows safe decisions/results. No full workload or raw input map is exposed.
Condition constants/results are public non-secret metadata. See the full condition
syntax, recovery rules and limits in `documentation/custom-workflows.md`.

Validation: 178 combined backend tests (including 28 branching cases), 43 frontend
tests, type/lint, Ruff/format, full Mypy 188 files and strict checks 10 files passed.
Both production images built and packaged source matched. Live OIDC/Fedora tested
both branch paths, an alternative mutation and common join, failed fixture wait
then successful retry with earlier checkpoints unchanged, frozen inputs despite
form edits, and viewer history/schema/run boundaries. Disposable definitions and
UID-owned namespace were removed normally; both nodes and all 17 original active
pods Ready. No user workloads or host settings changed. Local evidence is in ignored
`.tools/branching-validation/`; broader providers/HA still require their own checks.

Native API/worker/beat PIDs are 1928/1929/1930 after the interruption reboot recovery.
Current UI and backend verification images use `phase8-workflow-branches` (local only).
Local PostgreSQL/Redis/Keycloak and site are healthy. Prior typed-variable process
IDs/image tags above are historical. Source hashes and cleanup evidence are saved
in the ignored validation directory.

## Workflow scheduling — current handoff (2026-11-30)

The user authorized workflow scheduling after branching. It is implemented in
`custom_workflows/scheduling.py`, the shared workflow service, schedule API routes,
Celery beat/task wiring and `frontend/features/custom-workflows/schedule.tsx`.
Migration 0020 adds a scoped unique schedule per workflow, encrypted approved inputs
and target identities, explicit approving user, revision and durable UTC cursor.
Daily/weekly rules choose HH:MM, IANA timezone and ISO weekdays. Spring gaps skip;
autumn folds run once. Python tzdata is packaged for hosts without zoneinfo files.

Enabling/replacing/resuming requires current organization.manage and clusters.write,
a fresh unused administrator-authored workflow review, matching generation/revision,
explicit recurring-action acknowledgement and typed workflow name. Recurring
policy is separate from the 15-minute manual review. Inputs and target UIDs stay
frozen. Each occurrence first rechecks current administrator authority and builds
a fresh bounded dry-run plan against current content, refusing recreated targets.
The original generation and narrow action catalog remain authoritative.

`cluster.custom_workflow.scheduled` prepends a durable review step, then uses the
same action executor, branch journal and checkpoint recovery. A retried preparation
reuses its already persisted review. Pause/replacement invalidates old revisions;
permission loss, disabled users, edits/deletion stop further actions. Accepted
changes remain. Existing reviewed expiry/content/admission checks still apply.
A failed/cancelled run does not revoke otherwise-valid future recurring authority;
pause before troubleshooting if desired. Retrying runs is explicit via Operations.

Beat `workflows.schedule` scans every 30 seconds. Cursor update and operation
submission commit together; row locks, slot idempotency and cluster exclusivity
prevent duplicate/overlapping runs. Busy slots and occurrences over two minutes
late skip without catch-up. An unprepared queued run also has a two-minute start
window; persisted prepared runs can recover with their original reviewed plan.
Broker failures retain pending operations for normal recovery, without duplication.
Public schedule metadata/history contains no frozen input map or target payloads.
Scheduling does not authorize arbitrary cron, parallel execution, secret inputs
or more action types. See `documentation/custom-workflows.md#recurring-schedules`.

The user authorized committing and pushing branching and scheduling after validation.
Next backlog item is
additional workflow actions: select actions with the user before implementation.

Scheduling validation: 31 final scheduling/schema checks passed; all 178 shared
workflow/input/branching/Command Center/orchestration/schema regressions also
passed in the combined run. One new test initially lacked an import and passed
in the corrected final suite. All 43 frontend tests, type/lint, Ruff/format, full
Mypy 189 files and scheduling Mypy with untyped bodies checked passed. Both final
production images built and source hashes matched. Real Keycloak/UI/Fedora waited
for Celery beat to submit a timed occurrence: fresh review, selected scale/wait
path, skipped alternative and frozen replica count despite draft edits all passed.
Pause and fresh-review reapproval passed; viewer/operator schedule read access,
hidden approval controls and pause denial passed. Definitions/schedules and the
UID-owned namespace were removed normally; both nodes and all 17 active pods Ready.
Evidence: ignored `.tools/scheduling-validation/`. No host/user workload changes.

Migration 0020 is applied locally; timezone dependency installed. Current native
PIDs: API 4215, worker 4216, beat 4217. UI and backend verification images use tag
`phase8-workflow-scheduling` (local only). Earlier process IDs/tags are historical.
Final site/API readiness passed; local PostgreSQL/Redis/Keycloak remain healthy.
The temporary rollback UI container from this milestone was removed after checking
the final image. Both milestones were validated locally before publication was authorized.

## Reviewed Deployment rollout undo — current handoff (2026-11-30)

The user authorized the suggested next workflow action: reviewed Deployment rollout
undo. Do not start later remediation, conversion services or observability items
without direction. The user authorized committing and pushing this milestone
after validation.

`custom_workflows/rollout.py` implements bounded owned ReplicaSet history, strict
previous-revision selection, pinned source UID/ownership/revision/template hash,
revision-counter normalization and mandatory Deployment rollout verification.
`resource.rollout_undo` requires Deployment, explicit positive integer revision and
1–600 second timeout. Typed references support revision/timeout; replica overrides
are refused. Review, content CAS, server dry runs and typed confirmation retain
existing guards; only the historical pod template replaces current content, with
pod-template-hash removed. Replicas/selector/other settings remain unchanged.

New shared reviewed mutation payloads use hash_version 3. It excludes only the
Deployment controller's top-level revision annotation beyond existing volatile
metadata, and preserves its current value on write. Version 2 remains compatible;
unversioned plans still fail closed. Command Center reuses this helper; no new
Command Center command syntax is introduced. Readiness checks observed generation,
updated/available replicas and old replica termination. Previous-generation failure
conditions wait for controller observation. Failure, timeout, cancellation, edits
and revocation stop later work, retaining accepted changes and the original timer.
Retry recognizes accepted content/marker and does not reread renumbered history
or write another undo. Branch results expose accepted/ready, not arbitrary fields.

Schedule approval also pins source ReplicaSet UID/template hash. Rollback advances
history; the originally requested revision can cease to exist, so later occurrences
fail rather than follow a different source. New approval is required to change it.
No database migration; head stays 0020. Restart API/worker and update UI to deploy.

The editor offers a rollout undo template. Its typed run form includes searchable
namespace/Deployment/revision selection using audited no-store writer-only POST
`/clusters/{id}/custom-workflows/deployment-history`. History returns safe revision
metadata/eligibility, no raw templates/env/change-cause. Input schemas include
non-secret action names to enable the helper. Viewers retain scoped run history,
without schema/lookup/run controls. Full templates/plans stay encrypted.

See `documentation/custom-workflows.md#reviewed-deployment-rollout-undo` for syntax,
compatibility, revision/history and scheduling limitations. Local evidence is kept
in ignored `.tools/rollout-undo-validation/`. Further actions remain individually
selected; roadmap order 13 records this first action rather than an unlimited catalog.

Rollout undo validation: 37 final rollback/schema tests and 250 shared backend
regressions passed (schema coverage overlaps). Early test-harness issues were
corrected in the final suite. All 43 frontend tests, type/lint, Ruff/format, full
Mypy 190 files and final rollout-module checks with untyped bodies checked passed.
Both production images built; packaged source matched. Real OIDC/UI/Fedora verified
searchable namespace/Deployment/revision choices and typed confirmation, accepted
rollback from revision 2 to revision 1's template, deliberate one-second wait failure,
then successful retry after readiness with the accepted marker/content unchanged.
The controller renumbered source/current revision to 3; replica count stayed one.
Viewer lookup was denied and writer controls hidden; operator safe lookup worked.
Test definitions and UID-owned namespace were removed normally. Both nodes and all
17 original active pods Ready; no user workload or host changes. Broader provider/HA
certification remains separate. The user subsequently authorized publication.

Current native PIDs: API 5368, worker 5369, beat 5370. UI/backend verification images
use `phase8-workflow-undo` (local only). Earlier PIDs/tags are historical. Local
site/API readiness and PostgreSQL/Redis/Keycloak health passed. The temporary
rollback UI container created for this milestone was removed after validation.
Evidence and source hashes: ignored `.tools/rollout-undo-validation/`.

## Reviewed Deployment image updates — current handoff (2026-11-30)

The user authorized the suggested next workflow action: single-container Deployment
image updates. Later actions, automatic rollback and additional remediation remain
separate. The user authorized committing and pushing this milestone after validation.

`custom_workflows/images.py` validates bounded explicit tagged/SHA-256 image references,
regular-container selection and safe before/after summaries. `resource.set_image`
requires Deployment, exact container name, image string and 1–600 second timeout.
URLs, credentials, wildcard/init selection, implicit tags, malformed references,
other kinds and replica/revision overrides are refused. Image strings max 253 and
container names max 63; typed input references are resolved and validated at review.
Repository paths are lowercase; explicit tags, tag+digest, IPv4/IPv6 registries and
ports 1–65535 are supported. Only lowercase SHA-256 digests are in this first slice.

The existing v3 mutation dry-run/CAS/identity guards change only the selected image
and tracking marker, retaining replicas, sidecars, init containers, args/env, strategy,
service account, pull policy and pull secrets. `rollout.wait_ready` is shared with
undo, preserving old undo timer keys/results and adding image-specific timer keys
and safe result metadata. Both actions verify new-generation observation, updated/
available replicas and old replica termination; stale failures wait for observation.
Accepted marker/content make retry resume verification without repeating the write.
Cancellation/failure retain accepted changes. Matching image references verify
readiness without a new pod template/rollout; repeated scheduled runs remain safe.

Schedules freeze generation, Deployment UID, container/image inputs and recheck
current administrator authority with fresh plans. Tags remain mutable registry
references; choose digests for immutable content. Management never fetches a registry
or installs credentials, and successful dry run is not a pull/readiness guarantee.
Zero desired replicas provide no pull proof. No auto rollback or extra command syntax.

The editor has an image-update example, searchable namespace/Deployment/container
choices and before/after reviews across reachable branch paths. Audited no-store
writer-only POST `/clusters/{id}/custom-workflows/deployment-containers` returns
regular names and bounded current image identifiers, with other template content
withheld. Viewer controls/lookup stay denied; scoped history remains readable.
Image references are non-secret metadata. Full desired objects/input maps stay encrypted.

No database migration; head stays 0020. Restart API/worker and update the frontend.
See `documentation/custom-workflows.md#reviewed-deployment-image-updates` and ignored
`.tools/image-update-validation/` for the feature's scope/evidence. Later workflow
and remediation actions still need selection; do not start the end-of-phase items.

Image-update validation: 345 combined backend checks passed, covering the new
image action and shared undo, branches, inputs, schedules, Command Center mutations,
orchestration and schema. All 43 frontend tests, type/lint, Ruff/format, full Mypy
191 files and image/rollout checks with untyped bodies checked (2 files) passed.
Both production images built; packaged source matched. Real OIDC/UI/Fedora verified
searchable target/container choices, invalid-image refusal, before/after review,
review invalidation, typed confirmation and frozen image despite later form edits.
A tag-to-cached-digest change affected only api; sidecar and all other spec fields
stayed unchanged. A deliberate one-second wait failed after acceptance, then retry
succeeded without a new write/content/marker/revision. A matching-image run verified
readiness without a new rollout revision. Viewer lookup/controls denied; operator
lookup/controls worked. Definition and UID-owned namespace removed normally; both
nodes and all 17 original active pods Ready. No user workload or host changes.

Current native PIDs: API 6543, worker 6544, beat 6545. UI/backend verification image
tags: `phase8-workflow-images` (local only). Earlier PIDs/tags are historical.
Final site/API readiness, data services and source hashes passed. The temporary
rollback UI container created for this milestone was removed after validation.
Evidence: ignored `.tools/image-update-validation/`. The user subsequently authorized publication.

## Reviewed CronJob-to-Job execution — current handoff (2026-11-30)

The user authorized running a Job from an existing CronJob and waiting for completion.
This adds `resource.run_job` with explicit `kind: CronJob`, source namespace/name and
1–600 second timeout. No command/image/template overrides or migration; head stays
0020. Do not start other workflow/remediation/observability items without direction.
The user authorized committing and pushing this milestone after validation.

`custom_workflows/jobs.py` freezes source UID/content and Job template, chooses a
fixed `kwf-<32hex>` Job name, server-dry-runs creation, and binds exact desired state.
Only standard Job defaults and auto selector/label values proven to refer to that
Job's UID/name are normalized. Manual/explicit selectors, reserved markers, Indexed
jobs, external controllers, per-index backoff/success policies and suspended Job
specs are refused. A suspended CronJob schedule may still be used for a manual run;
source schedules/templates are never patched. Labels/annotations and supported Job
spec settings are inherited, with source owner reference and workflow tracking.

A locked durable creation record is stored before a create attempt. An operation
step sends at most one real Job POST. Lost responses can adopt the exact owned Job;
recorded UID prevents replacements. If absent after an attempt without a recorded
completion, fail closed and require a fresh review, including a crash before the
POST was actually sent. Terminal completion/results persist before checkpoints,
so later TTL/history cleanup does not erase an already recorded success. Failed
Jobs report the same failure on retry; timeouts/cancellation retain accepted Jobs
and the original timer. No automatic deletion, recreation or business compensation.
Job/Pod retry policies can still repeat application side effects; this is not an
exactly-once guarantee for application code. Kubernetes transport disables retries.

Completion requires Complete=True and no reported active/terminating pods; failed
conditions stop the run. New accepted/completed branch fields and a validated safe
job_name are recorded. Static false branches do not read/create source Jobs. Cluster
operation exclusivity remains. Forbid/Replace refuse existing active owned Jobs,
never replace them, and refuse incomplete active lists beyond 1,000 objects. The
independent CronJob controller/direct workload actions do not share an atomic lock.

Recurring authority pins source UID/template hash and inputs/generation; each new
occurrence creates a distinct reviewed name while retries keep the existing one.
Edited templates require new approval. Permissions, schedule/definition changes,
expiry/start windows and revocation retain existing per-action checks.

The editor offers a Job-run example and searchable namespace/CronJob choices.
Audited no-store writer-only POST `/clusters/{id}/custom-workflows/cronjob-template`
returns safe execution/cleanup limits, not commands/env/template YAML. Review and
history show planned Job names and a Jobs link without claiming those Jobs exist.
Viewer lookup/run controls remain denied; scoped history is readable. Inspect the
source through the existing CronJobs page before approving template execution.

Validation: 381 combined backend tests (36 Job-specific), 43 frontend tests,
type/lint, Ruff/format, full Mypy 192 files and Job-module checks with untyped bodies
checked passed. Both final images built and source hashes matched. Real OIDC/UI/
Fedora proved one-second timeout then successful completion retry using the same
Job UID/content (one Job), terminal failed Job retry without another create (two
Jobs total), frozen source despite draft edits, unchanged CronJob specs and viewer/
operator controls. Real server dry run checked selector/default normalization.
A final review-only browser check proved planned-name history/link with no new Job.
Test definitions and UID-owned namespace were removed normally; both nodes and all
17 original active pods Ready. No user workload/host changes. Broader provider/HA
checks remain separate. Evidence: ignored `.tools/job-run-validation/`. See
`documentation/custom-workflows.md#reviewed-job-execution-from-a-cronjob` for limits.

Current Job-run runtime: API PID 8686, worker 8687, beat 8688; UI/backend verification
images use `phase8-workflow-jobs` (local only). Earlier PIDs/tags are historical.
Final API/UI readiness returned 200; PostgreSQL/Redis/Keycloak are healthy. The first
post-restart probe raced API startup and returned a proxy connection error; after
startup, direct/proxied readiness and the workflows page all passed. Backend source
hashes matched 192 packaged files and the final running frontend matched source.
The temporary rollback UI container created for this milestone was removed after
validation. The user subsequently authorized publication.

## Approved Deployment restart remediation — current handoff (2026-11-30)

The user selected the suggested next runbook: human-approved stateless Deployment
rolling restart. Implement only this milestone; further runbooks, conversion-service
generation and end-of-phase observability remain separate. The user authorized committing and pushing this milestone after validation.

`kubernetes/remediation_restart.py` adds `cluster.remediation.restart_deployment`,
with durable separate episodes and encrypted mutation plans in migration **0021**.
Policy extends existing JSON with `replace_pods` (default true),
`restart_deployments` (default false), `restart_attempts_per_day` (default 2, 1–5),
and `restart_timeout_seconds` (default 120, 30–600). The existing minute scanner
runs enabled detectors only; it never mutates Kubernetes. Existing policies retain
pod replacement. Config edits revoke active restart observations/authority.

Eligibility requires an explicitly allowed non-system namespace, stable Deployment
with >=2 stateless replicas, exactly the current owned ReplicaSet/pods, Ready sibling,
sustained repeated failure, zero maxUnavailable and positive maxSurge. All affected
pods/template pass existing host/privilege/local/persistent-volume exclusions;
ephemeral debug containers are refused. API/all nodes must be Ready before writing.
**Matching PDBs are refused:** Deployment rolling updates bypass eviction protection.
PDB-aware individual pod eviction remains distinct. Inventories are bounded and
incomplete reads fail closed. List item TypeMeta is normalized before hashing;
real Kubernetes omits apiVersion/kind that an individual object GET supplies.

Observations reset for content/identity changes or >3-minute gaps. Proposals expire
in 15 minutes; >3-minute-old observations cannot be approved. Typed confirmation
uses namespace/Deployment. Admin and cluster-write authority are checked at approval
and again before worker actions/waits. Both runbooks share a Deployment cooldown;
restart approvals reserve a rolling daily budget, including failed/cancelled/revoked
approvals. Retries reserve no new attempt. Current policy/grants/cancellation apply.

Shared v3 dry-run/CAS helpers change only restart timestamp/tracking marker. The
new optional `before_write` hook commits a durable write-attempt flag immediately
before the real PUT. Retry only adopts exact owned accepted marker/content; an
uncertain earlier attempt without that proof refuses another write, including a
crash before sending. No new timestamp or automatic rollback/repeat. Original
rollout timer persists; new generation, updated/available replicas and old replica
termination determine recovery. Cleared conditions skip without claiming recovery.
Failures retain accepted Kubernetes changes and direct manual investigation.

Alerts UI separates policy toggles and restart history from existing pod replacement;
admin review requires typing namespace/Deployment. Viewer/operator history is safe
and readable, while configuration/approval/dismiss/retry remain denied. API exposes
counts/identities/statuses, not raw templates/env/desired plans. See
`documentation/monitoring.md#approved-deployment-restart-runbook` and roadmap order 14.

Live OIDC/UI/Fedora recovery passed on a UID-owned two-replica BusyBox fixture:
one pod-name-scoped ConfigMap failure caused real CrashLoop restarts, then the
continuous detection window, typed approval and real worker rolling recovery passed.
A matching PDB was refused without restarting. Viewer/operator approvals were
403 and controls hidden; duplicate approval returned the same operation. Initial
live approval correctly refused a hash mismatch; normalization of omitted list
TypeMeta fixed it and the repeat passed. Original persisted policy restored exactly,
namespace removed normally; both nodes and all 17 original active pods Ready.
No host/user workload changes. Broader provider/HA certification remains separate.

Validation: 285 shared backend regressions passed. After the final conservative
write-attempt and list-TypeMeta fixes, all 101 final remediation/shared mutation/
schema checks passed (39 restart cases; coverage overlaps the earlier suite).
All 43 frontend tests, frontend type/lint, Ruff/format, full Mypy 193 files and
restart-module checks with untyped bodies checked passed. Both final production
images built. Tests used only the isolated database/Redis; live drill details above
remain separate evidence. Initial fixture omissions and the live TypeMeta mismatch
were corrected in the passing final checks.

Migration 0021 is applied locally. API PID 10978, worker 10979, beat 10980.
UI/backend verification tags: `phase8-remediation-restart` (local only). All 193
packaged backend source files and running frontend feature sources matched. API,
proxy/UI readiness returned 200; PostgreSQL/Redis/Keycloak healthy. Only the rollback
UI container created for this milestone was removed. Evidence is ignored under
`.tools/remediation-restart-validation/`. Earlier process IDs/tags are historical.

## Generated CRD conversion services — current handoff (2026-11-30)

The user asked to complete remaining CRD work and selected **explicit reversible
mappings with a sample CRD**. Roadmap item 15 is implemented within that contract.
Do not start external notifications/host-loss recovery without direction. The user authorized committing and pushing this milestone after validation.

`kubernetes/conversion_service.py` generates encrypted reviewed plans and registers
`cluster.crd.conversion_service`. The dependency-free `conversion_runtime/server.py`
is mounted with its compiled contract from an immutable ConfigMap onto a reviewed,
digest-pinned official Python image. No image publication or arbitrary code/expression
execution is involved. Source/contract SHA-256 and image provenance are reviewed;
audited source downloads contain frozen source/contract/public CA, never private keys.
Existing CustomResourceReview storage is reused; no migration, head remains **0021**.
Shared `reviewed_operations.persist` can accept a preallocated review ID to bind
immutable resource annotations to the actual encrypted review row.

Supported generation is exactly two declared versions, <=32 explicitly bijective
scalar spec fields, compatible types/constraints/nullable/default/requiredness and
unchanged other schemas. Nested/array/arbitrary business transformations and lossy
conversions are refused. Kind/metadata/status/order/UIDs remain unchanged; absent
optional values stay absent and Kubernetes supplies declared defaults. Unknown or
invalid inputs fail the whole bounded batch. Sample Message CRD/mapping live under
`infrastructure/conversion/`. External application converters remain supported
through the existing separate Service-backed conversion configuration workflow.

Runtime uses TLS 1.2+, ConversionReview v1, 1 MiB/100-object limits, eight handlers,
socket timeouts and static sanitized failures. It logs no payloads, makes no outbound
calls, mounts no Kubernetes credential, and runs non-root with read-only root,
capabilities dropped, RuntimeDefault seccomp and resource limits. Deployment offers
1–3 replicas, zero unavailable and positive surge. Source/TLS assets are immutable.
The CA key stays encrypted in platform storage; only serving keys reach pods.

UI under Configuration → Custom resources → revealed managed definition supports
reviewed install, scale, 90-day serving renewal, explicit installed-revision rollback
and reference/UID/content-guarded removal. One-year CA renewal uses a parallel Service
and a **separate reviewed CRD cutover**, retaining the old endpoint for conditional
configuration rollback. Deployment itself never enables conversion or migrates storage.
Installed converter inventory exposes safe certificate expiries and reviewed orphan
cleanup after CRD removal. Interrupted installs can select their original install
review for cleanup. Namespace/definition identity, current grants, cancellation,
complete inventories, reference checks and deletion preconditions apply throughout.
No force deletion/finalizer removal. Accepted resources remain on failure/cancel.
Durable per-resource write intent adopts exact accepted content on retry and refuses
another write when an earlier uncertain result is absent. Recorded Deployment/Service
UIDs and retained-asset UIDs are checked across later reviews, not just within one
operation. Explicit original-review cleanup can bind an unacknowledged created
resource for deletion, while ordinary actions reject uncertain/replaced identities. Original wait timer persists.

Real Kubernetes list items omit type metadata; retained ConfigMap/Secret list items
are normalized before hash comparisons. Provisional Service dry-run IPs must never
be sent as actual allocations: clusterIP/clusterIPs are excluded from service hashes
and omitted from creation, while real Service UID, selector/ports/type and other
behavior remain bound. Deployment UID is guarded separately from content because
new reviewed manifests have no UID. Strict dry-run default handling refuses injected
privilege/sidecars. Tests cover these live-discovered distinctions.

Live Keycloak/UI/Celery/Fedora passed typed deployment, audited source/public-CA
reveal, separate configuration, actual writes/reads through both versions, unchanged
UIDs/values/defaults, a two-instance Verified probe, scale, renewal, installed rollback,
reference-protected removal and viewer/operator mutation denial with hidden controls.
A parallel fresh-CA Service cutover retained readable existing objects, then old-service
removal, UID-bound instance deletion, empty CRD removal and UI-reviewed orphan cleanup
passed. Initial strict review/install/cleanup attempts exposed TCP-default, provisional
IP and list-TypeMeta cases; corrected repeat validation passed. Only the two UID-owned
fixture namespaces/definitions/instances/resources and 21 encrypted fixture review rows
were removed; test operation history remains. No host/user workload changes.
See `documentation/generated-conversion-services.md` for full limits. Broader HA/
provider certification, arbitrary application semantics, storage certification and
API-version retirement remain separate; do not infer them from this fixture.

Validation: 199 shared regressions passed during development, then 137 CRD/schema
checks passed after live-default/allocation fixes. Final identity/runtime coverage
passed 35 converter checks plus two targeted lost-Service/Deployment-ack cleanup
cases (37 converter cases; coverage overlaps earlier suites). All 43 frontend
tests, type/lint, Ruff/format, full Mypy 196 files and strict checks of both new
modules passed. Both final images built; packaged sources matched. After the UID
tightening, a fresh complete UI/Fedora install/conversion/renewal/rollback/CA-cutover/
removal/orphan-cleanup drill passed again. Both nodes and all 17 original active
pods are Ready; final API/proxy/UI returned 200 and test services are healthy.
The temporary rollback UI container created for this milestone was removed.

Current local API PID 14486, worker 14487, beat 14488. UI/backend verification tags
are `phase8-conversion-service` (local only). Packaged backend source matched all
196 files and running frontend feature sources matched. Evidence is ignored under
`.tools/conversion-service-validation/`. Earlier process IDs/tags are historical.

## Local development and checks

Database credentials have no shared default. Set `DATABASE_URL` explicitly and
supply `POSTGRES_PASSWORD` to the development Compose stack from private local
configuration. GitHub secret scanning and push protection are enabled. A redacted
history audit found only dummy bootstrap-token fixtures, with no matches for the
generated local secrets. The former development database default was removed
from the current tree; historical commits were not rewritten.

Use `README.md` for full setup. Required tooling: Python 3.12+, Node.js 20.9+ (developed with Node 24), Docker for PostgreSQL/Redis, and installed project dependencies.

From the repository root, start development data services:

```sh
docker compose -f infrastructure/deployment/docker-compose.yml up -d
```

Backend setup uses a virtual environment, `pip install -e ".[dev]"`, `backend/.env`, an encryption key generated with `python -m app.cli generate-key`, and `alembic upgrade head`. Never commit real `.env` files or keys. For OIDC setup, use `documentation/enterprise-administration.md`; the example environment file is incomplete for that configuration.

Run from `backend/` with its environment active:

```sh
uvicorn app.main:app --reload --port 8000
celery -A app.orchestration.celery_app worker --loglevel=INFO --pool=threads --concurrency=4
celery -A app.orchestration.celery_app beat --loglevel=INFO
```

These are separate processes. Start the frontend with `npm install` then `npm run dev` from `frontend/`. Its server proxies `/api/*` to `BACKEND_URL` (default `http://localhost:8000`).

Backend checks, from `backend/`:

```sh
pytest
ruff check app tests
ruff format --check app tests
mypy app
```

**Backend tests use real PostgreSQL and Redis.** The test fixtures recreate the public schema and truncate tables in the test database. Check the test URL/environment and use a dedicated disposable test database, never development or production data. See `backend/tests/conftest.py`.

Frontend checks, from `frontend/`:

```sh
npm run typecheck
npm run lint
npm test
npm run build
```

For runtime verification, `python -m app.cli check` verifies dependencies; the UI's **Run platform self-check** exercises the operation pipeline. Report exactly which checks ran and their results. At the familiarization snapshot, dependencies were absent and Node/npm, Docker and Python test tools were not available on PATH; this was an environment observation, not a project failure or a permanent limitation.

Local tooling and an isolated Docker test stack were subsequently prepared. Source
`scripts/dev-env.sh` from Bash to use project-local Python/Node and `backend/.venv`.
`scripts/configure-local.py` generates private, ignored local configuration without
overwriting existing files. `bash scripts/test-services.sh up -d --wait` starts the
separate `kplatform-test` Compose project (PostgreSQL 17 on 55432, Redis 7 on 56379,
Keycloak on 18080); `bash scripts/checks.sh` selects the test database explicitly.
See `documentation/local-testing.md` for OIDC test accounts and startup commands.
Check actual service health before running tests; preparation is not proof that
Docker is running or that the full checks passed.

## December 2, 2026 handoff: notifications and observability recovery

Thomas authorized both features and local SMTP capture, then requested a detailed
commit and push after final validation. Preserve the tutorial-video `.gitignore`
rule; generated tutorial media and private validation artifacts remain untracked. Do not restart the project or
expand into later phases. Read these guides before changing these features:

- `documentation/external-notifications.md`: reviewed email/HTTPS destinations,
  encrypted credentials, pinned transport/network trust, firing/resolved routing,
  durable outbox/backoff, rate caps, history and explicit uncertain-delivery retry.
- `documentation/observability-recovery.md`: encrypted age archives in a shared
  private off-source filesystem repository, cold consistency/source resume,
  independent catalog, guarded retention per namespace, fresh-volume restore,
  retained-restore verification and database-independent offline recovery.
- `documentation/observability-recovery-plan.md`: destructive drill and limitations.

New modules: `modules/notifications/` and `modules/observability/`; protected API
routers use matching names. Monitoring/Alerts contain administrator controls.
Notifications require migration 0022 and API/worker/beat restart. Recovery uses the
existing encrypted reviewed-operation infrastructure, not another migration.
Backend containers include age/kubectl and a private shared recovery volume.
Neither feature grants unattended Kubernetes mutation authority.

Live notification checks passed with Mailpit and a temporary authenticated HTTPS
receiver: firing/resolved from a disposable Fedora failure, SMTP outage/backoff,
lost HTTPS acknowledgement and explicit idempotent retry. Mailpit remains healthy
at localhost:18025 (SMTP 11025, loopback only). The retained local email destination
is paused; explicit test messages work. No public email relay is configured.
Temporary HTTPS credentials/destination were removed. Administrator controls work;
viewer/operator configuration/history requests are denied and controls hidden.

The recovery drill populated four disposable Fedora volumes, backed them up to
the Mac, destroyed only those verified source volumes and restored onto fresh PVCs
on a separate Kind node. Final app verification preserved historical metrics/logs,
recent collection/logs, SQLite integrity and both Grafana 13 dashboards. Proof
archive ID: `d4d92628-2189-4fe8-85c6-959ff1678774`; successful final verification:
`4fa756d1-fa07-48d5-9a1e-5abed2fd61f3`. The 24-hour RPO passed (16,739 seconds).
The 30-minute RTO failed (14,669 seconds), including a usage-limit pause, cold
startup and earlier failed attempts. **Uninterrupted timed RTO certification
remains open.** Failures stay in operation history. Fixture source/global RBAC,
replacement Kind and imported connection were removed. Original Fedora remains
2 Ready nodes and 17 healthy active pods. Encrypted proof archive and private
identity stay ignored under `.tools/observability-validation/`; never publish them.

Supported recovery is exactly four single-replica filesystem Deployments with one
bound PVC each. No HA/statefulset/external Grafana DB/indirect config support is
implied. Offline Grafana restore avoids startup plugin downloads. Helpers guard
ownership and paths, restore only into fresh volumes, and never automatically
switch app connections. Reviews expose actual monitoring RBAC; source nodes/proxy
access can include command execution even with GET, and is explicitly disclosed.
Do not describe all restored monitoring RBAC as strictly read-only.

The original Fedora monitoring stack predates explicit persistent Loki WAL and
Alloy readiness Service prerequisites. Its first real backup needs a reviewed
selective maintenance update; avoid overwriting managed Alloy collection policies
by blindly reapplying the whole manifest. The drill used its own compatible stack.
Scheduled backups, repository replication, real public SMTP delivery, larger data,
HA/provider/storage combinations and uninterrupted timed recovery remain separate
operational work. See `documentation/phase-8-remaining.md` for current boundaries.

Final validation: 82 targeted notification/recovery/monitoring backend tests,
Ruff checks/format, mypy across 208 backend source files, function-body checks
for all five recovery modules, and 43 frontend tests
with type/lint/production build passed. Final browser checks passed both feature
controls and API authorization for administrator/viewer/operator roles. Backend
image hashes match all 208 current Python source files. Offline CLI inspected all
four encrypted components without platform database settings. Final checks and
build evidence are private `.tools/observability-*` logs; feature tests do not
imply the full backend suite passed.

## December 2, 2026 follow-up: uninterrupted recovery timing

Thomas authorized a focused timed rerun using the retained encrypted archive and
a fresh disposable Kind cluster. **It failed the 30-minute target without any
usage-limit pause.** Operation `688f3098-aeae-4e6b-b6b9-cc5371d52be9` ran from
22:08:55Z to 22:39:59Z: 1,865 seconds from approval, rounded. Preparation/import,
archive checksum validation and all five pinned image downloads occurred before
timing. Four fresh-volume copies passed digest checks; Prometheus/Loki/Alloy were
Ready around two minutes. Grafana remained Running/unready with zero restarts,
health-probe timeouts and no response within a ten-second direct health request.
No deployment/resource/probe changes or restore replay occurred during the run.
Final historical/live application and dashboard verification did not complete.
The initial data-recovery proof remains valid; this new run is a separate failure.

Grafana's archived limits were one CPU/384 MiB, requests 10m/64 MiB and a one-second
readiness timeout. It used approximately 0.89 CPU cores and 383.5 MiB total memory
(278.9 MiB working set) on the four-CPU/~4-GiB Docker environment. Resource pressure
is a hypothesis, not an established cause. Investigate Grafana startup/health
latency before another timed attempt. See `documentation/observability-recovery-plan.md`.
Private diagnostics and outcome are ignored under `.tools/observability-timed/`.
Cleanup removed the disposable cluster/volumes and imported connection; failed
operation history remains. Final checks: both Fedora nodes Ready/SSH reachable,
17 healthy active pods, local API/UI/Mailpit and Docker data services healthy, no
Kind clusters remaining. The original monitoring stack and encrypted archive
checksum were unchanged.
No application source code changed during this rerun; docs record the outcome.
Do not claim the 30-minute recovery target is met or blame this rerun on the
previous usage-limit interruption. These follow-up documentation changes have
not been committed or pushed.

## December 6, 2026: Grafana investigation only

Thomas requested investigation and a planned fix, **no retest**. No runtime or
application-source changes were made. The detailed evidence and implementation
sequence are appended to `documentation/observability-recovery-plan.md`.
Saved CRI PSI now confirms Grafana resource stalls: over 115.393 seconds, memory
full stalls were 21.961 seconds (19.03%), CPU full stalls 39.238 seconds (34.00%),
and major page faults increased by 13,882. Other containers' sampled memory-full
60-second averages were zero. CRI PSI totals are nanoseconds, not Summary API
microseconds. The fixture generator forced Grafana below its documented minimum
with a 384-MiB limit, and restore preserved that specification. This is a concrete
setup defect; resource starvation is evidenced, not merely inferred from usage.
Its exact causal contribution versus database/CPU contention remains unisolated.
The archive uses rollback-mode SQLite, without database env overrides; WAL is a
possible secondary improvement, not a proven fix. HTTP listening began ~9m22s
after container start, followed by internal resource/database/indexing deadlines.

Plan: reviewed explicit sizing (candidate requests 500m/512Mi, limits 2CPU/1GiB),
capacity checks, five-second DB-aware readiness, safe pressure/latency diagnostics,
and one remaining-time budget. Remove the fixture's blanket cap. Keep WAL as a
separate reviewed experiment only if sizing leaves database latency. Preserve the
pinned image, database, source and archive; do not weaken health checks or extend
the 30-minute success criterion. Implementation and live validation await further
user direction. No cluster/container/service was started, and no drill was run.

## December 6, 2026 follow-up: focused Grafana drill passed

Thomas subsequently authorized the Grafana-only diagnostic, superseding the prior
no-retest instruction for this focused scope. **No full drill was run.** A fresh
Kind node/PVC restored the same archive and pinned Grafana image with requests
500m/512Mi, limits 2CPU/1GiB and a five-second DB-aware readiness timeout. SQLite
remained rollback/delete mode, with the same offline plugin settings. Docker and
the original Fedora environment were not resized or modified.

The main diagnostic passed in 78.162 seconds; Grafana became Ready 30 seconds after
deployment. Five HTTP 200/database-ok samples had median 17.4ms/max 72.3ms. SQLite
integrity and both archived dashboard UIDs passed, with zero restarts. A follow-up
133-second stability/verification check also passed: nine healthy samples (max
86.4ms), zero restarts and both UIDs/integrity reverified. Memory-full PSI was 0%
in both measured windows, versus 19.03% in the failed run; later CPU-full PSI was
1.004%, with only one additional major page fault. Startup working set peaked near
878MiB, while later working-set samples stayed at/below 320MiB. This supports the
sizing correction, not simply a longer probe timeout. See full timing/limits in
`documentation/observability-recovery-plan.md`.

Private state/logs are ignored under `.tools/grafana-focused/`. The owned cluster
and PVCs were removed. This isolated test omitted the other three monitoring
services, so full-stack load, data-source queries, collection and the overall
30-minute target remain unverified. The old archive's age was not an RPO test.
WAL was unnecessary for the successful focused run. Product code/manifests still
preserve archived sizing: reviewed overrides/capacity checks are planned, not yet
implemented. Implement those when requested, then run the full drill only when
requested. Do not claim persistent product fixes or full RTO certification from
this component result. Documentation changes remain uncommitted/unpushed.

## December 6, 2026: full recovery engine RTO passed with Grafana profile

Thomas then authorized the full four-service rerun. It passed every runtime/data
verification in **185.160 seconds (3m05s)** with the focused Grafana settings:
requests 500m/512Mi, limits 2CPU/1GiB, readiness timeout 5s. SQLite stayed rollback
mode; images and archive were unchanged. All four services Ready, volume-content
digests/historical metric+log digests matched, fresh collection/logs verified,
Grafana integrity and both dashboard UIDs preserved, zero restarts. Five health
responses were 2.4–58.4ms. First restoration/live checks finished at 140.486s;
the clock continued through all later validation and helper cleanup.

**RTO passed; RPO did not.** The reused December 2 archive was ~4d2h old (352,813s
at final completion), beyond the default 24h RPO. Do not change archive timestamps
or call this an all-benchmarks pass. See `documentation/observability-recovery-plan.md`.
Grafana memory-full PSI was 1.682% in the sampled interval; peak cache-inclusive
usage 1,005MiB and working set 756MiB. Sizing helped, but pressure/headroom and
production capacity must not be described as solved for arbitrary workloads.

Private state/evidence: `.tools/observability-full-profile/`. The test harness
called existing engine restore/verify functions using only an in-memory candidate
Grafana pod profile. It did not implement persistent app review/UI settings or
exercise a new Celery operation. Product code/manifests still preserve archived
sizing. Next implementation remains reviewed overrides/capacity/diagnostic controls;
current results establish the full engine's RTO for this prepared fixture/profile.
Fresh-point RPO validation and broader HA/provider/endurance certification remain
separate. Owned Kind cluster/volumes removed; original Fedora 2 Ready/17 healthy
active pods. No original monitoring/cutover changes. Thomas subsequently authorized
committing and pushing these investigation/drill documents; earlier dated
uncommitted-status notes describe their historical snapshots.

## December 6, 2026: reviewed recovery controls and fresh app drill complete

Thomas authorized completing the controls and validating a fresh backup through
the app/worker. Implemented optional strict `grafana_settings` with archived versus
effective preview, encrypted compiled-plan binding, worker-side revalidation and
capacity admission, shared offline flags, one remaining-time budget, phase updates
and safe partial diagnostics. Defaults preserve archived sizing; no image/SQLite
mode overrides. New restores verify both dashboard UIDs and live SQLite integrity
inside the primary operation. Recovery cards show primary target results, phases,
operation links and scoped readiness/restart/pressure diagnostics. Metrics are
best effort with existing credentials; raw event messages/specs/logs are excluded.
Planning/admission: `modules/observability/planning.py`; safe diagnostics:
`diagnostics.py`; runtime/service/engine/CLI and monitoring recovery UI updated.
No migration beyond 0022. Fresh reviews are required after helper changes.

Checks passed: 105 targeted recovery/notifications/monitoring backend tests,
Ruff checks/format, mypy 210 files, function-body checks 7 recovery modules,
43 frontend tests plus type/lint/production build. Packaged backend matches all
210 source files. Original clean tree was preserved; no user changes were present.

The real browser reviewed/typed-approved a fresh off-host backup of an isolated
Fedora source namespace with four owned volumes. Original monitoring was untouched.
Backup op `28350d09-6ab2-45c8-a685-3cba8d3fe2d5`; point
`40677abb-b8cd-40cb-bf6b-e324d220b99b`. After archive checks, only those verified
source volumes were erased and their namespace/PVCs/PVs removed. A new imported
Kind node restored through the real UI/API/Celery worker with the reviewed profile.
Restore op `5f6c57e4-b219-4225-a5e9-b467bbff6568` succeeded: worker verification
153.818s, approval-to-terminal 154.746s (~2m35s), backup age 858s (14m18s).
**Both default RPO/RTO passed together.** Historical metrics/logs, fresh collection,
Grafana integrity and both dashboard UIDs passed; four Ready pods, zero restarts,
health latency 4.952ms. Actual deployed settings and refusal-before-namespace
creation were checked. Edit invalidation, typed confirmation, administrator UI
results and viewer/operator API denial/hidden controls passed. A local proxy reset
interrupted harness polling; status was recovered read-only without write replay
or worker interruption. No general proxy fix is claimed.

Disposable source/replacement resources, imported connection, private kubeconfig
copies and stopped UI rollback container were removed. Updated UI is running;
original Fedora 2 Ready nodes/17 healthy pods and local data services remain good.
Original and fresh encrypted archive checksums unchanged. Private evidence:
`.tools/observability-controls-live/`; native process PIDs remain in ignored
`.tools/notifications-validation/local-pids.json`. Builds tagged
`kplatform-test-ui:observability-controls` and `kplatform-test-backend:observability-controls`.
Do not read/print private env/password/key files or publish raw artifacts.
This completes the controls/fresh-point validation gap for the bounded fixture.
Original-stack maintenance prerequisites, scheduling/replication and broader
HA/provider/endurance certification stay separate. Thomas subsequently authorized committing and pushing these implementation
changes after validation. See the updated guide/roadmap/drill evidence.

## December 6, 2026: original Fedora backup maintenance

Thomas authorized completing the original stack's backup prerequisites. Applied
only a versioned Loki configuration with explicit persistent WAL/flush-on-shutdown
and an internal Alloy readiness Service. Paused Alloy briefly, prepared Loki's
graceful flush, switched its config reference and resumed collection. Retired the
unused old Loki ConfigMap after active-reference checks; exact private rollback
copy retained. Historical metric/log digests, fresh collection, effective running
WAL, unchanged collector Deployment/configuration, namespace grants and four PVC
UID/spec checks passed. Application inventory and administrator backup review pass.
No application source changes. See `documentation/fedora-monitoring-backups.md`.

Thomas subsequently explicitly approved the original monitoring payload (including
Grafana's admin Secret) to the existing age-encrypted private Mac repository,
satisfying the earlier automatic-review authorization requirement. A fresh real
browser/API/Celery backup succeeded: operation
`4b1afef8-15a5-4ca2-81a6-4b595771b99b`, point
`09c3de68-4fb3-4450-bd20-c5085ac02c19`, 44,432,152 encrypted bytes, worker
23:06:31.210–23:08:52.597 UTC (~2m21s). Independent age decryption, all four archive
hashes and recomputed content/ownership digests, Grafana SQLite/two dashboard UIDs,
source resumption and historical/fresh metrics/logs passed. All three retained
archive checksums matched catalogs. This is an original-stack backup, not a new
destructive restore/RTO certification; scheduling/replication remain separate.
Private state/rollback/evidence live in ignored `.tools/fedora-backup-maintenance/`.
Temporary decrypted staging, kubeconfig, log-check pod and helpers were removed;
final Fedora state was 2 Ready nodes and 17 healthy active pods. Reconstruct
temporary access through the existing protected connection when later needed.
Preserve existing untracked `documentation/kube-platfrom.html` and `.pdf`.

## December 6, 2026: scheduled monitoring backups complete

Thomas requested scheduling, pause/resume, overlap prevention, failure notifications
and backup-age visibility, and explicitly chose **validate, then leave paused**.
Migration 0023 adds encrypted recurring authority per cluster/namespace. New module
`modules/observability/scheduling.py` reuses the existing timezone/weekday rule,
creates fresh source-bound reviews, skips missed/busy starts and fences duplicate
ticks. Approver/scope/source/PVC/PV/node/configuration/recipient/repository/helper
changes stop execution before pause. Failed/cancelled runs pause future scheduling;
a tick also checks terminal failure if its best-effort status hook was missed.
Pausing queued/future starts allows an already started cold backup to finish source
resumption. Re-enable requires a fresh review; old scheduled approval cannot also
be submitted manually. Platform database recovery pauses restored schedules and
increments revisions, with compatibility for archives predating this table.

Monitoring UI adds schedule review/typed approval, pause/reapproval, next/last run,
operation links and Fresh/Stale/Missing point age against RPO. Notifications add
the `backups` source, independent of target API availability, using fixed redacted
failure/staleness summaries and separately approved destinations.
Failure observations remain deliverable during repository outages; unavailable
coverage never establishes recovery. No automatic
retention or repository replication. See `documentation/observability-schedules.md`.

Checks: 169 shared scheduling/recovery/notifications/workflow/schema regressions,
one additional API-outage notification test, and 38 follow-up scheduler/platform
recovery/notification cases passed (overlapping runs, not additive totals).
Ruff/format, whole-backend mypy 212 files, body checks for nine observability
modules, 43 frontend tests/type/lint/production build and backend packaging passed.

Live real-clock beat/worker validation rejected a benign unmounted ConfigMap drift
before pausing services: `e347424f-43e9-4a61-968a-32b79c13b93d`. A temporary local
Mailpit destination captured the fixed failure payload by delivery event ID.
After removing the exact owned marker, real GUI edit invalidation and typed
reapproval passed. Scheduled backup `0a5e2ffa-48dc-49cc-8239-a3c289a32a1e` succeeded,
point `c5f834e1-e017-4b16-a0da-f839590e32df`, 50,762,024 encrypted bytes, worker
23:40:08.214–23:43:09.248 UTC (~3m01s). Independent decryption/component/content
digests, archived SQLite/two dashboards, source resumption and historical/fresh
collection passed. Viewer/operator schedule read/write/pause APIs denied and
controls hidden. Schedule `b395aece-ad82-470d-aeee-9298d2b6372e` is **paused**;
its validation clock time is not a recommended production schedule.

Original Fedora: 2 Ready nodes, 17 healthy active pods, original config/grants and
volume identities preserved; all four retained encrypted archive checksums match
catalogs. Test marker/log pod/notification destination, decrypted staging and
temporary kubeconfig removed. Private evidence: `.tools/observability-scheduling-validation/`.
UI/backend images tagged `kplatform-test-{ui,backend}:observability-schedules`;
native process IDs continue in `.tools/notifications-validation/local-pids.json`.
Preserve earlier uncommitted maintenance docs and tutorial PDF/HTML. Do not publish
private keys, env/password files or raw artifacts. Thomas subsequently authorized
committing and pushing this feature, maintenance records and the project guide.

## December 6, 2026: real-time total management outage passed

Thomas authorized completing the Command Center outage drill. New reproducible
guarded harness: `scripts/check-command-total-outage.py`; guide/evidence summary:
`documentation/command-center-total-outage.md`. Uses one real browser-attached
administrator session on a temporary imported registration of the Fedora cluster.
Stops only the isolated local worker, scheduler and API, in that order. Kubernetes,
PostgreSQL/Redis, IdP, frontend and original workloads remain running. No timers,
lease rows, application source or runtime image were changed; migration stays 0023.

The actual outage ran December 6, 19:04:05–19:14:58 EST (~10m52s). Token claims
spanned 600s. Both the real runtime and a separate token-free `sleep 1200` control
with the same 600s deadline reached Failed/DeadlineExceeded, with container finish
times ~603s after pod start. Binding UID/subjects and namespace/pod identities
remained intact while all managers were down. TokenReview and an actual delegated
node-list request eventually rejected the credential as expired/HTTP401.
**Timing finding:** first rejection was 64.895s after JWT expiry (~665s after
issuance), consistent with the validator's one-minute leeway plus sampling/clock
differences. This proves actual backstops, not an exact 600s access-denial guarantee.
The interactive guide's earlier oversimplified expiry statement was corrected.

Session `7628a341-a3a3-4a37-b677-a0291069d140`; owned namespace
`kp-shell-7628a341a3a34a37b677a0291069d140`. Restore triggered real scheduler cleanup,
without manual fallback. Temporary registration/namespace/grants removed; audit
and operation history retained. Independent postflight: API/UI ready, exactly one
process per local role, zero active operations/sessions or `kp-shell-` namespace/
cluster/scoped grants. Original Fedora 2 Ready nodes/17 healthy active pods during
and after outage. Backup schedules remain paused and replication deferred.

Ruff/format, compilation, both read-only preflights and the complete live drill
passed. Only harness/docs changed; no backend test suite was run during outage.
Private allowlisted metadata evidence lives in `.tools/command-total-outage/`;
delegated tokens stayed in memory and were never written there. Native process
logs append under `.tools/command-recovery/`; current PID handoff remains
`.tools/notifications-validation/local-pids.json`. Do not read/print private env,
password, key or raw credential artifacts. Broader HA/cloud/CNI, scoped-operator
total-outage and physical management-host power-off qualification remain separate.

## December 7, 2026: same-cluster Command Center endpoint recovery

Thomas authorized the pending cleanup/endpoint recovery feature. New module
`modules/command_center/connection_recovery.py` and cluster connection recovery
review/apply routes provide a separate platform-administrator path for **closing**
sessions. Cluster Settings exposes candidate verification, a fifteen-minute
author-bound review and typed `RECOVER <cluster-name>` confirmation. Existing
TLS trust/credentials are retained; kube-system UID and extant owned namespace/
grant UIDs/labels must match. Missing/inconsistent recorded identities, active
sessions/operations, stale credentials/provider/settings/session sets and replaced
scoped resources refuse recovery. Confirmation repeats reads under cluster,
credential/provider and pending-session locks, atomically saves connection/audit/
receipt, then requests existing durable cleanup. Replay never reapplies a prior
connection. Finalizers and normal connection/delete guards remain enforced;
receipt does not imply cleanup complete. No migration or Command Center runtime image change.

Validation: 25 recovery cases within 123 combined session/access/repository/
transcript/connection regressions; Ruff/format/compilation, Mypy 213 source files
plus explicit changed-module body check, frontend type/lint/49 tests/production
build passed. Live browser recovery used a temporary imported registration and
disabled local TCP forwarding address to leave a real session closing, then
verified the unchanged Fedora API, required typed confirmation and observed owned
namespace/ClusterRoleBinding disappearance. Operator/viewer UI/API refusal passed.
The fixture shared the original credential, so its ordinary unregister attempt
was refused by the credential FK; follow-up removed only that exact temporary
registration after confirming cleanup, preserving the shared credential. The
uniquely identified test login was revoked. Initial read-only preflight saw one
authentication rejection; direct certificate-authenticated reads and repeat
preflight passed without credential changes. Final Fedora: 2 Ready nodes and 17
healthy active pods; no active sessions/operations, backup schedules paused and
replication still deferred. At that milestone scoped recovery had automated
coverage; the subsequent live scoped recovery follow-up below supersedes that
limit. No broader HA/cloud/CNI certification is implied.

UI image: `kplatform-test-ui:connection-recovery`. Native API/worker/beat were
reloaded while idle without config changes; current PID handoff remains
`.tools/notifications-validation/local-pids.json`. Private test evidence is under
ignored `.tools/connection-recovery-validation/`. See
`documentation/command-center-connection-recovery.md`. Thomas authorized committing
and pushing this milestone; do not start another feature or broader drill automatically.

## December 7, 2026: live scoped-operator endpoint recovery passed

Thomas authorized live namespace-scoped operator validation. No application code,
configuration, migration, service restart or image change was needed. The real
operator prepared and browser-attached a `namespace-readonly` session on a
temporary imported registration, with an administrator-assigned disposable
application namespace. The actual delegated token stayed in memory only. Assigned
Pods/Services/Deployments reads returned HTTP 200; ten forbidden requests returned
403: other namespace, Nodes, Secrets, ConfigMaps, runtime namespace, pod logs,
exec, RoleBinding reads, TokenRequest and dry-run Pod creation. No cluster grant
was created. The old local forwarding endpoint was disabled and the session left
closing. Ordinary connection editing was blocked; operator review/apply requests
were denied. The administrator reviewed the scoped session and completed typed
browser confirmation against the unchanged original Fedora API address.

Normal cleanup deleted the application RoleBinding/Role and delegated reads
then returned 403. A temporary drill-owned metadata finalizer was preserved on
the terminating runtime namespace, and the session correctly remained closing.
After removing only that finalizer with UID/resource-version preconditions,
normal cleanup verified namespace absence and closed the session. Application
namespace UID and non-sensitive ConfigMap marker UID/data were preserved before
the test fixtures were voluntarily removed. Namespace assignment, application
namespace, temporary registration and test logins were removed; shared original
credential and registration settings stayed intact. Final postflight: 2 Ready
Fedora nodes, 17 healthy active pods, no active sessions/operations, backup
schedules paused and replication deferred. Scoped total-management-outage was
still pending then; the subsequent handoff below closes the local scoped case.
HA/cloud/CNI and physical-host-loss qualification remain separate.

Private allowlisted metadata/screenshot evidence: ignored
`.tools/scoped-connection-recovery/state.json` and `review.png`; no delegated
tokens, raw kubeconfigs or private keys were written there. Only documentation
changed in the repo; no backend/frontend test suite was rerun for this live-only
follow-up. UI remains `kplatform-test-ui:connection-recovery`; PID handoff remains
`.tools/notifications-validation/local-pids.json`. Thomas subsequently authorized
committing/pushing this validation record; do not begin another drill automatically.

## December 7, 2026: scoped total management outage passed

Thomas authorized the real-time scoped outage after discussing its duration and
usage budget. The private driver reused existing guarded local process and
TokenReview/pod-summary helpers; no application code/configuration, timer,
image or migration changed. It created a temporary imported registration sharing
the original encrypted connection, an application namespace/marker and explicit
operator assignment. A real operator prepared and browser-attached the
`namespace-readonly` session. Three assigned reads succeeded and ten forbidden
resource/verb requests returned 403; no cluster-wide binding existed.

Actual outage: December 7, **10:57:52.088–11:08:48.770 EST** (10m56.682s), with
worker/beat/API stopped in that order. All original PIDs stayed absent during
85 samples; independent mid-outage scan also found zero managers and original
Fedora 2 Ready nodes/17 healthy active pods. Role UID/rules, RoleBinding
UID/subjects/reference and runtime/application namespace identities stayed intact.
Assigned Pod reads worked while the token was accepted; forbidden cross-namespace,
Secret and Node reads remained denied. Token claims were exactly 600 seconds.
Actual runtime pod reached Failed/DeadlineExceeded (container Completed/0 at
601s); the token-free control's sleep1200 was cut off at 603s with exit137 and
DeadlineExceeded, independently proving kubelet enforcement. First TokenReview
expiration-category rejection plus actual allowed-read HTTP401 was **66.770s
after JWT expiry** (~667s after issuance), before any manager restart or grant
cleanup. Do not claim an exact 600s API-access cutoff.

Restoring API/worker/beat triggered automatic scheduler cleanup without fallback;
runtime namespace and scoped Role/RoleBinding were confirmed absent. Application
namespace/marker UID/data were preserved before voluntary fixture deletion.
Temporary assignment/registration/application namespace and both browser logins
were removed; shared original credential and connection settings preserved.
Independent postflight: exactly one process per role, UI/API ready, zero active
sessions/operations, original Fedora 2 Ready nodes/17 healthy active pods, backup
schedules paused, replication deferred. Native PID handoff remains
`.tools/notifications-validation/local-pids.json`; existing process logs append
under `.tools/command-recovery/`. UI image remains `kplatform-test-ui:connection-recovery`.

Evidence: ignored `.tools/command-scoped-total-outage/` (`state.json`, `driver.log`,
`operator-attached.png`, `independent-midpoint.json`, `postflight.json`). Credentials
stayed in memory; metadata/log JWT-pattern checks passed. Ruff/format, compilation,
read-only preflight and the full live drill passed; no regression suites were run
during the outage. See `documentation/command-center-total-outage.md` for exact
timings, runtime-vs-control interpretation and scope. Local scoped outage and
endpoint recovery gaps are now closed; broader HA/cloud/CNI and physical-host
qualification remain separate. Thomas subsequently authorized committing/pushing
these outage and scoped recovery records; do not start another drill automatically.

## December 7, 2026: production readiness review completed

Thomas requested a production readiness review, not implementation or deployment.
Authoritative review: `documentation/production-readiness-review.md`, baseline
`977912b9cdb2ba34f6c16b3df9225b84b9b18281`. Outcome: controlled lab evaluation
supported; general production/HA approval is **not granted**. IDs PR-01–PR-10
cover dependency triage/pinning, PR CI, production frontend/role probes/migrations,
TLS/private data services/limits, independent recovery, HA qualification,
self-monitoring/real delivery, capacity/retention, enabled provider/storage
validation and deployment security/credential/audit sign-off.

New point-in-time checks: production npm audit reports five affected-package
entries (one critical/four moderate), including cross-spawn 7.0.6 via the shadcn
CLI in production dependencies and minimatch 10.2.6 via its ts-morph tree. Windows
command-spawn advisory preconditions do not establish a Linux web exploit.
An isolated ignored pip-audit tool scanned the existing backend virtualenv:
73 dependency records, six repeated cryptography 48.0.1 entries corresponding
to three unique PYSEC advisories. Preserve the maintainer-vs-audit affected-range
discrepancy and lack of demonstrated direct PKCS#7/verifier API use; do not claim
a Fernet break or six unique vulnerabilities. The review links primary maintainer
advisories and fixes; patching is the recommended next task, not done here.
`pip check` passed. Backend dependency versions/running services were not changed.

Concrete source findings include an API-only backend Docker HEALTHCHECK inherited
by worker/beat images, per-API startup migrations, development-only deployment
Compose, no production frontend bundle, no PR regression workflow (only manual
Command Center image publication), and absent tested TLS/edge/rate-limit and
multi-instance/physical-host recovery contracts. Readiness intentionally reports
HTTP200/degraded for some orchestration failures and does not check beat freshness;
deployment monitoring must inspect capability/heartbeat state. Do not mistake
these development reference defaults for a discovered public production exposure.

Read-only runtime snapshot: development/OIDC over loopback HTTP, inline execution
off, digest-pinned Command Center runtime, local test SMTP enabled, backups
configured with schedules paused, API/UI healthy, DB/Redis/workers/secret store ok,
zero active operations/sessions, one process per role, Fedora 2 Ready nodes and
17 healthy active pods. Private audit inventories/runtime metadata and the isolated
audit-tool environment are ignored under `.tools/production-readiness-review/`.
No secrets/config file contents, archives or raw kubeconfigs were printed. No
services restarted, dependency fixes, notifications, tests/drills or infrastructure
changes were performed. Earlier regressions/drills are cited, not rerun. No image/OS
scan, full Git-history credential audit or compliance/penetration certification
was claimed. Independent repository replication stays deferred; schedules paused.
Only review/docs/handoff changed. Thomas subsequently authorized committing and
pushing the review and plans; do not start remediation until he asks.

## December 7, 2026: phase closure plans documented; implementation not authorized

Thomas requested saving the phase loose-ends table and the detailed Phase 1 plan.
`documentation/phases-1-8-loose-ends.md` preserves the Area/What remains table and
the distinction between required closure and optional extensions.
`documentation/phase-1-completion-plan.md` contains all ten proposed steps, their
scope and acceptance criteria: requirement mapping; registration/connectivity;
health/freshness; inventory/detail consistency; dashboard/utilization; search API;
search UI/navigation; automated tests; live Fedora checks; evidence/docs closure.
Global resource search is explicitly included as a carryover from the original
UI requirements. Most foundational Phase 1 functionality already exists; do not
rebuild it or treat prior validation as absent.

**Planning/documentation only. Do not begin Phase 1 implementation or tests until
Thomas authorizes them.** No services, configuration, dependencies or infrastructure
were changed for these plans. Preserve the uncommitted production-readiness review
and its findings; dependency remediation remains undone. These plans do not grant
production approval. Thomas subsequently authorized committing and pushing all
pending review/plan documentation, without authorizing implementation. Repository
replication remains deferred and monitoring backup schedules remain paused.

## December 7, 2026: Phase 1 Step 1 acceptance checklist complete

Thomas authorized Step 1 only: inspection and documentation, with no implementation
or test execution. Deliverable: `documentation/phase-1-acceptance-checklist.md`,
source baseline `a9605f1`. It maps nine original Phase 1 requirements plus the
explicit global-resource-search carryover to UI/backend sources and existing test
anchors, records gaps, defines supported connection/authentication methods and
acceptance/evidence criteria, and separates optional/production work.

Initial closure contracts include stale observations after 180 seconds at the
current 60-second probe interval; explicit last-known/partial/error coverage;
generic HTTPS import with embedded CA and token or client certificate/key;
existing credential update/reconnect and duplicate-name/registration semantics;
metadata-only authorized resource search with selected-cluster default, explicit
all-authorized-cluster scope, 2–128 character remote queries, 300ms debounce,
10 results/group and 50 total, four remote calls in flight, an eight-second
response budget and 1,000 enumerated objects/kind/cluster cap with honest coverage.
These are documented implementation acceptance targets, not implemented behavior
or measured production SLOs. Do not claim test success from finding test definitions.

Plan/README now mark Step 1 complete and Steps 2–10 unstarted. Next proposed step
is registration/connectivity closure; **await Thomas's authorization before Step 2,
application changes or test execution**. No services, dependencies, configuration,
credentials or infrastructure were changed for this checklist. No private config
or credential values were printed. Only document structure/links/source references
were checked; no application tests were run. Production review findings remain
unresolved, replication deferred and backup
schedules paused. Do not commit/push unless requested.

## December 7, 2026: Phase 1 Step 2 registration/connectivity complete

Thomas authorized Step 2. Preserve the prior Step 1 documents and this incremental
implementation; do not restart Phase 1 or proceed to Step 3 automatically.
`documentation/cluster-registration.md` documents paste/file/context selection,
supported self-contained verified HTTPS authentication, replacement, reconnect,
duplicate registration and unregister behavior. Acceptance criteria 02a–02c and
03a–03d are checked with evidence; health freshness, inventory completeness,
dashboard/utilization and search remain subsequent steps.

Parser validation now rejects malformed mappings/references/ambiguous names,
unsafe server metadata and unsupported impersonation/file variants without raw
payload errors. Input and encrypted kubeconfig limits agree at 512 KiB. Frontend
file reads/inspection use input revisions to discard stale responses; invalid or
unsupported contexts cannot be submitted. Fixed-size textareas/minimum-width
constraints and a bounded scrolling replacement dialog prevent long kubeconfig
lines from pushing controls outside the viewport, as found during live testing.

Security → Credentials now offers kubeconfig replacement with browser typed-name
confirmation using the existing PUT secret API. Linked replacement validates and
minifies before saving, preserves the registration ID/explicit overrides, updates
endpoint/context, clears earlier health and invalidates cached clients. Shared
connection guards refuse linked rotation, address edits and unregister during
active cluster operations or active/closing sessions. Rotation additionally needs
cluster-write permission. A failed replacement validation preserves the old value;
structurally valid but rejected access still requires correction and Test connection.
Import credential creation and registration flush share a transaction; duplicate
names conflict. Ordinary unregister retains credentials with remaining usages,
fixing the legacy shared-credential FK refusal observed in earlier drill fixtures.

Validation: **194 backend regressions** across registration/Kubernetes/API/config/
secrets/sessions/recovery/identity; Ruff check/format; Mypy **214 source files**;
frontend type/lint/**53 tests**/production build all passed. One existing TestClient/
httpx deprecation warning remains. Bounded real Keycloak browser checks passed:
stale inspect response, file size, unsupported context, administrator paste import,
operator file import, independent credentials/duplicate-name conflict, mobile and
desktop replacement, invalid-token connection failure, fresh-token UI reconnect,
viewer refusal and typed unregister while another import retained live health.
Existing verified local HTTPS fixtures cover embedded client certs, CA/hostname
failure, override and unreachable transport. No new cloud/HA qualification implied.

Live fixtures used dedicated short-lived read-only Kubernetes access; bootstrap
admin credentials never entered the browser. Temporary registrations, credential
rows, namespace/service account/RBAC and browser logins were removed. Original
Fedora connection settings and credential ciphertext stayed unchanged; final
**2 Ready nodes/17 healthy active pods**, no active operations/sessions, backup
schedules paused, replication deferred. Native API/worker/scheduler reloaded while
idle without config changes; PID handoff remains
`.tools/notifications-validation/local-pids.json`. UI is now
`kplatform-test-ui:phase1-step2`; exact stopped rollout containers were removed
after successful validation. Ignored evidence: `.tools/phase1-step2-validation/`
and `.tools/step2-*`. No migration or dependency change. Production review findings
remain unresolved. Thomas subsequently authorized committing and pushing the
pending Steps 1–2 implementation, tests, documentation and evidence records.
**Step 3 not started; await authorization before continuing implementation.**

## December 7, 2026: Phase 1 Step 3 health/freshness complete

Thomas authorized Step 3. Implemented the observation contract in
`documentation/cluster-health.md`; acceptance 04a–04d is checked with bounded
evidence. Steps 4–10 remain unstarted. Do not start inventory consistency, search,
broader dashboard/utilization work or production remediation automatically.

`kubernetes/health.py` evaluates saved health separately from lifecycle state:
current at age ≤180 seconds, stale above 180, unknown with no usable successful
timestamp/data, unavailable after error or pending connection verification.
Inventory/detail responses add `health_observation`; live health adds `observation`
with source live. Separate attempt/success timestamps and retained last-known
figures remain visible. Freshness is evaluated on reads and by a shared browser
five-second clock, even without successful refreshes. Dashboard/list/detail/picker
badges cannot indefinitely present stale operational health as Active, and alerts
cannot give an all-clear with stale/unknown/unavailable/partial coverage.

Readiness and metrics have explicit source status. Unreadable readiness is null/
unknown and degraded; missing/denied/failed metrics retain core health with usage
unavailable and partial-source explanation. Pod truncation also marks partial.
Core inventory failure retains the last successful summary with a separate error.
HTTP 401/403 and TLS failures carry distinguishable categories; unexpected failures
use safe saved/HTTP messages. Inventory truncation/rollup completeness and deeper
metric-sample coverage/age qualification remain Steps 4–5, not closed by this work.

Health transport shares a 20-second budget across paginated/parallel reads, with
per-call remaining-budget limits capped at ten seconds and 8 MiB responses. This
is not certification of a universal provider credential-refresh/network RTO.
Independent probes commit before blocked peers; list/detail inventory remains
database-only. Save acquires a fresh cluster row lock after remote work, preserving
concurrent upgrades/deletions. Connection edits and linked credential replacement
record `connection_changed_at`; older in-flight observations are rejected (409
for live reads, skipped by probes) rather than restoring superseded health.

Final verification: **149 backend tests** across health/Kubernetes/registration/
API/identity; Ruff check/format; Mypy **215 source files**; frontend type/lint/
**57 tests across ten files**/production build passed. Controlled-clock tests cover
the exact boundary and unknown timestamps; concurrency cases cover lifecycle
changes, credential rotation and healthy probe commit before slow-peer release.
One existing TestClient/httpx deprecation warning remains.

Live/browser checks passed with a temporary registration sharing the original
credential only on the server: real stale API metadata/dashboard/list labels,
frozen-response browser-clock aging, fixture-only unreachable address returning
503 with retained data while original cluster health/platform readiness stayed
200, operator error views and administrator/viewer recovery/live source labels.
Clock aging was simulated; no real three-minute scheduler outage was claimed.
Fixture unregistered/shared original credential retained; test logins logged out.
Original endpoint/settings/ciphertext unchanged; Fedora **2 Ready nodes/17 healthy
active pods**, no active operations/sessions, backups paused and replication deferred.

Native API/worker/scheduler reloaded while idle without configuration changes;
one process per role and UI/API readiness verified. PID handoff remains
`.tools/notifications-validation/local-pids.json`. UI now
`kplatform-test-ui:phase1-step3`; exact stopped rollout container removed after
success. Ignored evidence: `.tools/phase1-step3-validation/` and `.tools/step3-*`.
No migration/dependency/host/network/workload changes or new production/HA claim.
Review findings remain open. Thomas subsequently authorized committing and pushing
the completed Step 3 implementation, tests, documentation and evidence records.
**Step 4 not started; await authorization before further implementation.**

## December 7, 2026: Phase 1 Step 4 inventory consistency complete

Thomas authorized node/namespace/Pod/cluster-detail consistency. Implemented and
validated within Step 4; do not start Step 5/dashboard/utilization or resource
search automatically. Guide: `documentation/cluster-inventory.md`. Acceptance
05a–05c, 06a–06c, 07a–07b and 09a–09c are checked for current inventory UI.
07c list/detail identity and reserved-resource portions passed, but its search
portion stays unchecked until Steps 6–7; global resource search is still absent.

`kubernetes/inventory.py` supplies source/collection coverage. Node/namespace/event
API arrays stay compatible; `include_coverage=true` returns items/truncated/
coverage. Legacy arrays expose X-Inventory-Truncated and JSON
X-Inventory-Coverage headers; Node/namespace rows also expose rollup coverage.
Pods/detail/topology add coverage; health now preserves nodes_truncated. The shared
UI hooks request envelopes while retaining array data for existing consumers.
The reserved-resource adapter enforces bounded responses with custom transport
compatibility while preserving its path/object guards.

Optional metrics/event failures no longer conceal readable node/object facts.
Ready=Unknown remains Unknown. Node/detail events include UID selectors when
available; empty events and unavailable events differ. Node counts/requests are
active-Pod counts; namespace totals/detail rows include all phases. Topology reads
Pods once for rollups/tiles, propagates caps and distinguishes unscheduled Pods
from those referencing omitted nodes. Deeper metric sample coverage/age and
aggregate utilization remain Step 5.

Inventory views show aging read times, coverage/lower bounds, empty/error states
and explicit refresh. URL-backed tabs/filters support history/reload; namespace,
Pod and Node links pin cluster/resource identity. Node names work by keyboard;
obsolete detail requests cancel and failed/deleted targets hide cached controls.
Authorized direct URLs synchronize the selector; switching clusters clears
incompatible filters/dialogs. Scoped children remount per cluster. Explicit
organization/project changes clear selection and reload caches; account refresh
also detects changed identity/context/permission signatures and reloads. This
uses existing account refresh cadence, not instant cross-tab invalidation.

Validation: **191 backend regressions** across inventory/Kubernetes/health/
workloads/identity/sessions/API; final **13 overlapping inventory cases** including
no-store headers; Ruff check/format; Mypy **216 source files**; frontend type/lint
(no warnings)/**61 tests in eleven files**/production build passed. One existing
TestClient/httpx deprecation warning remains. Backend fixtures cover pagination,
partial rollups, optional refusal, count scopes, filters, UID event identity,
reserved boundaries and tenant isolation.

Bounded live/browser checks passed: real Fedora inventory/topology totals,
keyboard node→Pod details, reload/history, namespace/node filters and clear/empty
states, refresh, warning-event scope, missing targets, controlled partial/delayed
responses, cluster switching, mobile details and admin/operator/viewer controls.
The context-switch/cache-reset path used the already authorized context; actual
organization/project isolation is established by backend regressions, not claimed
as a new cross-tenant live drill. No mutation controls were executed. Initial
harness assertions were corrected for URL transition timing and actual accessible/
ARIA tab states; each attempt cleaned up successfully.

Temporary registration/test logins removed, original shared credential retained;
original settings/endpoint/ciphertext unchanged. Fedora **2 Ready nodes/17 healthy
active pods**, no active operations/sessions, backups paused, replication deferred.
Native services reloaded idle without config changes; UI/API and one process per
role verified. PID handoff remains `.tools/notifications-validation/local-pids.json`;
UI now `kplatform-test-ui:phase1-step4`, exact stopped rollout container removed.
Ignored evidence: `.tools/phase1-step4-validation/` and `.tools/step4-*`.
No migration/dependency/host/network/workload changes or production/HA approval;
existing review findings remain unresolved. Thomas subsequently authorized
committing and pushing the completed Step 4 implementation, tests, documentation
and evidence records. **Step 5 not started; await authorization.**

## December 7, 2026: Phase 1 Step 5 dashboard/utilization complete

Thomas authorized Step 5. Added registered-machine SSH health, current workload
coverage, authorized audit activity, active/recent operations and selected-cluster
measured filesystem utilization. Provider/distribution figures are catalog counts.
Guide: `documentation/dashboard-utilization.md`; acceptance 01a–01d and 08a–08d
recorded in the checklist. Steps 6–10 and resource search remain unstarted.

`kubernetes/usage.py` validates NodeMetrics timestamps/windows/quantities and
duplicate identities. Real zero stays zero; missing/stale/invalid usage stays
unavailable. CPU/memory aggregate coverage is independent and requires all
returned Nodes plus complete Node inventory. Summaries carry capacity/sample
time/coverage; incomplete Node/Pod inventory marks requests incomplete. Shared
usage/node views distinguish measured usage, requests, allocatable and capacity;
browser clocks age measurements and saved SSH observations using the server TTL.

Dashboard storage reuses the selected cluster's existing Prometheus connection,
requesting only `metric=node_disk`. The optional enum selector preserves existing
all-panel reads and rejects arbitrary PromQL. Raw filesystem usage/limit samples
must be no older than 180 seconds at evaluation; missing latest points/aged
evaluations are last known, stale. Reported node/device filesystem ratios are not
PVC requests, all disks/mounts or a cluster-wide storage total. No stack installed.
Audit calls are disabled without audit-read permission. Source failures and
stale/partial coverage cannot fabricate zeroes or complete health/all-clear.

Validation: 151 backend regressions, 64 overlapping utilization cases and 24 final
overlapping storage/utilization cases passed; Ruff check/format, Mypy 217 files,
frontend type/lint/65 tests in twelve files/production build passed. One existing
TestClient/httpx deprecation warning remains. Read-only Fedora/browser validation
passed: real configured filesystem query status ok, sections/links, machine and
workload scopes, admin/operator/viewer access and mobile layouts. Fedora's
metrics-server was unavailable; requests/capacity fallback passed live, while
measured CPU/memory accuracy/zero/aggregation are fixture evidence. Controlled
responses cover empty/loading/failed/forbidden/partial states and storage
zero/gap/empty/denied; browser clock advancement checks cached aging, not a real
scheduler outage. Focused harness timing/retry assertions were corrected.

Test logins logged out, no fixture registration/credential created, original
endpoint/settings/ciphertext unchanged. Fedora 2 Ready nodes/17 healthy active
Pods, no active operations/sessions, backups paused and replication deferred.
Idle native services reloaded without config changes; UI/API and one process per
role verified. PID handoff remains `.tools/notifications-validation/local-pids.json`;
UI `kplatform-test-ui:phase1-step5`, exact stopped rollout container removed.
Ignored evidence: `.tools/phase1-step5-validation/`, `.tools/step5-*`.
No migration/dependency/host/network/workload/monitoring configuration changes or
production/HA approval. Existing review findings remain open. Thomas subsequently authorized committing/pushing Step 5 and starting Step 6.
Keep Step 7 UI work separate until authorized.

## December 7, 2026: Phase 1 Step 6 resource-search backend complete

Thomas authorized committing/pushing Step 5, then starting Step 6. Step 5 is on
GitHub as `c6a7bda`. Step 6 adds `GET /search/resources` in
`api/routes/resource_search.py`, backed by `modules/resource_search/service.py`.
Guide: `documentation/resource-search.md`. The current dialog still searches only
pages/operations. **Step 7 UI/navigation is not started; await authorization.**

Metadata search covers clusters, registered machines, Nodes, Pods, Deployments,
namespaces and Services. Trimmed 2–128 character literal matching, selected
registration versus authorized organization/project scope, assigned machines,
optional namespace/kind filters and deterministic identity/ranking are explicit.
Only allowlisted metadata/status summaries are returned; no Secrets, annotation/
content search or raw objects. Existing permission checks, tenant scopes,
encrypted client pool and reserved runtime guards remain authoritative.

Remote bounds: six seconds, eight registrations, 500 objects per cluster/kind,
200-row pages, 1 MiB per response, two-second/remaining transport timeouts,
four in flight per request/eight admitted per API process with no unbounded queue.
Database matches cap at 200 per kind; final hits default 30/max 100. Source coverage,
omitted results/clusters and timeout/busy/skipped states are explicit. Independent
results survive failure. Workers receive prepared clients/scalars, no ORM state;
timed-out workers retain a bounded slot until they exit. This is not a universal
database/provider credential-refresh latency SLA or a production search index.

Validation: initial 20 search tests passed, then **144 final clean sequential
search/identity/inventory/API/Kubernetes regressions** passed, including 23 final
search cases. Ruff check/format and Mypy **220 source files** passed. One existing
TestClient/httpx deprecation warning remains. Two overlapping test launchers
were stopped and their invalid results discarded before the final sequential run;
only the isolated test schema was affected. No frontend source changes; do not
claim resource-dialog validation from Step 5's build. Real Fedora API search passed
as administrator/operator/viewer through the UI proxy: saved cluster, Ready Node,
assigned worker1 and namespace-scoped kinds, complete coverage. Fixture tests
establish failure/overload/isolation boundaries, not a real multi-cluster outage.

Logins logged out, no fixture cluster/credential created, original connection
unchanged. Fedora 2 Ready nodes/17 healthy active Pods, no active operations/sessions,
backups paused and replication deferred. Native idle services reloaded without
configuration changes; UI/API and one process per role verified. Run the native
restart helper from `backend/` so it reads the existing development `.env`.
PID handoff stays `.tools/notifications-validation/local-pids.json`; UI remains
`kplatform-test-ui:phase1-step5` (no UI rollout). Ignored evidence under
`.tools/phase1-step6-validation/`, `.tools/step6-*`. No dependency/migration/
host/network/workload/monitoring/backup changes or production/HA approval.
**Step 6 uncommitted/unpushed. Steps 7–10 unstarted.**

## December 7, 2026: Phase 1 Step 7 global resource search complete

Thomas authorized Step 7 after Step 6, then authorized committing and pushing
the completed Steps 6–7 implementation, tests and documentation. Step 5 baseline
is `c6a7bda`. Do not begin Step 8 without instruction. Guide: `documentation/global-search.md`;
acceptance 10a–10h and the remaining search portion of 07c are recorded.

The existing global dialog preserves immediate page/recent-operation search and
adds resource groups with kind/cluster/namespace/status. Resource calls debounce
300 ms, default to the selected cluster and require an explicit broader scope
without a selection. Type controls, 50 requested hits/ten displayed per kind,
coverage details and pending/empty/error/retry/partial states are explicit.
`features/search/use-resource-search.ts` clears timers, aborts previous requests
and hides obsolete rows on semantic query/scope/type/access changes or close;
out-of-order callbacks cannot publish after abort. Backend bounds still control
work already admitted server-side. No resource-search history/index is stored.

`lib/api/resource-search.ts` defines response types, grouping and validated local
destinations. Clusters open existing detail routes, machines open UUID-pinned
`/infrastructure/machines/[id]`, Kubernetes hits open `/kubernetes/resource` with
cluster/kind/namespace/name/UID. Authorized routes synchronize the top bar;
changing cluster clears the prior target. Existing Node/workload components are
reused; namespace targets show coverage/summary and link to scoped Pods. Node and
namespace summaries now include UID; replacement/missing expected UID hides
detail/actions and asks for a new search. This is not an atomic mutation guard.
Missing or denied targets show errors without selecting another cluster.

Validation: 60 backend search/inventory/workload tests, Ruff check/format, Mypy 220
files, frontend type/lint/71 tests in thirteen files and final production build
passed. One existing TestClient/httpx deprecation warning remains. Real Fedora
browser checks cover all seven types, page/operation preservation/navigation,
keyboard Node selection/reload, operator/viewer and mobile access. Default has no
Pods; a real kube-system Pod was used without installing/creating workloads.
Controlled browser cases cover debounce, abort on query/scope change, group/source
limits, failure/retry/empty states, cross-cluster/namespace same-name navigation,
UID replacement and deleted targets. Fake second registration/namespace live only
in browser responses. Harness selectors/timing/safe-error assertions were corrected;
no real cross-cluster or tenant-outage qualification is implied.

Logins logged out, no fixture registration/credential created, original connection
unchanged. Fedora 2 Ready nodes/17 healthy active Pods, no active operations/sessions,
backups paused and replication deferred. Idle native services reloaded without
config changes; UI/API and one process per role verified. PID handoff remains
`.tools/notifications-validation/local-pids.json`; UI
`kplatform-test-ui:phase1-step7-final`. Exact stopped rollout containers removed
after final success. Ignored evidence: `.tools/phase1-step7-validation/`, `.tools/step7-*`.
No dependencies/migrations/host/network/workload/monitoring/backup changes or
production/HA approval. **Steps 8–10 unstarted.**

## December 7, 2026: Phase 1 Step 8 automated acceptance complete

Thomas authorized Step 8 after Steps 6–7 were committed/pushed as `487dbf8`.
Guide: `documentation/phase-1-automated-acceptance.md`; fresh checks and limitations
are recorded in the checklist's Step 8 entry. Thomas subsequently authorized
committing and pushing the completed Step 8 work. **Steps 9–10 are unstarted;
do not start the live qualification campaign automatically.**

Added `backend/tests/test_phase1_acceptance.py`: real OIDC/JWT/API/PostgreSQL
scope enforcement with fixture upstream transports, positive and negative search/
inventory/direct IDs across two organizations and two projects, viewer/operator
authority, namespaced refusal/redaction/recovery and complete empty results.
Explicit organization selection matters when a user has multiple memberships;
the initial fixture was corrected rather than changing the existing default.

Added maintained `scripts/check-phase1-ui.py`: existing local OIDC test accounts,
synthetic browser cluster/resource responses, no infrastructure registrations or
workload creation. Verifies debounce, input/scope/close cancellation, stale-row
hiding, fresh reopen, coverage/caps/failure/retry/empty states, keyboard pinned
navigation, replaced/deleted targets and role controls. Simulated account-context
refresh verifies selection/cache reload; real authority is tested at the API.
Blocks browser mutations, never forwards fixture cluster paths, releases held
routes, logs out and writes only allowlisted results under ignored `.tools/`.
Run after sourcing `scripts/dev-env.sh`, with local UI/API/Keycloak running. No
passwords are embedded in the script. Initial hydration/labels/route teardown
fixtures were corrected; this runner is not the Step 9 Fedora live campaign.

A new frontend test exposed reliance on the backend for the overall 50-hit cap:
`resourceGroups` now independently caps 50 overall/ten per kind, retaining limit
warnings. This is the only application behavior change; normal API responses
already honored the requested limit. Tests: `frontend/tests/resource-search.test.ts`.

Fresh verification: **247 backend tests**, Ruff check/format (290 backend files),
Mypy 220 source files; frontend type/lint/**72 tests in thirteen files**/production
build; maintained fixture UI runner passed as administrator/operator/viewer.
One existing TestClient/httpx deprecation warning remains. Coverage map reuses
existing registration/TLS/health/quantity/partial-inventory/isolation tests rather
than duplicating them. Earlier Step 4/5/7 live/browser records remain separately
identified, not reported as freshly rerun qualification.

Final local UI/API and one process per native role verified; no active operations/
sessions, backup schedules paused and independent replication deferred. UI
`kplatform-test-ui:phase1-step8`; exact stopped rollout container removed. Backend
roles/configuration unchanged; PID handoff stays
`.tools/notifications-validation/local-pids.json`. Ignored evidence:
`.tools/phase1-step8-validation/`, `.tools/step8-*`. No Fedora resource validation,
host/network/workload/monitoring/backup changes, dependency/migration changes or
production/HA approval. Step 9 must perform full supported-auth import/worker/UI
qualification with disposable forwarding-fault isolation and cleanup; Step 10
reviews all closure evidence. Existing production review findings remain open.

## December 8, 2026: Phase 1 Step 9 bounded live qualification complete

Thomas authorized Step 9 after Step 8 was committed/pushed as `16b24c9`. Guide:
`documentation/phase-1-live-validation.md`; fresh evidence is in the checklist's
Step 9 record. Thomas subsequently authorized committing/pushing the Step 9
evidence and completing Step 10. Preserve qualification limits during closure.

Local UI/API/native roles and test PostgreSQL/Redis/Keycloak/Mailpit passed
preflight; original Fedora had two Ready nodes/17 healthy active Pods. A loopback
TCP relay passed TLS bytes to the original API with original CA/hostname/IP
verification enabled. Only two disposable registrations used the relay. Admin
certificate paste import and operator token file import succeeded through real
workers. Token came from a 15-minute TokenRequest on an owned Namespace/SA and
get/list-only ClusterRole/binding, with no Secret access or workload mutation.
Kubeconfigs/tokens/private keys stayed in memory; file upload used a memory buffer.

All three roles passed live API health/Nodes/namespaces/Pods/events/topology reads,
utilization, selected Node search/pinned dialogs/reload, namespace→Pods/node filters,
refresh/empty namespace/events/topology/mobile UI. Viewer import UI/API denied write;
no node/workload actions were executed. Existing Prometheus node_disk data was
usable. Metrics-server was unavailable: request/capacity fallback and disabled
viewer install control passed, not live measured CPU/memory accuracy.

Stopping only the relay produced real unavailable/503 and retained-health views
while original direct access, platform readiness and partial broader search stayed
usable. This is independent access paths to the same physical Fedora cluster,
not a real host/control-plane outage or general latency/RTO certification. Restore
of the same relay plus two reconnect operations recovered current health. Four
successful operations had real worker identities; inline mode was disabled.

UID/ownership-guarded cleanup removed both registrations, both independent encrypted
credentials, Namespace/SA/ClusterRole/binding and relay. Logins logged out; original
credential ID/ciphertext and endpoint/TLS overrides unchanged. Original active Pod
UID set preserved; final two Ready nodes/17 healthy active Pods, all owned RBAC
absent, no active operations/Command Center sessions, backups paused and replication
deferred. UI/API and one process per role verified. UI remains
`kplatform-test-ui:phase1-step8`; native config/processes unchanged, PID handoff
`.tools/notifications-validation/local-pids.json`. No rollout was needed.

Initial harness kubeconfig used a null TLS name; cleanup passed and the corrected
run used original verified identity. Supplemental Pod selector was corrected to
its actual link. No application change or new automated test/build rerun was
needed. Existing Step 8 automated/fixture evidence remains separately identified;
no dependency/migration/host/network/workload/monitoring/backup changes or new
production/HA approval. Ignored evidence `.tools/phase1-step9-validation/` includes
preflight/live/views/postflight metadata and private drivers. Step 10 owns final
matrix reconciliation and closure; existing production findings remain open.

## December 8, 2026: Phase 1 Step 10 closure complete

Thomas authorized committing/pushing Step 9, then completing Step 10. Step 9 is
on GitHub as `4849364`; Step 8 as `16b24c9`. **Phase 1 is functionally complete:
all ten steps and 39 acceptance criteria passed within the documented contract.**
No required Phase 1 item is deferred. Final matrix, evidence, limits and usage:
`documentation/phase-1-closure.md`; checklist Step 10 records the decision.
Thomas subsequently authorized committing and pushing this Phase 1 closure
milestone. **Await Thomas's next instruction; do not start another feature, phase,
drill or production hardening automatically.**

Reviewed criteria against the existing 247-backend/72-frontend Step 8 checks,
three-role maintained fixture UI runner, earlier targeted browser tests and Step 9
real Fedora certificate/token import, four worker operations, three-role reads/
navigation, forwarding fault/recovery and cleanup. No new suite, audit or live drill
was run for documentation closure. Corrected stale current matrix/plan/README/
loose-ends/guide status and architecture's resource-search description; historical
dated handoffs remain snapshots, not pending-work instructions.

Supported generic imports remain embedded CA plus certificate/key or bearer token
over verified HTTPS; external files/auth plugins/insecure transports are rejected.
No automatic generic token renewal. Health/SSH and metric sample freshness, partial
inventory lower bounds and measured-vs-requested resources remain explicit. Search
is bounded metadata enumeration (six-second budget/eight registrations/500 objects
per source, four in flight per request/eight per process, 50 UI hits/ten per kind),
not an exhaustive index. Live CPU/memory readings were unavailable in Fedora;
fixture accuracy and live fallback evidence are separately identified. Existing
Prometheus filesystem measurements passed; no addon was installed. Relay-fault
qualification used independent access paths to one physical Fedora cluster,
not actual control-plane loss, general latency SLOs or multi-cluster HA.

Production review findings remain open; the review now links functional closure
without changing its release decision or presenting a new dependency audit.
Later-phase forms/explorer, provider/HA/storage qualification, administration and
integration work remain in the loose-ends table. Independent repository replication
stays deferred; leave monitoring backup schedules paused. Do not regenerate the
dated Help/PDF overview solely to change historical claims.

No application/dependency/migration/configuration/host/network/workload/backup
change for Step 10. Last tested environment is Step 9's unchanged original settings,
two Ready nodes/17 healthy active Pod identities, no fixtures or active work/sessions,
UI/API/native roles healthy. UI `kplatform-test-ui:phase1-step8`; PID handoff remains
`.tools/notifications-validation/local-pids.json`. This is as-tested evidence,
not a continuing availability guarantee. Step 10 checks cover criteria uniqueness,
source/evidence/file/anchor links, stale-current-status review and diff/secret patterns.

## December 8, 2026: Phase 2 completion plan documented; implementation unstarted

Thomas requested a Phase 2 plan comparable to Phase 1 using the loose ends and
relevant project information. Added `documentation/phase-2-completion-plan.md`:
14 focused steps, all unstarted. The plan preserves the original thirteen Phase 2
items inside the repo and explicitly adds broader guided forms/generic API-resource
exploration from the approved loose-ends carryover. Original prompt, current
workload/apply/CRD/provider-schema code and existing tests were inspected; no runtime
or new test execution is claimed from this planning task.

Steps: acceptance checklist; consistent read/detail workspaces; shared review/edit/
mutation safeguards; Pod/Deployment/ReplicaSet forms; StatefulSet/DaemonSet forms;
Job/CronJob forms; Service form; ConfigMap/Secret forms; explorer backend/policies;
explorer UI/schema editing; actions/logs/events/terminal consistency; automated
acceptance; isolated live workload validation/cleanup; final closure documentation.
Common-field/action/schema limits must be frozen in Step 1. Existing Deployment,
YAML/action/streaming/Secret/CRD implementations are foundations to reuse, not
features to recreate. Do not bypass reserved/runtime, Secret reveal or CRD policies
with a generic proxy. Dedicated forms and schema forms do not imply arbitrary
operator-specific wizards or complete OpenAPI support.

README/loose ends now link the plan and distinguish implemented Phase 2 foundations
from unfinished closure work. **This request authorizes planning only. Do not begin
Step 1, implement features, change workloads/access/hosts/packages, run drills, or
commit/push without Thomas's instruction.** Phase 1 remains closed; production
gates, preview integrations and deferred replication remain separate. Keep backup
schedules paused. Plan/docs are uncommitted; baseline is `2b484ea`.

## December 8, 2026: Phase 2 Step 1 acceptance checklist complete

Thomas authorized Step 1. Added `documentation/phase-2-acceptance-checklist.md`:
14 requirement groups and 56 uniquely identified unchecked criteria. It maps all
thirteen original items, guided forms/generic explorer carryovers and retained
controller/terminal behavior to current code/tests and delivery-step evidence owners.
Defines ten-kind create/read/edit/delete/action matrix, common form fields and
YAML-only boundaries, controller/immutable/allocated-field handling, sensitive key
intent, role/tenant/review/SSA-conflict policy and fail-closed explorer eligibility.
Catalog/schema/object/stream ceilings are acceptance targets, not current measured
behavior; Step 9/12 must explicitly document any justified changes. Existing tests
were inspected, not executed. Step 12 owns consolidated automated evidence, Step 13
isolated live qualification including real bound PVC persistence and UID-safe
cleanup, Step 14 closure. A missing safe PVC leaves that gate open; emptyDir cannot
satisfy persistence. No arbitrary proxy/CRD/security-policy bypass is allowed.

Plan, README and loose ends now mark **Step 1 complete, Steps 2–14 unstarted**.
All 56 product criteria remain unchecked pending evidence. This was documentation
only: no source/dependency/runtime/host/access changes, test suite execution or
live drill. Phase 1/production/replication boundaries unchanged; backups paused.
Do not begin Step 2 or commit/push without instruction. The prior plan/docs and
this checklist are uncommitted against `2b484ea`; preserve them.

## December 8, 2026: Phase 2 Step 2 core workspaces complete

Thomas authorized Step 2. Implemented P2-01a–01d; 52 of 56 product criteria remain
pending. Shared workload tables now retain namespace/filter/target UID/detail tab
in URLs and handle direct/history/reload links and top-bar cluster reset. Name
filter uses optimistic state to prevent lost characters while URL navigation is
pending. Common UID-pinned owner links replace duplicate Owner columns; related
Pods/Jobs and cluster/Node Pod inventories link to the appropriate workload view.
Unsupported owner kinds remain references. Existing Phase 1 search routes still
use the same guarded dialog. No architecture replacement or generic API proxy.

Backend rows add UID/resource version/owners, shared Pod views add UID, list
responses add coverage. Details independently report events/HPA/history/Pods/Jobs
failure/truncation and retain the readable main object. Owned Pods follow UID
owner chains rather than selector matches. Related counts are lower bounds when
sources are truncated; unavailable HPA coverage withholds policy controls.
Detail controls require a post-mount verified read; explicit UID must match and
older links pin the first verified UID for the dialog lifetime. Identity-keyed
remounts clear edit/reveal/confirmation state on target/context change. Main-read
errors/replacement hide tabs and controls. This is a browser read guard; server
mutation UID/version/review guarantees remain Step 3. Advanced forms/explorer and
remaining controller/log/event/terminal acceptance stay with their planned steps.

Validation: 90 workload/inventory/identity cases passed, 35 workload cases after
helper refinement, 53 inventory/Kubernetes after Pod UID changes (overlapping runs,
not additive unique totals); Ruff check/format; Mypy 220 files. Final Linux image
passed typecheck/lint, 77 frontend tests/14 files and production build. Maintained
`scripts/check-phase2-workspaces.py` passed all ten kinds under admin/operator/viewer
synthetic sessions on released localhost:3000: pinned owners, history/tabs/reload,
missing/replaced and legacy targets, in-flight cancellation, partial/empty/loading/
denied/namespace-failure/last-known states, rapid typing, cluster reset and keyboard/
mobile access. All API calls intercepted and mutations rejected. Earlier runner
polling/page-load timing issues were corrected; rapid typing exposed a real bug
fixed with optimistic state before the final clean release run.

Local `kplatform-test-ui:phase2-step2` and idle API reloaded, existing config and
worker/beat preserved. UI/API readiness, one process per role, no active operations/
Command Center sessions and paused backup schedules verified. No Fedora workload
mutation or live drill, grants, dependencies or migrations. Native temporary servers
and candidate stopped; exact stopped rollout container is removed after acceptance.
PID handoff remains `.tools/notifications-validation/local-pids.json` (API updated).
Ignored runtime evidence `.tools/phase2-step2-validation/`; validation command logs
are `/private/tmp/kplatform-phase2-step2-*`. Read the workspace doc for reproduction.

Plan/checklist/README/loose ends updated. Baseline `53cb885`; changes uncommitted/
unpushed. Do not start Step 3 or commit/push without instruction. Phase 1/production
and deferred independent backup replication boundaries unchanged; backups paused.

## Documentation entry points

**December 6, 2026 priority update:** Thomas explicitly deferred repository
replication because no independent storage destination is available. Do not start
that implementation/configuration until he resumes it. Mac-local archives do not
protect against Mac/archive-disk loss; another local directory/container would
not change the failure domain. Keep the validated backup schedule paused. Thomas
subsequently authorized and completed the bounded Command Center total-outage
validation; see the latest handoff above and `documentation/phase-8-remaining.md`.
Same-cluster endpoint cleanup recovery was subsequently implemented and validated
on December 7; see the latest handoff above. Broader HA qualification remains
separate work; do not start another drill or feature automatically.

- `README.md`: product status, setup, checks and phase roadmap.
- `documentation/phases-1-8-loose-ends.md`: phase-by-phase loose-ends table and
  functional-scope boundaries.
- `documentation/phase-2-completion-plan.md`: proposed fourteen-step Phase 2 closure
  plan, source-inspected baseline, required forms/explorer boundaries and done criteria;
  Steps 1–2 complete, Steps 3–14 unstarted.
- `documentation/phase-2-workspaces.md`: Step 2 read/navigation/UID/coverage contract,
  test reproduction, runtime evidence and limits.
- `documentation/phase-2-acceptance-checklist.md`: 56 criteria (four complete), requirement/
  source/test ownership, action/field/schema contracts and automated/live gates.
- `documentation/phase-1-closure.md`: final requirement/evidence matrix, supported
  behavior/limits, usage, exclusions and production-readiness separation.
- `documentation/phase-1-completion-plan.md`: ten-step Phase 1 completion plan;
  All ten steps complete within the closure contract; further work awaits instruction.
- `documentation/phase-1-acceptance-checklist.md`: requirement/source/test mapping,
  supported connection methods, measurable acceptance and Steps 1–10 completion evidence.
- `documentation/phase-1-live-validation.md`: certificate/token imports, three-role
  Fedora reads, forwarding-endpoint failure/recovery, cleanup and qualification limits.
- `documentation/phase-1-automated-acceptance.md`: acceptance/test mapping,
  focused backend regression command and maintained fixture UI runner with scope limits.
- `documentation/resource-search.md`: metadata search API, scope/identity,
  bounds/source coverage and completed Step 7 UI integration.
- `documentation/global-search.md`: dialog scope/controls, keyboard behavior,
  request cancellation, coverage and pinned detail/UID navigation.
- `documentation/dashboard-utilization.md`: dashboard sources/scope, CPU/memory
  sample validation and completeness, requests/capacity, SSH TTL and filesystem
  freshness/coverage boundaries.
- `documentation/cluster-registration.md`: supported import inputs/authentication,
  address/TLS settings, credential replacement/reconnect, duplicates and unregister.
- `documentation/cluster-health.md`: observation freshness/source contract, partial
  source handling, failure/recovery, bounded reads and concurrency/isolation evidence.
- `documentation/cluster-inventory.md`: enumeration/rollup coverage, count definitions,
  optional metrics/events, deep links, filters, refresh and selection/context behavior.
- `documentation/production-readiness-review.md`: current release decision,
  dependency-audit findings and PR-01–PR-10 acceptance/qualification plan.
- `documentation/command-center-connection-recovery.md`: reviewed same-cluster API
  endpoint recovery while session cleanup remains pending, safeguards and evidence.
- `documentation/kube-platfrom.pdf`: project/usage/HA guide. The account menu's
  **Help** opens `/help`, a searchable web version of its HTML source with 23 topics
  and 77 sections, matching-section previews/expansion and full-topic browsing.
  PDF download remains optional. Regenerate assets with
  `python scripts/generate-help-guide.py`; do not hand-edit
  `frontend/features/help/guide.json`. The generated content/PDF live inside the
  frontend Docker context (see `frontend/README.md`). This remains a dated overview
  snapshot, not an automatic update of historical product/HA claims.
  December 7 validation: typecheck, lint, all 49 frontend tests and production
  build passed. Browser checks passed as platform-admin, operator and viewer:
  profile navigation, section search/expansion, full-topic browsing, diagrams,
  no-match/reset, identical PDF download and phone-width layout/account access.
  Help validation UI image: `kplatform-test-ui:searchable-help`; stopped rollout
  containers were removed after verification. Runtime evidence is ignored under
  `.tools/help-page-validation/`.
- `documentation/architecture.md`: module contracts, orchestration, security and frontend patterns.
- `documentation/enterprise-administration.md`: Phase 7 behavior, identity setup, role semantics and remaining work.
- `documentation/cluster-integrations.md`: distribution/provider compatibility, prerequisites, lifecycle limits and preview status.
- `documentation/api.md`: API conventions/endpoints; runtime OpenAPI is under `/api/v1/docs` by default.
- `documentation/configuration.md`: configuration and encryption-key rotation.
- `automation/README.md`: installer automation decision.

Maintain this root file as a concise project handoff when status or major decisions change. Do not store credentials or rely on attachments outside the repository for essential project context.
