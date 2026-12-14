# Kubernetes Platform

A platform for provisioning infrastructure and managing Kubernetes clusters. It aims to cover provisioning,
installation, cluster administration, workload management and monitoring from a single web interface.

**Status: the platform provisions machines, installs and operates Kubernetes clusters (HA included), and manages their workloads.**
* **Machines:** register existing Linux servers over SSH, find them with network discovery, or provision new
  ones: as Docker containers on this computer (Local provider) or as VMs on Proxmox VE (preview). The platform
  pins host keys and inspects OS, hardware and prerequisites, and can start, stop, reboot and destroy the machines
  it provisioned.
* **Cloud accounts (preview):** validate AWS, Azure and Google Cloud credentials and inventory their instances.
  All three can provision machines from explicit image and network settings; these machines can be used by kubeadm.
  The same connections can provision EKS, AKS and GKE clusters with provider-managed node pools.
* **Clusters:** a wizard installs Kubernetes with kubeadm (containerd, Calico or Flannel, worker pools with labels
  and taints) on registered machines and/or machines it provisions for the cluster. Highly available control planes
  can use kube-vip, an existing endpoint, or an AWS Network Load Balancer managed by the platform. The platform can
  also create, scale, upgrade and delete EKS, AKS and GKE clusters with managed node pools. kubeconfigs and provider credentials are stored encrypted.
* **Additional integrations (preview):** Kind/k3d Docker clusters, K3s/RKE2 native installers and lifecycle, vSphere template cloning, and creation-time storage. The wizard collects actual image, network, cloud machine type, labels, taints and disk settings.
* **Cluster lifecycle:** add nodes (registered or newly provisioned, workers or control planes) and remove them
  (drain, reset, leave etcd, optionally destroy the machine); delete clusters with or without their machines.
* **Node management:** cordon, uncordon, drain (PodDisruptionBudget-aware), labels, taints and kubelet/containerd
  logs from each node.
* **Visibility:** import existing clusters by kubeconfig and see live health, nodes, namespaces, pods, events,
  topology and CPU/memory utilization (metrics-server can be installed from the UI). Health is observed every minute.
* **Workloads:** browse and manage pods, deployments, ReplicaSets, StatefulSets, DaemonSets, Jobs, CronJobs,
  Services, Ingresses, NetworkPolicies, ConfigMaps and Secrets. Configure CPU or memory based Deployment autoscaling policies; scale, restart, roll back, trigger and suspend CronJobs, edit YAML with a
  server-side dry run and diff before applying, follow pod logs live and open an audited shell in a container.
  A shared guided form creates Pods, Deployments (with an optional Service) and standalone ReplicaSets with multiple
  containers, and edits existing ones without discarding fields it does not represent; advanced fields stay in YAML.
* **Networking and storage:** manage Services, Ingresses, Gateway API resources, NetworkPolicies, service discovery,
  volumes, claims, StorageClasses and CSI inventory. Run live DNS lookups inside a temporary cluster pod. Install,
  reconcile and safely remove the NFS CSI driver (preview), optionally configuring an existing NFS export and a
  default StorageClass. ResourceQuotas and LimitRanges have dedicated views and YAML management.
* **Enterprise administration (Phase 7 in progress):** OIDC login and server-side sessions, organization/project
  memberships, application permission enforcement and administration pages. New users require explicit access
  grants. Security posture reports and platform/Velero backup and restore are implemented. For the remaining hardening work see
  [enterprise administration](documentation/enterprise-administration.md).
* **Not implemented yet:** dedicated installers for CSI vendors other
  than NFS (their manifests can be applied through the YAML editor). "Preview" integrations follow documented APIs and
  are tested with simulators, but not yet verified against a live system. The UI and API say
  so explicitly rather than simulating them. See [documentation/architecture.md](documentation/architecture.md).

## Stack

