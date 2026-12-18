# Kubernetes Platform — Agent Guide

> **Multi-agent entrypoint:** Keep this file concise (< 15 KB) so every AI coding agent loads it reliably.
> Do **not** append dated handoff logs here; update [`documentation/STATUS.md`](documentation/STATUS.md) and the relevant plan/checklist instead.
> Historical handoffs (2026-11 through 2026-12-08) live in [`documentation/handoffs/2026-11-to-12.md`](documentation/handoffs/2026-11-to-12.md).

---

## 1. Mandatory Session Protocol

### Before making changes
1. **Read [`documentation/STATUS.md`](documentation/STATUS.md)** first for project scope, completed phases, active work, and explicit holds.
2. **Check `git status`** and preserve existing user or in-progress changes.
3. **Read the relevant area docs, module code, and tests** before editing.
   - If editing `frontend/`, also read [`frontend/AGENTS.md`](frontend/AGENTS.md) and consult `frontend/node_modules/next/dist/docs/` before writing code.
4. **Do not restart, scaffold a replacement, or revert to Phase 0.** This is an existing, substantially implemented platform.
5. **Stay strictly within authorized scope.** Do not implement unstarted phases/steps or run live infrastructure drills unless explicitly instructed.

### After completing a milestone or step
1. Run relevant backend/frontend checks (see Section 5) and report **only** checks actually executed and observed.
2. Update [`documentation/STATUS.md`](documentation/STATUS.md) and the relevant acceptance checklist (e.g., `documentation/phase-2-acceptance-checklist.md`). Never commit `.env` files, keys, or credentials.

---

## 2. Product Goal & Scope

Build a production-capable, extensible infrastructure provisioning and Kubernetes management platform (comparable in scope to Rancher, Portainer, Kubernetes Dashboard, and infrastructure automation tools) behind a unified web GUI:
- Provision machines (SSH Linux including Fedora 43/44/45, Local Docker, Proxmox, vSphere, AWS, Azure, GCP).
- Install and manage Kubernetes (kubeadm HA with kube-vip/existing endpoint/AWS NLB, Kind, k3d, K3s, RKE2, EKS, AKS, GKE).
- Manage clusters, workloads, networking/storage, security/RBAC, monitoring/logging, Helm, GitOps, CRDs, custom workflows, and Command Center.

Support is capability-specific. Distinguish implemented behavior, simulator coverage, live validation, and planned/preview work; never infer production readiness from a completed functional milestone.

---

## 3. Architecture & Technology Decisions

- **Frontend (`frontend/`):** Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS 4, shadcn/ui (Radix), TanStack Query, Lucide.
  - `app/` holds thin routes; `features/` holds feature UI; `components/` holds shared UI/layout/providers; `lib/api/` holds typed clients/hooks; `lib/navigation.ts` drives navigation and planned-feature pages.
- **Backend (`backend/app/`):** Python 3.12+, FastAPI, Pydantic 2, SQLAlchemy 2, Alembic (`migrations/`, head `0029`), PostgreSQL 17.
  - Modular monolith: `main.py` wires routes/auth, `api/` holds HTTP/WebSocket endpoints, `core/` holds config/errors/principal/encrypted secret storage, and `modules/` holds domain modules (organizations/identity, credentials, auditing, providers, infrastructure, cluster lifecycle, Kubernetes access, workloads, Helm, GitOps, custom workflows, command center).
  - Networking/storage shares the Kubernetes/workload modules; do **not** create parallel modules merely to match a suggested directory tree.
- **Orchestration (`backend/app/orchestration/`):** Celery 5 + Redis 7 with PostgreSQL-backed operations, steps, checkpoints, logs, and crash recovery. API, worker, and scheduler (`beat`) are separate process roles. SSE supplies live updates; WebSockets bridge pod/command terminals.
- **Infrastructure & Distributions:** Providers live in `modules/providers/implementations/`; SSH execution/inventory in `modules/infrastructure/`; distribution installers/plans in `modules/cluster_lifecycle/distributions/`. Keep infrastructure provisioning, host execution, and Kubernetes distribution installation separate via existing contracts/registries.
- **Deployment (`infrastructure/`):** `infrastructure/deployment/docker-compose.yml` provides PostgreSQL/Redis and optional backend services; `infrastructure/containers/backend.Dockerfile` packages the backend; the frontend runs separately.

