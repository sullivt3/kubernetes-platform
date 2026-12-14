# Project Status

> **Single source of truth for AI agents and contributors.**
> Read this file before starting work and update it only when a milestone, step, or authorization state changes.
> Never treat historical dated snapshots in [`documentation/handoffs/`](handoffs/2026-11-to-12.md) as active authorization.

**Last updated:** December 14, 2026
**Git baseline:** branch `claude` (Steps 4–12 and Step 8b committed and pushed; not merged); parent of Step 4 is `5cf571c`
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
| **Phase 2 — Workloads (Foundations + Steps 1–12)** | Core resource views, YAML dry-run/diff/apply, pod logs/events/terminals; **Step 1** (56-criterion acceptance checklist), **Step 2** (URL/filter/UID-pinned workspaces), **Step 3** (encrypted server-bound reviews, action UID/version guards, safe conflicts/errors/partial outcomes), **Step 4** (shared multi-container Pod/Deployment/ReplicaSet create/edit forms, lossless edits, immutable-field refusal, owner acknowledgement) **Step 5** (StatefulSet/DaemonSet forms, observed rollout, service/storage prerequisites; real-PVC criterion pending Step 13) **Step 6** (Job/CronJob forms, schedule/timeZone validation, Run now identity, truthful suspend, observed Job outcomes) **Step 7** (Service form on the shared builder, allocated-field edits, observed endpoints/addresses; live connectivity pending Step 13) and **Step 8** (ConfigMap/Secret forms, explicit per-key intent, server-filled kept Secret values, guarded-replace edits; live consumers pending Step 13) and **Step 9** (generic explorer backend: bounded catalog, scoped metadata reads, audited reveal, reviewed dynamic changes) and **Step 10** (API explorer UI: retained URL identity, audited form schema, generated forms with reviewed YAML fallback; verified live) and **Step 11** (accepted-versus-observed actions, visible autoscaler conflicts, Run now retry identity, container-exact bounded logs, UID-scoped events, hardened terminals, value-free apply rejections; verified live) and **Step 12** (all 56 criteria mapped to named tests, route-wide real-principal authorization tests, combined fixture browser runner); 51/56 criteria verified | [`phase-2-completion-plan.md`](phase-2-completion-plan.md), [`phase-2-workspaces.md`](phase-2-workspaces.md), [`phase-2-mutations.md`](phase-2-mutations.md) |
| **Phases 3–5 — Infra & Lifecycle** | SSH registration/inspection/discovery/address update, Local Docker provisioning, kubeadm HA/node lifecycle/upgrades/firewalld automation, plus preview Proxmox/vSphere/cloud VM & EKS/AKS/GKE/Kind/k3d/K3s/RKE2 paths | [`cluster-integrations.md`](cluster-integrations.md) |
| **Phase 6 — Networking & Storage** | Services, Ingress, Gateway API, NetworkPolicies, live DNS diagnostics, PV/PVC/StorageClasses/CSI inventory, NFS CSI lifecycle (preview), quotas/limits, Velero/platform backup & restore | [`backup-restore.md`](backup-restore.md) |
| **Phase 7 — Enterprise Admin (Core)** | OIDC login, server-side sessions, org/project memberships, application RBAC, Kubernetes Roles/ServiceAccounts/Security policies/posture reporting | [`enterprise-administration.md`](enterprise-administration.md) |
| **Phase 8 — Advanced Ops (Selected)** | Prometheus/Grafana monitoring, Loki log search, alerts & bounded pod remediation, Helm (HTTPS/OCI), GitOps (HTTPS/SSH, auto-reconcile, pruning, Argo/Flux, webhooks), CRDs + conversion services, Custom Workflows + schedules, Command Center (summaries, reviewed mutations, interactive sessions, GHCR runtime, encrypted recording), external notifications, bounded observability recovery & same-cluster endpoint recovery | [`phase-8-remaining.md`](phase-8-remaining.md), [`observability-recovery-plan.md`](observability-recovery-plan.md) |

---

## 3. Currently In Progress

- **Phase 2 — Step 12 complete (committed and pushed):** [phase-2-automated-acceptance.md](phase-2-automated-acceptance.md) maps all 56 criteria to named backend tests, frontend test titles and browser checks, with the open live gates; a test fails if a reference stops resolving.
  - `backend/tests/test_phase2_acceptance.py` checks every workload and explorer route with real principals: another project or organization gets 404 with no Kubernetes request, and viewers are refused every write, reveal, schema and terminal before Kubernetes. Its route table must equal the served routes. `scripts/check-phase2-acceptance.py` runs the four fixture browser runners for platform-admin, operator and viewer.
  - Checklist: **51 of 56** verified (P2-14a–14b added); **5 pending**: P2-04d, P2-06d, P2-07d and P2-14c need the Step 13 live gate, and P2-14d is Step 14. Next is Step 13; await explicit authorization.
  - Validation: focused Phase 2 backend tests (270) passed, with Ruff, format and Mypy clean; no application code changed since the Step 11 full suite (1,557 passed). Frontend typecheck, lint and 138 Vitest tests passed. The combined browser runner passed for all three roles against :3000 (`phase2-step11`, unchanged). API, worker, beat and backup schedules unchanged.
  - Evidence: [Step 12 section of the checklist](phase-2-acceptance-checklist.md#step-12-completion-evidence--december-14-2026). Step 11 (verified by a Level 1 live run) is committed and pushed.

## 4. What Still Needs To Be Done

See [`phases-1-8-loose-ends.md`](phases-1-8-loose-ends.md) for the consolidated cross-phase summary.

1. **Phase 2 Closure (Steps 13–14, plus P2-04d/P2-06d/P2-07d live evidence):**
   - Steps 1–12 are complete within their documented contracts (P2-04d, P2-06d and P2-07d await Step 13); 5 criteria remain pending.
   - **Steps 13–14** remain unstarted (awaiting authorization per step): isolated live validation and Phase 2 closure.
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

- **Do not** start new phases, unapproved steps (including Phase 2 Steps 13–14), live drills, or production hardening without explicit user authorization.
- **Repository replication is explicitly deferred** (no independent off-host storage destination is available); keep the validated observability backup schedule **paused**.
- **Do not** regenerate `documentation/kube-platfrom.pdf` or `frontend/features/help/guide.json` solely to rewrite historical snapshots; when regenerating intentionally, run `python scripts/generate-help-guide.py` rather than hand-editing `guide.json`.

---

## 6. How Agents Should Update This File

When you finish a milestone, authorized step, or schema migration:
1. Update **Last updated**, **Git baseline**, and **Alembic migration head** (if changed).
2. Move completed items from **Currently In Progress** to **What Has Been Completed** and update criterion counts.
3. Keep this file **concise (~100–130 lines)**—put detailed step evidence in the relevant phase doc (`documentation/phase-*.md`) or `documentation/handoffs/`, not in root `AGENTS.md`.