| Layer | Technology |
|---|---|
| Frontend | Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS 4, shadcn/ui (Radix), TanStack Query, Lucide |
| Backend | Python 3.12+, FastAPI, Pydantic 2, SQLAlchemy 2, Alembic, PostgreSQL 17 |
| Orchestration | Celery 5 + Redis 7, Server-Sent Events for live updates |
| Security | Encrypted credentials with key rotation, audit trail, OIDC, database memberships and application RBAC (Phase 7 in progress) |

## Prerequisites

* Docker (for PostgreSQL and Redis)
* Python 3.12+
* Node.js 20.9+ (developed with Node 24)

## Running locally

Generate a unique PostgreSQL password locally (for example, `openssl rand -hex 24`)
and set `POSTGRES_PASSWORD` in your shell or an ignored root `.env` file before
starting Compose. Set `DATABASE_URL` in `backend/.env` to the matching
`postgresql+psycopg` connection URL. There is no shared database password or default
connection URL. Keep both files private; existing database volumes retain their
previous password until it is changed in PostgreSQL.

```bash
# 1. Data services (also creates the kplatform_test database)
docker compose -f infrastructure/deployment/docker-compose.yml up -d

# 2. Backend
cd backend
python -m venv .venv
.venv/Scripts/activate            # Windows (Git Bash: source .venv/Scripts/activate); Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
python -m app.cli generate-key    # paste the output into SECRET_ENCRYPTION_KEYS in .env
alembic upgrade head
uvicorn app.main:app --reload --port 8000

# 3. Orchestration worker (separate terminal, same venv)
celery -A app.orchestration.celery_app worker --loglevel=INFO --pool=threads --concurrency=4   # prefork is unavailable on Windows
# Scheduler (separate terminal): cluster health probe every 60s + recovery of orphaned operations every 30s
celery -A app.orchestration.celery_app beat --loglevel=INFO

# 4. Frontend (separate terminal)
cd frontend
npm install
npm run dev                       # http://localhost:3000
```

Open http://localhost:3000 and choose **Run platform self-check**. This sends a real operation through the API,
broker, worker, checkpointed steps and live log stream. `python -m app.cli check` verifies dependencies from
the command line.

### Creating a cluster

1. **Security → Credentials:** add the SSH private key (or password) for your servers.
2. **Infrastructure → Machines:** register each server. Requirements: Ubuntu 22.04/24.04, Debian 12/13 or
   RHEL/Rocky/AlmaLinux 8/9, or Fedora 43/44/45 (conventional Server/Workstation installations);
   2+ CPUs for control planes; 2 GB+ RAM; root or passwordless sudo; outbound access
   to pkgs.k8s.io, download.docker.com and registry.k8s.io.
3. **Kubernetes → Create cluster:** follow the wizard. The review step validates against the inventory and shows
   the exact plan. Installation then streams live and can be retried from the failed step.

No spare servers? Add a **Local (Docker)** connection under **Infrastructure → Providers**, then **Provision
machines**: the platform creates Linux machines as privileged containers on this computer (like Kind nodes) and
the cluster wizard installs Kubernetes on them. The settings container nodes need (swap, conntrack, DNS) are applied
automatically, and the Kubernetes API is reached through a port published on 127.0.0.1. This needs the Docker
daemon the workers can reach (Docker Desktop on Windows/macOS) and about 2 GB of free memory per node.

To run the whole backend in containers instead, run
`docker compose -f infrastructure/deployment/docker-compose.yml --profile app up -d --build`. This needs
`backend/.env` with the encryption key.

## Quality checks

For the isolated Docker test stack, local Keycloak, and the configured Python/Node tools,
see [Local testing environment](documentation/local-testing.md). On this checkout,
`source scripts/dev-env.sh` activates the tools and `bash scripts/checks.sh` runs the checks.

```bash
# Backend (needs the compose services running)
cd backend
pytest                 # engine, recovery, API, security, migrations, machines, cluster lifecycle, kubernetes, workloads
ruff check app tests && ruff format --check app tests
mypy app

# Frontend
cd frontend
npm run typecheck      # next typegen + tsc
npm run lint
npm test               # vitest
npm run build
```

