# Project Status

> **Single source of truth for AI agents and contributors.**
> Read this file before starting work and update it only when a milestone, step, or authorization state changes.
> Never treat historical dated snapshots in [`documentation/handoffs/`](handoffs/2026-11-to-12.md) as active authorization.

**Last updated:** December 18, 2026
**Git baseline:** branch `claude` (Phase 2 Steps 4–14 and 8b, and Phase 3 Steps 1–9, committed and pushed; not merged); parent of Phase 2 Step 4 is `5cf571c`
**Alembic migration head:** `0030` (machine provider check; applied to the live database)

---

## 1. Project Scope

`kubernetes-platform` is a production-aimed infrastructure provisioning and Kubernetes management web platform (comparable to Rancher, Portainer, Kubernetes Dashboard, and infrastructure automation tools).
See [`README.md`](../README.md) for product overview/setup and [`documentation/architecture.md`](architecture.md) for module contracts.

- **Targets:** Existing Linux servers over SSH (including Fedora 43/44/45), local Docker containers, Proxmox VE, vSphere, AWS, Azure, and GCP.
- **Distributions:** kubeadm (HA with kube-vip, existing endpoint, or AWS NLB), Kind, k3d, K3s, RKE2, EKS, AKS, and GKE.
- **Boundary:** Integrations marked **preview** follow real APIs and have simulator/unit coverage, not full live-environment qualification. Functional phase closure does not imply production or HA certification (`documentation/production-readiness-review.md`).

---

## 2. What Has Been Completed

| Phase / Area | Completed Scope | Key Reference |
|---|---|---|
| **Phase 0 — Foundation** | API/UI foundations, PostgreSQL/Alembic (`0001`–`0030`), Celery + Redis orchestration, encrypted secrets, audit trail, provider contracts | [`architecture.md`](architecture.md) |
| **Phase 1 — Connectivity (Closed)** | All 10 steps and 39 acceptance criteria complete: cluster import, health probes, inventory, dashboard utilization, global metadata resource search, automated & bounded Fedora validation | [`phase-1-closure.md`](phase-1-closure.md) |
| **Phase 2 — Workloads (Closed)** | All 14 steps and 56 acceptance criteria complete: workspaces for ten core kinds, reviewed YAML and guided create/edit forms (Pod/Deployment/ReplicaSet/StatefulSet/DaemonSet/Job/CronJob, Service, ConfigMap, Secret), guarded actions, logs/events/terminals, API explorer with schema-generated forms, route-wide authorization tests and an isolated live validation (StatefulSet persistence on a hostPath PV, not CSI) | [`phase-2-closure.md`](phase-2-closure.md) |
| **Phases 3–5 — Infra & Lifecycle** | SSH registration/inspection/discovery/address update, Local Docker provisioning, kubeadm HA/node lifecycle/upgrades/firewalld automation, plus preview Proxmox/vSphere/cloud VM & EKS/AKS/GKE/Kind/k3d/K3s/RKE2 paths | [`cluster-integrations.md`](cluster-integrations.md) |
| **Phase 6 — Networking & Storage** | Services, Ingress, Gateway API, NetworkPolicies, live DNS diagnostics, PV/PVC/StorageClasses/CSI inventory, NFS CSI lifecycle (preview), quotas/limits, Velero/platform backup & restore | [`backup-restore.md`](backup-restore.md) |
| **Phase 7 — Enterprise Admin (Core)** | OIDC login, server-side sessions, org/project memberships, application RBAC, Kubernetes Roles/ServiceAccounts/Security policies/posture reporting | [`enterprise-administration.md`](enterprise-administration.md) |
| **Phase 8 — Advanced Ops (Selected)** | Prometheus/Grafana monitoring, Loki log search, alerts & bounded pod remediation, Helm (HTTPS/OCI), GitOps (HTTPS/SSH, auto-reconcile, pruning, Argo/Flux, webhooks), CRDs + conversion services, Custom Workflows + schedules, Command Center (summaries, reviewed mutations, interactive sessions, GHCR runtime, encrypted recording), external notifications, bounded observability recovery & same-cluster endpoint recovery | [`phase-8-remaining.md`](phase-8-remaining.md), [`observability-recovery-plan.md`](observability-recovery-plan.md) |

---

## 3. Currently In Progress