### Established design choices (do not replace)
- **Installer automation:** Packaged, idempotent Bash scripts over SSH (`automation/README.md`), not Ansible (for Windows control-host compatibility).
- **Provisioning:** Provider APIs directly; Terraform/OpenTofu is not implemented.
- **Kubernetes API:** Custom REST client rather than the Kubernetes Python SDK.
- **Secrets:** Encrypted Fernet payloads with key IDs and rotation behind an abstraction (`core/`); Vault is not implemented.
- **Management plane independence:** An unavailable managed cluster must never make the management application inaccessible.

---

## 4. Non-Negotiable Rules to Preserve

- **Honest UI/API states:** Never simulate successful infrastructure actions or present sample data as live. Mark unavailable/planned/preview capabilities honestly; no inert buttons.
- **Tracked, recoverable operations:** Validate inputs; use proper loading/error/empty/success states; keep long-running mutations idempotent, checkpointed, cancellation-safe, target-exclusive, and recoverable.
- **Secrets & credentials:** Never send infrastructure credentials, SSH private keys, or unrestricted kubeconfigs to the browser. Kubernetes Secret values require explicit authorized, audited `secrets.reveal`. Encrypt secrets at rest and redact from logs/operation outputs; pass SSH installer secrets via `stdin`, never CLI args.
- **Trust & destructive safety:** Preserve SSH host-key pinning and TLS verification. Require explicit confirmation for destructive actions on both server and UI. Preserve ownership checks so integrations never adopt or destroy unrelated resources.
- **Server-side authorization:** Enforce RBAC and organization/project/namespace boundaries on the server across lists, details, linked resources, workflows, streams, and terminals. UI visibility alone is insufficient.
- **Kubernetes safety:** Preserve safe scheduling/PDB-aware drain semantics, etcd/control-plane sequencing, and reserved runtime guards (`kubernetes/reserved.py`).

---

## 5. Local Development & Verification Commands

Full setup instructions: [`README.md`](README.md) and [`documentation/local-testing.md`](documentation/local-testing.md).
Data services have **no shared default password** (`POSTGRES_PASSWORD` / `DATABASE_URL` must be configured privately). Isolated test stack helpers live in `scripts/` (`scripts/dev-env.sh`, `scripts/test-services.sh`, `scripts/checks.sh`).

**Backend (run from `backend/` with `.venv` active):**
```sh
pytest
ruff check app tests
ruff format --check app tests
mypy app
```
> **Warning:** Backend tests use real PostgreSQL and Redis and recreate/truncate tables in the test database. Verify the test URL (`backend/tests/conftest.py`) and only target a dedicated disposable test database.

**Frontend (run from `frontend/`):**
```sh
npm run typecheck
npm run lint
npm test
npm run build
```

---

## 6. Documentation Entry Points

- **Current state & next work:** [`documentation/STATUS.md`](documentation/STATUS.md) · [`documentation/phases-1-8-loose-ends.md`](documentation/phases-1-8-loose-ends.md)
- **Phase 3 (active):** [`documentation/phase-3-completion-plan.md`](documentation/phase-3-completion-plan.md) · [`documentation/phase-3-acceptance-checklist.md`](documentation/phase-3-acceptance-checklist.md)
- **Phase 2 (closed):** [`documentation/phase-2-closure.md`](documentation/phase-2-closure.md) · [`documentation/phase-2-completion-plan.md`](documentation/phase-2-completion-plan.md) · [`documentation/phase-2-acceptance-checklist.md`](documentation/phase-2-acceptance-checklist.md) · [`documentation/phase-2-automated-acceptance.md`](documentation/phase-2-automated-acceptance.md) · [`documentation/phase-2-workspaces.md`](documentation/phase-2-workspaces.md) · [`documentation/phase-2-mutations.md`](documentation/phase-2-mutations.md)
- **Phase closures & plans:** [`documentation/phase-1-closure.md`](documentation/phase-1-closure.md) · [`documentation/phase-8-remaining.md`](documentation/phase-8-remaining.md) · [`documentation/observability-recovery-plan.md`](documentation/observability-recovery-plan.md) · [`documentation/production-readiness-review.md`](documentation/production-readiness-review.md)
- **Architecture & operations:** [`documentation/architecture.md`](documentation/architecture.md) · [`documentation/api.md`](documentation/api.md) · [`documentation/configuration.md`](documentation/configuration.md) · [`documentation/enterprise-administration.md`](documentation/enterprise-administration.md) · [`documentation/cluster-integrations.md`](documentation/cluster-integrations.md) · [`documentation/fedora.md`](documentation/fedora.md) · [`documentation/local-testing.md`](documentation/local-testing.md) · [`automation/README.md`](automation/README.md)
- **Historical handoffs archive:** [`documentation/handoffs/2026-11-to-12.md`](documentation/handoffs/2026-11-to-12.md)