## Documentation

* [Phases 1–8 loose ends](documentation/phases-1-8-loose-ends.md): remaining functionality and validation, in the phase-by-phase table.
* [Phase 1 completion plan](documentation/phase-1-completion-plan.md): All ten steps complete; [acceptance checklist and evidence](documentation/phase-1-acceptance-checklist.md). [Phase 1 closure and usage](documentation/phase-1-closure.md) records supported scope and limits.
* [Phase 2 completion plan](documentation/phase-2-completion-plan.md): 14 steps for workload consistency, guided forms, a generic resource explorer and acceptance/live validation. Steps 1–8 established the [acceptance contract](documentation/phase-2-acceptance-checklist.md), [consistent workspaces](documentation/phase-2-workspaces.md), [reviewed mutations](documentation/phase-2-mutations.md) shared Pod/Deployment/ReplicaSet/StatefulSet/DaemonSet/Job/CronJob forms, the Service form, ConfigMap/Secret forms, the generic explorer backend (Step 9) and the API explorer UI with schema-driven editing (Step 10), consistent workload actions, logs, events and pod terminals (Step 11), and [automated acceptance](documentation/phase-2-automated-acceptance.md) mapping every criterion to named tests (Step 12), and the isolated live workload validation (Step 13); 55 of 56 criteria verified, Step 14 unstarted.
* [Automated Phase 1 acceptance](documentation/phase-1-automated-acceptance.md): requirement-to-test mapping, isolated API regression command and maintained fixture UI runner; live qualification remains separate.
* [Phase 1 live validation](documentation/phase-1-live-validation.md): verified certificate/token imports, three-role Fedora UI/API reads, isolated forwarding failure/recovery and cleanup; final closure is recorded separately from production readiness.
* [Dashboard and utilization](documentation/dashboard-utilization.md): registered SSH liveness, workload coverage, activity/operations, measured CPU/memory versus requests/capacity, and selected-cluster filesystem measurements with explicit freshness and source limits.
* [Resource-search backend](documentation/resource-search.md): authorized metadata search with selected/broader scope, bounded remote reads and explicit partial coverage. [Global search](documentation/global-search.md) now adds grouped results, explicit scope and pinned navigation.
* [Registering and reconnecting clusters](documentation/cluster-registration.md): supported kubeconfigs, import, credential replacement, connection troubleshooting and safe unregister.
* [Cluster health and freshness](documentation/cluster-health.md): current/stale/unknown/unavailable observations, live versus stored data, partial coverage, isolation and validation evidence.
* [Cluster inventory and navigation](documentation/cluster-inventory.md): node/namespace/Pod count scopes, incomplete inventories, refresh, deep links, filters and context changes.
* [Production readiness review](documentation/production-readiness-review.md): December 7 assessment, current dependency findings, release gates and a prioritized qualification plan. The current lab is not approved for general production or an HA claim.
* [Architecture](documentation/architecture.md): module boundaries, orchestration engine, security model, structure decisions
* [Configuration](documentation/configuration.md): every environment variable, key rotation
* [API](documentation/api.md): endpoints and conventions (OpenAPI at `/api/v1/docs`)
* [Backup and restore](documentation/backup-restore.md) covers platform archives, key recovery, and cluster recovery.
* [Scheduled monitoring backups](documentation/observability-schedules.md) covers recurring approval, pause/resume, source guards, backup age and failure notifications.
* [Command Center total outage drill](documentation/command-center-total-outage.md) records real token expiry, pod deadlines and automatic cleanup after loss of all local management roles.
* [Interactive Command Center](documentation/interactive-command-center.md): admin-confirmed disposable kubectl/Helm sessions, short-lived tokens and cleanup.
* [Command Center connection recovery](documentation/command-center-connection-recovery.md): administrator-reviewed same-cluster API address changes while owned session cleanup is pending.
* [Command Center](documentation/command-center.md): reviewed Kubernetes/Helm summaries, selected changes and the remaining staged plan.
* [Custom workflows](documentation/custom-workflows.md): reusable reviewed Kubernetes actions with typed run inputs, reviewed conditional branches, durable decisions, timezone-aware recurring schedules, reviewed Deployment image updates/rollout undo, CronJob-based Job execution and tracked runs.
* [CRD migrations and conversion](documentation/crd-operations.md): native/manual storage migration and Service-backed conversion reviews.
* [Custom resources](documentation/custom-resources.md): CRD discovery, schema guidance, reviewed instance CRUD and guarded definition lifecycle.
* [GitOps applications](documentation/gitops.md): reviewed/manual or opt-in automatic plain/Helm/Kustomize reconciliation, guarded pruning, encrypted repository authentication, signed push webhooks and scoped Argo CD/Flux controls.
* [Helm management](documentation/helm.md): repositories, charts, encrypted reviews and release install/upgrade/rollback/uninstall.
* [Cluster integrations](documentation/cluster-integrations.md): local/native distributions, managed lifecycle, vSphere, VM inputs and creation-time storage
* [Fedora hosts](documentation/fedora.md): Fedora 43–45, per-distribution containerd repositories, DNF5, swap/SELinux behavior and validation