- **Phase 3 — Steps 1–9 complete, committed and pushed; see below.** Phase 2 closed on December 14, 2026 (Step 14): [closure record](phase-2-closure.md). Steps 13 and 14 are committed and pushed to branch `claude`.
  - Step 14 wrote the closure record, checked P2-14d (**56 of 56**), reconciled the plan, checklist, automated map, README, loose ends and AGENTS, and corrected two stale in-app Help statements (Help regenerated with `scripts/generate-help-guide.py`). No other application code changed.
  - The five empty Step 13 directories on tsnode1 (`/var/lib/kplatform-phase2/`) were removed by Thomas on December 14, 2026.
  - Phase 3: the [Phase 3 completion plan](phase-3-completion-plan.md) (12 steps: SSH machines, trust, credentials, inspection, discovery, provider connections, Local Docker, recovery, live validation, closure; Proxmox and cloud are future development). **Step 1 complete** (December 15): the [Phase 3 acceptance checklist](phase-3-acceptance-checklist.md) defines 48 criteria.
  - **Step 2** (December 15): the machine inventory workspace and cross-links are done. **4 of 48** criteria are verified (01a–01d).
    - A project-registration 500 was fixed: migration `0024` (connection names unique per project).
    - Power state now has its own observation time: migration `0025`.
    - Tenancy was corrected: infrastructure is project-scoped with an entire-organization view, kept by decision.
    - A Level 1 live run on worker1 passed (35 checks) in the retained "Phase 3 live tests" organization. It was cleaned up, and the Default records were unchanged.
  - **Step 3** (December 15): SSH trust. **8 of 48** criteria are verified (02a–02d).
    - Optional expected fingerprint checked before login; trust records; `host_key_changed` and `auth_failed` states; fingerprint-bound, audited re-trust; SHA-1 `ssh-rsa`/DSA disabled.
    - Rolled out live together after an idle check. A Level 1 drill on worker1 passed 38 checks (wrong fingerprint, refused login, verified registration, changed key, re-trust guards, recovery). It was cleaned up, and the Default records were unchanged.
  - **Step 4** (December 15): credential lifecycle. **12 of 48** criteria are verified (03a–03d).
    - Usage per credential with each user's last check; delete shows the users (notification destinations now count); replace for every kind with re-validation; per-kind redaction tests.
    - Fixed: a provider error could store a secret unmasked in a connection's status message; the executor now also masks stored step outputs and results. No migration.
    - Rolled out live. A Level 1 drill on worker1 passed 53 checks (usage, guards, rotation to a refused key and back, audit, organization boundary, redaction). It was cleaned up, and the Default records were unchanged.
  - **Step 5** (December 17): explainable inspection. **16 of 48** criteria are verified (04a–04d).
    - The OS matrix and each check's pass/warn/fail rule are published from one source ([`machine-inspection.md`](machine-inspection.md), `GET /catalog/machine-inspection`, the machine details).
    - Each machine records its latest inspection (succeeded, partial or failed) apart from the age of its facts; unreadable facts are never read as zero or kept; re-inspection lists what changed and why.
    - Inspection is read-only: only the sudo probe and `detect.sh` run; the real script left no change in 14 OS containers.
    - Migration `0027`, applied live with Thomas's approval; API, worker, beat and UI rolled out after an idle check.
    - A Level 1 drill (re-inspection of worker1 and tsnode1; a failed inspection on the live worker) found one change-wording bug, which was fixed and redeployed (API and worker), then passed 38 checks. Findings: pod-network addresses are recorded as machine addresses (predates Step 5; filtering planned in Step 7), and worker1 has 1 GB free on /.
  - **Step 6** (December 17): connectivity health and address/removal lifecycle. **24 of 48** criteria are verified (05a–06d).
    - Each SSH result records its source (the monitor, or a linked operation); SSH liveness, power and Kubernetes node readiness are separate facts (the machine page shows the node with its own source).
    - Probing is bounded (4 at once, capped at half the DB pool; oldest first; half-interval budget; expiring cycles) and measured with a 200-machine fixture fleet: 6.7 s, at most 4 probes and 7 pooled connections.
    - Refusals name the blocking operation, the cluster or the address in use; removal is record-only and says so; the ⋯ column is pinned and the machine page has the same actions.
    - Migration `0028`, applied live with Thomas's approval; API, worker, beat and UI rolled out after an idle check. The first monitor cycle recorded `monitor` as the source for worker1 and tsnode1.
  - **Step 7** (December 17): network discovery. **28 of 48** criteria are verified (07a–07d).
    - Every target gets an outcome (SSH found, refused, timed out, unreachable, no SSH greeting, not probed); found servers show their inventory match; cancel is in the UI and a cancelled scan keeps its results, labelled partial.
    - Bounds published and shown (`GET /network-discovery/limits`); 1 running scan per user; fuller scan audit; viewers can read scans; Register opens normal registration and trusts nothing from the banner.
    - Inspection no longer records pod-network, tunnel or bridge addresses (`detect.sh` v3). No migration. Rolled out live (API, worker and UI) with Thomas's approval after an idle check. A Level 1 drill passed 33 checks: re-inspecting worker1 and tsnode1 dropped their Calico and `virbr0` addresses; a scan of just their two addresses found both, matched by endpoint.
    - Follow-up: the "Existing Kubernetes" check now passes for nodes of a cluster the platform manages, naming the cluster and role, and still warns for machines in any other cluster. Deployed; worker1 and tsnode1 confirmed after re-inspection.
  - **Step 8** (December 18): provider connections. **32 of 48** criteria are verified (08a–08d).
    - Each connection shows its credential (name and kind), endpoint, TLS mode, latest validation and owned machines, on the list and its own page; "Validating" only while a validation runs.
    - Failures are classified (credential refused, TLS, unreachable, not usable, different account or engine) and secret-free; identity fields cannot change while machines exist, and a validation reaching another account or engine is refused; provisioning needs a passing validation.
    - Imports are checked against the latest discovery and take its ownership marker; power and network need a platform-owned machine (an imported foreign Proxmox VM could be powered before).
    - Migration `0029`, applied live with Thomas's approval; API, worker and UI rolled out after an idle check (beat unchanged). A Level 1 drill through the UI passed 34 checks on this Mac's Docker and a dummy Proxmox endpoint; cleaned up, Default records unchanged.
  - **Step 9** (December 18): Local Docker provider. **36 of 48** criteria are verified (09a–09d).
    - Host requirements documented in [`local-docker.md`](local-docker.md) and checked by validation (Linux containers required; warnings for cgroup v1 and under 4 GB of memory).
    - New provider check: every minute for Local Docker (and "Check machines" for any provider) each machine is compared with its container; start failures, changed addresses or ports, detached networks, missing containers and an unreachable daemon show as "Needs attention".
    - Docker failures are coded and retryable (`disk_full`, `port_in_use`, `image_pull_failed`, `image_build_failed`); destroy also removes the platform's unused network and reports what it removed or left; discovery lists inventory machines whose container is gone.
    - Migration `0030`, applied live with Thomas's approval; API, worker, beat (new schedule) and UI rolled out after an idle check. A Level 1 drill through the UI passed 35 checks: a real machine provisioned on this Mac's Docker, restarted, power-cycled, disconnected and reconnected, and destroyed with cleanup reported; Docker and Default records unchanged.
  - Local stack (moved to a new machine, an Apple Silicon Mac, on December 18, 2026; see [`setup-on-new-machine-requirements.md`](setup-on-new-machine-requirements.md)):
    - The live DB was restored from a dump taken on the old machine (at `0028`; now `0030`); stored credentials decrypt with the carried-over key, and worker1, tsnode1 and `test-cluster` are reachable from the new machine.
    - :3000 runs `kplatform-test-ui:phase3-step9` (`phase3-step8` kept as the one backup image); API 24591, worker 24592 and beat 24593 run Step 9 code.
    - Docker Desktop caches the Local Docker node image `kplatform/local-node` (built by the Step 9 drill) and `ubuntu:24.04`.
    - Tooling was reinstalled, now from `scripts/install-tools.sh` and the pinned versions and checksums in `scripts/tools.lock`: Python 3.13.18, Node 24.24.0, kubectl 1.37.2 (Kustomize 5.8.1) and Helm 4.3.2, the versions GitOps rendering pins; age 1.3.2 (1.4 generates post-quantum keys by default, which the backup recipient check rejects); PostgreSQL 17 client.
    - Backup schedules stay paused.

