# Project Status

> **Single source of truth for AI agents and contributors.**
> Read this file before starting work and update it only when a milestone, step, or authorization state changes.
> Never treat historical dated snapshots in [`documentation/handoffs/`](handoffs/2026-11-to-12.md) as active authorization.

**Last updated:** December 14, 2026
**Git baseline:** branch `claude` (Steps 4–13 and Step 8b committed and pushed; not merged); parent of Step 4 is `5cf571c`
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
| **Phase 2 — Workloads (Foundations + Steps 1–13)** | Core resource views, YAML dry-run/diff/apply, pod logs/events/terminals; **Step 1** (56-criterion acceptance checklist), **Step 2** (URL/filter/UID-pinned workspaces), **Step 3** (encrypted server-bound reviews, action UID/version guards, safe conflicts/errors/partial outcomes), **Step 4** (shared multi-container Pod/Deployment/ReplicaSet create/edit forms, lossless edits, immutable-field refusal, owner acknowledgement) **Step 5** (StatefulSet/DaemonSet forms, observed rollout, service/storage prerequisites; real-PVC criterion verified in Step 13) **Step 6** (Job/CronJob forms, schedule/timeZone validation, Run now identity, truthful suspend, observed Job outcomes) **Step 7** (Service form on the shared builder, allocated-field edits, observed endpoints/addresses; live connectivity verified in Step 13) and **Step 8** (ConfigMap/Secret forms, explicit per-key intent, server-filled kept Secret values, guarded-replace edits; live consumers verified in Step 13) and **Step 9** (generic explorer backend: bounded catalog, scoped metadata reads, audited reveal, reviewed dynamic changes) and **Step 10** (API explorer UI: retained URL identity, audited form schema, generated forms with reviewed YAML fallback; verified live) and **Step 11** (accepted-versus-observed actions, visible autoscaler conflicts, Run now retry identity, container-exact bounded logs, UID-scoped events, hardened terminals, value-free apply rejections; verified live) and **Step 12** (all 56 criteria mapped to named tests, route-wide real-principal authorization tests, combined fixture browser runner) and **Step 13** (isolated live validation across ten kinds; real bound claim on a disposable hostPath PV; drift check fixed for Pod token volumes and Job UIDs); 55/56 criteria verified | [`phase-2-completion-plan.md`](phase-2-completion-plan.md), [`phase-2-workspaces.md`](phase-2-workspaces.md), [`phase-2-mutations.md`](phase-2-mutations.md) |
| **Phases 3–5 — Infra & Lifecycle** | SSH registration/inspection/discovery/address update, Local Docker provisioning, kubeadm HA/node lifecycle/upgrades/firewalld automation, plus preview Proxmox/vSphere/cloud VM & EKS/AKS/GKE/Kind/k3d/K3s/RKE2 paths | [`cluster-integrations.md`](cluster-integrations.md) |
| **Phase 6 — Networking & Storage** | Services, Ingress, Gateway API, NetworkPolicies, live DNS diagnostics, PV/PVC/StorageClasses/CSI inventory, NFS CSI lifecycle (preview), quotas/limits, Velero/platform backup & restore | [`backup-restore.md`](backup-restore.md) |
| **Phase 7 — Enterprise Admin (Core)** | OIDC login, server-side sessions, org/project memberships, application RBAC, Kubernetes Roles/ServiceAccounts/Security policies/posture reporting | [`enterprise-administration.md`](enterprise-administration.md) |
| **Phase 8 — Advanced Ops (Selected)** | Prometheus/Grafana monitoring, Loki log search, alerts & bounded pod remediation, Helm (HTTPS/OCI), GitOps (HTTPS/SSH, auto-reconcile, pruning, Argo/Flux, webhooks), CRDs + conversion services, Custom Workflows + schedules, Command Center (summaries, reviewed mutations, interactive sessions, GHCR runtime, encrypted recording), external notifications, bounded observability recovery & same-cluster endpoint recovery | [`phase-8-remaining.md`](phase-8-remaining.md), [`observability-recovery-plan.md`](observability-recovery-plan.md) |

---

## 3. Currently In Progress

- **Phase 2 — Step 13 complete (committed and pushed):** an isolated live run against the lab cluster, through the platform API, terminals and the :3000 UI, in an owned namespace with an owned namespace-scoped identity.
  - It covered all ten kinds (create, read, edit, confirmed delete), batch apply, rollout and rollback, scale and restart, Run now and suspend. It also covered live Service connectivity, ConfigMap/Secret consumers seeing form edits, logs, events and terminals, explorer changes and viewer denials.
  - StatefulSet data survived Pod recreation on a claim bound to a disposable 64Mi hostPath PV (Thomas's decision; not CSI or dynamic-provisioning evidence).
  - Cleanup used UID checks and restored the 17 baseline Pods, the 4 monitoring PVs and the original connection. **Five empty directories remain on tsnode1** under `/var/lib/kplatform-phase2/`; removing them needs host access.
  - Two live defects were fixed with regression tests: reviewed Pods with the default token mount and reviewed Jobs could never be applied (drift check). `drift_comparable()` in `kubernetes/apply.py` now normalizes only the admission token volume name and the object's own dry-run UID.
  - Checklist: **55 of 56** verified; only P2-14d (Step 14) is pending. Await explicit authorization for Step 14.
  - Validation: 216 focused tests plus the 4 new ones passed; Ruff, format and Mypy clean; full backend suite 1,567 passed. Evidence: [Step 13 section](phase-2-acceptance-checklist.md#step-13-completion-evidence--december-14-2026). The local API was restarted to load the fix (pid 92286). The UI (`phase2-step11`), worker, beat and backup schedules are unchanged.

## 4. What Still Needs To Be Done

See [`phases-1-8-loose-ends.md`](phases-1-8-loose-ends.md) for the consolidated cross-phase summary.

1. **Phase 2 Closure (Step 14):**
   - Steps 1–13 are complete within their documented contracts; only P2-14d remains pending.
   - **Step 14** (Phase 2 closure) remains unstarted and awaits authorization.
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

- **Do not** start new phases, unapproved steps (including Phase 2 Step 14), live drills, or production hardening without explicit user authorization.
- **Repository replication is explicitly deferred** (no independent off-host storage destination is available); keep the validated observability backup schedule **paused**.
- **Do not** regenerate `documentation/kube-platfrom.pdf` or `frontend/features/help/guide.json` solely to rewrite historical snapshots; when regenerating intentionally, run `python scripts/generate-help-guide.py` rather than hand-editing `guide.json`.

---

## 6. How Agents Should Update This File

When you finish a milestone, authorized step, or schema migration:
1. Update **Last updated**, **Git baseline**, and **Alembic migration head** (if changed).
2. Move completed items from **Currently In Progress** to **What Has Been Completed** and update criterion counts.
3. Keep this file **concise (~100–130 lines)**—put detailed step evidence in the relevant phase doc (`documentation/phase-*.md`) or `documentation/handoffs/`, not in root `AGENTS.md`.