## Roadmap

| Phase | Scope |
|---|---|
| 0 | Foundation ✅ |
| 3 | SSH machines, inspection, network discovery, local Docker provider, Proxmox VE (preview), cloud foundations (preview) ✅ |
| 4 | kubeadm installation engine, cluster create/delete, provisioning during install, kube-vip HA, node add/remove, node management, post-install smoke test ✅ |
| 1 | Complete within [documented scope](documentation/phase-1-closure.md): dashboard, certificate/token import/reconnect, health/nodes/namespaces/pods/events/detail, utilization and bounded global resource search; all ten closure steps verified. Production/HA qualification remains separate. |
| 2 | Workload views/actions, YAML dry-run/apply, logs/events/terminal and shared Pod/Deployment/ReplicaSet/StatefulSet/DaemonSet/Job/CronJob, Service, ConfigMap and Secret forms implemented. The generic API explorer (backend and UI with schema-driven forms) is also implemented. Under the [14-step completion plan](documentation/phase-2-completion-plan.md), Steps 1–13 are complete (acceptance, workspace consistency, guarded mutations, shared container forms, StatefulSet/DaemonSet forms, Job/CronJob forms, Service form, ConfigMap/Secret forms, explorer backend, explorer UI, actions/logs/events/terminals, automated acceptance and isolated live validation; StatefulSet persistence was verified on a disposable hostPath PersistentVolume, not CSI); Step 14 (closure) is unstarted. |
| 5 | kubeadm upgrades, cloud VM provisioning, autoscaling policies, AWS load balancers, managed EKS/AKS/GKE create/delete/scale/upgrade; overdue Kind/k3d, K3s/RKE2 and vSphere paths implemented as preview; creation wizard VM, CNI and storage wiring |
| 6 | Networking and storage ✅: resource management, live DNS diagnostics, PV/PVC, StorageClasses, CSI inventory and NFS CSI install/reconcile/remove (preview); ResourceQuotas and LimitRanges |
| 7 | In progress: OIDC/session authentication, organization/project memberships, administration UI and application RBAC foundations implemented; Kubernetes security views, reporting, platform recovery and Velero integration implemented. Deployment hardening and provider validation remain |
| 8 | In progress. Monitoring/logging, approval-controlled stateless pod replacement and Deployment restart remediation and Helm management implemented. Helm includes public/private HTTPS repositories, OCI registries, encrypted repository authentication, chart/version browsing, values reviews and release install/upgrade/rollback/uninstall. GitOps supports HTTPS/SSH repositories with encrypted authentication and pinned SSH host keys, reviewed manual sync, opt-in automatic reconciliation, guarded pruning and drift checks, offline Helm/Kustomize rendering, signed push webhooks and reviewed controls for existing scoped Argo CD/Flux resources. Installed CRD discovery, schema guidance and reviewed custom-resource CRUD are implemented. Platform-installed definitions support reviewed installation, guarded updates and empty-only removal. Reviewed custom workflows with typed parameter inputs, durable conditional branches and approved daily/weekly schedules and Deployment image updates/rollout undo with readiness verification and reviewed CronJob-based Job execution, CRD storage migration, conversion configuration/probing and generated conversion services with explicit reversible scalar mappings and reviewed TLS lifecycle are implemented. A focused Command Center summary runner is implemented; selected reviewed command mutations are implemented; interactive administrator and namespace-scoped read-only operator sessions, opt-in public HTTPS repository access and encrypted terminal-output recordings are implemented; write-capable scoped profiles, broader command/workflow actions and additional integrations remain. Reviewed email/HTTPS alert notifications and bounded encrypted off-host observability recovery are implemented; local delivery and destructive source-loss data recovery passed; the corrected Grafana test profile passed the full recovery-engine RTO in 3m05s. Reviewed product overrides, capacity checks and diagnostics are now implemented; a fresh browser/API/worker drill passed both the 24-hour RPO (14m18s backup age) and 30-minute RTO (~2m35s). Administrator-approved daily/weekday backup schedules, guarded recurring execution, pause/reapproval, backup-age visibility and failure/staleness notifications are implemented; original Fedora live validation passed and its schedule is paused. [Notifications](documentation/external-notifications.md) · [Recovery](documentation/observability-recovery.md) · [Monitoring setup](documentation/monitoring.md) · [Logging setup](documentation/logging.md) · [Helm setup](documentation/helm.md) · [GitOps setup](documentation/gitops.md) |