## 4. What Still Needs To Be Done

See [`phases-1-8-loose-ends.md`](phases-1-8-loose-ends.md) for the consolidated cross-phase summary.

1. **Phase 7 — Enterprise Hardening & Validation:**
   - Expanded OIDC/session/isolation test coverage, audit log filtering/reporting, credential access review, external secrets-store options, Velero restore validation against target storage, general API rate limiting, and TLS/reverse-proxy guidance ([`enterprise-administration.md`](enterprise-administration.md)).
2. **Phases 3–6 & 8 — Live Qualification & Remaining Features:**
   - Live-environment validation of preview integrations (Proxmox, vSphere, cloud providers, EKS/AKS/GKE, K3s/RKE2/Kind/k3d, NFS CSI, Velero workload-volume restore) and HA/upgrade/failure qualification.
   - Remaining Phase 8 items: **Administration → Integrations** page, write-capable scoped Command Center profiles, broader workflow actions, uninterrupted timed RTO certification ([`phase-8-remaining.md`](phase-8-remaining.md)).
3. **Production Readiness Gates (`PR-01`–`PR-10`):**
   - Open release gates and dependency findings tracked in [`production-readiness-review.md`](production-readiness-review.md).

---

## 5. Explicit Holds and Operational Constraints

- **Do not** start new phases, unapproved steps, live drills, or production hardening without explicit user authorization.
- **Repository replication is explicitly deferred** (no independent off-host storage destination is available); keep the validated observability backup schedule **paused**.
- **Do not** regenerate `documentation/kube-platfrom.pdf` or `frontend/features/help/guide.json` solely to rewrite historical snapshots; when regenerating intentionally, run `python scripts/generate-help-guide.py` rather than hand-editing `guide.json`.

---

## 6. How Agents Should Update This File

When you finish a milestone, authorized step, or schema migration:
1. Update **Last updated**, **Git baseline**, and **Alembic migration head** (if changed).
2. Move completed items from **Currently In Progress** to **What Has Been Completed** and update criterion counts.
3. Keep this file **concise (~100–130 lines)**—put detailed step evidence in the relevant phase doc (`documentation/phase-*.md`) or `documentation/handoffs/`, not in root `AGENTS.md`.
