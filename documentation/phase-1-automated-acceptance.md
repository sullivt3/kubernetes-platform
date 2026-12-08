# Phase 1 automated acceptance coverage

Step 8 consolidates reproducible tests for the implemented Phase 1 contract.
It complements the subsequently completed Step 9 live qualification and
[Step 10 closure review](phase-1-closure.md). Existing tests from Steps 1–7 are retained; the table below identifies
where each acceptance group is exercised instead of duplicating every test.

| Criteria | Automated evidence | Boundary established |
|---|---|---|
| 01a–01d dashboard | `test_dashboard_utilization.py`, `test_cluster_health_freshness.py`; `dashboard-presentation.test.ts`, `health-status.test.ts`; `check-phase1-ui.py` | Independent source coverage, failed/stale observations, unavailable values, current workload coverage, role-visible UI and pinned targets. Earlier Step 5 browser checks establish full dashboard-section behavior. |
| 02a–02c registration | `test_cluster_registration.py`, `test_kubernetes.py`; `import-input.test.ts` | Input/context/auth/size validation, safe diagnostics, credential replacement, shared-credential unregister and active-operation/session guards. |
| 03a–03d connectivity | `test_kubernetes.py` verified TLS server/client cases; `test_cluster_registration.py`, `test_identity.py` | Certificate/token handling, endpoint/TLS overrides, refusal, unreachable API, replacement and credential/scope isolation. |
| 04a–04d health | `test_cluster_health_freshness.py`, `test_kubernetes.py`; `health-status.test.ts` | Controlled stale-clock boundaries, last-known failures/recovery, optional-source refusal, lifecycle/credential concurrency and independent probe completion. |
| 05a–05c nodes, 06a–06c namespaces, 07a–07c Pods | `test_inventory_consistency.py`, `test_resource_search.py`, `test_workloads.py`; `inventory-state.test.ts`, `resource-search.test.ts` | Pagination/caps and count scopes, missing metrics/events, identity/UID/event selectors, reserved resources, filters, namespace distinctions, partial data and safe missing targets. |
| 08a–08d utilization | `test_dashboard_utilization.py`, `test_monitoring.py`, `test_machine_health.py`; `dashboard-presentation.test.ts` | Real zero versus unknown, malformed/stale/window/duplicate metrics, independent CPU/memory coverage, request completeness, measured filesystem source selection/age and SSH TTL. |
| 09a–09c detail/context | `test_phase1_acceptance.py`, `test_identity.py`, `test_inventory_consistency.py`; `inventory-state.test.ts`, `resource-search.test.ts`, `check-phase1-ui.py` | Real authorization across organizations/projects, explicit direct-ID denial before transport, URL/filter identity, source context changes and safe target failures. Earlier Step 4/7 browser evidence covers history/mobile and cluster switching. |
| 10a–10h resource search | `test_resource_search.py`, `test_phase1_acceptance.py`; `resource-search.test.ts`, `check-phase1-ui.py` | All kinds, query/scope/role limits, partial coverage, enumeration/byte/deadline/admission bounds, namespace matching, ranking, debounce/cancel/retry, display caps and keyboard destination identity. |

Test names refer to `backend/tests/` and `frontend/tests/`; the maintained browser
runner lives in `scripts/`. Acceptance IDs and exact supported scope remain in the
[acceptance checklist](phase-1-acceptance-checklist.md). This mapping combines
fresh Step 8 runs with explicitly identified earlier browser evidence. It does
not assert every individual UI interaction is covered by a unit test.

## Added boundary coverage

`test_phase1_acceptance.py` creates test-only organizations, projects, registrations
and machines in the isolated PostgreSQL test database. Actual OIDC/JWT/API/session
scope enforcement runs normally; only identity-provider HTTP and Kubernetes
transport are fixtures. It verifies positive results and withheld direct IDs across
two organizations and two projects, viewer/operator read/write boundaries, same-name
namespaced search, source refusal/redaction, recovery and complete empty results.
With multiple memberships the test explicitly selects the organization; an implicit
alphabetical default is not an authorization contract.

The new cross-group display test exposed a gap: the UI enforced ten per kind but
relied on the requested backend limit to keep the overall total at 50. The grouping
helper now enforces both limits and retains a limited-results warning if either
omits a hit. Normal backend responses already honored the requested 50-hit cap.

## Running the checks

Source `scripts/dev-env.sh` to select repository-local tools and ignored test
service credentials. Use the existing isolated PostgreSQL/Redis test services.
Run pytest processes **sequentially**: the test fixture rebuilds/truncates the
shared test schema. Do not point pytest at the development database.

From `backend/`, the focused Phase 1 regression command is:

```bash
pytest tests/test_phase1_acceptance.py tests/test_cluster_registration.py \
  tests/test_cluster_health_freshness.py tests/test_inventory_consistency.py \
  tests/test_dashboard_utilization.py tests/test_resource_search.py \
  tests/test_kubernetes.py tests/test_machine_health.py tests/test_monitoring.py \
  tests/test_identity.py tests/test_api.py tests/test_workloads.py -q
ruff check app tests
ruff format --check app tests
mypy app
```

Frontend checks remain `npm run typecheck`, `npm run lint`, `npm test` and
`npm run build`, or the reproducible Linux image:

```bash
docker build -f infrastructure/containers/frontend-checks.Dockerfile \
  -t kplatform-frontend-checks frontend
```

With the local UI/API/Keycloak and existing test accounts running:

```bash
python scripts/check-phase1-ui.py
```

The UI runner reads the password from the ignored environment; no password is
embedded in source. It uses actual local administrator/operator/viewer logins,
then synthetic cluster/resource browser responses. It blocks browser mutations,
never forwards fixture cluster paths to real Kubernetes APIs, creates no cluster
registrations or namespaces, and logs out in `finally`. It checks scope defaults,
controlled-clock debounce, obsolete-row hiding, abort on input/scope/close, fresh reopen,
partial/error/retry/empty states, group caps, metadata-only matches, keyboard
navigation to another pinned cluster, UID replacement/deletion and role controls. A synthetic account-context refresh
also verifies clearing selected-cluster storage and reloading at root. That browser
fixture does not change actual server membership or project context.
It writes allowlisted results under ignored `.tools/phase1-step8-validation/`.
These fixtures establish UI behavior, not backend authorization or Fedora health;
the API tests and Step 9 live campaign establish those separate boundaries.

## Remaining qualification

Step 9 subsequently completed the [bounded live qualification](phase-1-live-validation.md).
Its supported scope covers the full real import/connect/worker/browser journey for supported
certificate and token access using disposable registrations and approved forwarding
fault isolation, with cleanup and original Fedora health confirmed. The [Step 10 review](phase-1-closure.md)
reconciles that evidence and closes functional Phase 1 within its supported scope.
Production dependency findings, provider/HA qualification and deferred independent
backup replication are unchanged. Backup schedules remain paused.