The [Phase 8 remaining-work plan](documentation/phase-8-remaining.md) records every
discussed extension, implementation boundaries and acceptance criteria. Continue
one feature at a time; interactive scoped access, repository access and transcripts now have implementations. See the remaining-work plan for their validation status and the next extensions.

Scheduled towards the end of Phase 8:

- External alert notifications: configure destinations such as email or webhooks,
  delivery credentials, retry/deduplication, and an end-to-end delivery test.
- Observability host-loss recovery: back up Prometheus, Loki, Grafana and Alloy
  data/configuration, restore onto replacement storage or a replacement host, and
  run a recovery drill that verifies retained metrics, logs and dashboards.

Command Center breakdown (staged implementation):

1. Implemented focused command runner: selected-cluster `kubectl get` summaries and Helm
   release inventory/history, explicit command review and confirmation, operator
   permissions checked again by the worker, bounded execution/output, encrypted
   results, audit history and operation cancellation. No shell execution. Local
   live checks passed; the user also confirmed live Helm history retrieval.
2. Implemented reviewed mutations: Deployment/StatefulSet scaling, Deployment restart
   and explicit-revision Helm rollback. Kubernetes server dry runs, Helm simulation,
   identity/content guards and typed target confirmation precede changes. See the
   Command Center guide for simulation, concurrency and recovery limits.
3. Implemented initial interactive sessions: platform-admin-confirmed disposable
   pods, pod-bound short-lived tokens, streamed terminal input/output, bounded
   leases, disconnect/cancellation cleanup and lifecycle audit. Namespace-scoped
   read-only operator access, opt-in approved public HTTPS/OCI destinations and
   opt-in encrypted output recording extend this stage. See the interactive guide
   for privilege, egress, recording and cleanup limits.

Interactive runtime distribution now uses a published multi-architecture GHCR
image verified by direct pulls on both Fedora nodes. Five live management/connection
outage and cleanup-recovery scenarios passed. See [distribution and recovery](documentation/command-center-recovery.md).

Track implementation and validation in [Command Center](documentation/command-center.md).
