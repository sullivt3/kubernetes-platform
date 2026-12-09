# Project Status

> **Single source of truth for AI agents and contributors.**
> Read this file before starting work and update it only when a milestone, step, or authorization state changes.
> Never treat historical dated snapshots in [`documentation/handoffs/`](handoffs/2026-11-to-12.md) as active authorization.

**Last updated:** December 9, 2026
**Git baseline:** Step 4 is committed on branch `claude` (not yet merged); its parent is `5cf571c` (`feat: complete Phase 2 reviewed workload mutations`)
**Alembic migration head:** `0023` (reviewed observability backup schedules)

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
| **Phase 0 — Foundation** | API/UI foundations, PostgreSQL/Alembic (`0001`–`0023`), Celery + Redis orchestration, encrypted secrets, audit trail, provider contracts | [`architecture.md`](architecture.md) |
| **Phase 1 — Connectivity (Closed)** | All 10 steps and 39 acceptance criteria complete: cluster import, health probes, inventory, dashboard utilization, global metadata resource search, automated & bounded Fedora validation | [`phase-1-closure.md`](phase-1-closure.md) |
| **Phase 2 — Workloads (Foundations + Steps 1–4)** | Core resource views, YAML dry-run/diff/apply, pod logs/events/terminals; **Step 1** (56-criterion acceptance checklist), **Step 2** (URL/filter/UID-pinned workspaces), **Step 3** (encrypted server-bound reviews, action UID/version guards, safe conflicts/errors/partial outcomes) and **Step 4** (shared multi-container Pod/Deployment/ReplicaSet create/edit forms, lossless edits, immutable-field refusal, owner acknowledgement); 12/56 criteria verified | [`phase-2-completion-plan.md`](phase-2-completion-plan.md), [`phase-2-workspaces.md`](phase-2-workspaces.md), [`phase-2-mutations.md`](phase-2-mutations.md) |
| **Phases 3–5 — Infra & Lifecycle** | SSH registration/inspection/discovery/address update, Local Docker provisioning, kubeadm HA/node lifecycle/upgrades/firewalld automation, plus preview Proxmox/vSphere/cloud VM & EKS/AKS/GKE/Kind/k3d/K3s/RKE2 paths | [`cluster-integrations.md`](cluster-integrations.md) |
| **Phase 6 — Networking & Storage** | Services, Ingress, Gateway API, NetworkPolicies, live DNS diagnostics, PV/PVC/StorageClasses/CSI inventory, NFS CSI lifecycle (preview), quotas/limits, Velero/platform backup & restore | [`backup-restore.md`](backup-restore.md) |
| **Phase 7 — Enterprise Admin (Core)** | OIDC login, server-side sessions, org/project memberships, application RBAC, Kubernetes Roles/ServiceAccounts/Security policies/posture reporting | [`enterprise-administration.md`](enterprise-administration.md) |
| **Phase 8 — Advanced Ops (Selected)** | Prometheus/Grafana monitoring, Loki log search, alerts & bounded pod remediation, Helm (HTTPS/OCI), GitOps (HTTPS/SSH, auto-reconcile, pruning, Argo/Flux, webhooks), CRDs + conversion services, Custom Workflows + schedules, Command Center (summaries, reviewed mutations, interactive sessions, GHCR runtime, encrypted recording), external notifications, bounded observability recovery & same-cluster endpoint recovery | [`phase-8-remaining.md`](phase-8-remaining.md), [`observability-recovery-plan.md`](observability-recovery-plan.md) |

---

## 3. Currently In Progress

- **Phase 2 — Step 4 complete (committed and pushed to branch `claude`, not merged):** shared Pod/Deployment/ReplicaSet forms. Step 3 is `5cf571c`.
  - Checklist: **12 of 56** verified; **44 pending**. Next is Step 5 (StatefulSet/DaemonSet forms); await explicit authorization.
  - Local test UI now runs `kplatform-test-ui:phase2-step4` (includes regenerated in-app Help/PDF for the new forms); API/worker/beat unchanged, backups paused. No live Fedora workload mutation/drill.
  - Evidence: [Step 4 section of the checklist](phase-2-acceptance-checklist.md#step-4-completion-evidence--december-9-2026). Frontend/Linux checks, three-role fixture browser runs, Ruff and Mypy passed. The full backend suite gave 1,485 passed and 1 failed. The failure predated Step 4 (a stale Command Center test fixture, see checklist) and has since been fixed.

---

## 4. What Still Needs To Be Done

See [`phases-1-8-loose-ends.md`](phases-1-8-loose-ends.md) for the consolidated cross-phase summary.

1. **Phase 2 Closure (Steps 5–14):**
   - Steps 1–4 are complete within their documented contracts; 44 criteria remain pending.
   - **Steps 5–14** remain unstarted (awaiting authorization per step): guided forms for StatefulSets/DaemonSets/Jobs/CronJobs/Services/ConfigMaps/Secrets, generic API-resource explorer backend & UI, action/logs/events/terminal consistency, automated acceptance, isolated live validation, and Phase 2 closure.
   - Tracked in [`phase-2-completion-plan.md`](phase-2-completion-plan.md) and [`phase-2-acceptance-checklist.md`](phase-2-acceptance-checklist.md).
2. **Phase 7 — Enterprise Hardening & Validation:**
   - Expanded OIDC/session/isolation test coverage, audit log filtering/reporting, credential access review, external secrets-store options, Velero restore validation against target storage, general API rate limiting, and TLS/reverse-proxy guidance ([`enterprise-administration.md`](enterprise-administration.md)).
3. **Phases 3–6 & 8 — Live Qualification & Remaining Features:**
   - Live-environment validation of preview integrations (Proxmox, vSphere, cloud providers, EKS/AKS/GKE, K3s/RKE2/Kind/k3d, NFS CSI, Velero workload-volume restore) and HA/upgrade/failure qualification.
   - Remaining Phase 8 items: **Administration → Integrations** page, write-capable scoped Command Center profiles, broader workflow actions, uninterrupted timed RTO certification ([`phase-8-remaining.md`](phase-8-remaining.md)).
4. **Production Readiness Gates (`PR-01`–`PR-10`):**
   - Open release gates and dependency findings tracked in [`production-readiness-review.md`](production-readiness-review.md).

---

## 5. Explicit Holds and Operational Constraints

- **Do not** start new phases, unapproved steps (including Phase 2 Steps 5–14), live drills, or production hardening without explicit user authorization.
- **Repository replication is explicitly deferred** (no independent off-host storage destination is available); keep the validated observability backup schedule **paused**.
- **Do not** regenerate `documentation/kube-platfrom.pdf` or `frontend/features/help/guide.json` solely to rewrite historical snapshots; when regenerating intentionally, run `python scripts/generate-help-guide.py` rather than hand-editing `guide.json`.

---

## 6. How Agents Should Update This File

When you finish a milestone, authorized step, or schema migration:
1. Update **Last updated**, **Git baseline**, and **Alembic migration head** (if changed).
2. Move completed items from **Currently In Progress** to **What Has Been Completed** and update criterion counts.
3. Keep this file **concise (~100–130 lines)**—put detailed step evidence in the relevant phase doc (`documentation/phase-*.md`) or `documentation/handoffs/`, not in root `AGENTS.md`.
