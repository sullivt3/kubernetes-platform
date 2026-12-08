# Phase 2 core resource workspaces

Step 2 implements acceptance criteria **P2-01a–01d** for the ten core workload
kinds. Source baseline: `53cb885`; published in `3971ea6`. **Step 2 is complete.**
Step 3 subsequently added the [mutation contract](phase-2-mutations.md); the
[current plan](phase-2-completion-plan.md) owns current authorization/status. Step 3 mutation
safeguards, additional forms and generic discovery remain separate work.

## Using the workspace

Choose a connected cluster, then open a workload, Service, ConfigMap or Secret
list. Namespace and case-insensitive name filters are retained in the URL. The name filter updates optimistically while
its URL navigation is pending, so rapid typing does not lose characters. Opening
an object adds its namespace, name and UID; switching detail tabs also updates the
URL. Reload and browser history restore that selection. Closing the dialog clears
only the target, retaining list filters. Cluster changes clear incompatible filters
and targets; organization/project changes retain the existing full cache/session
reset behavior. A cluster URL is validated against the authorized connected list;
a URL parameter never grants access.

Owner references appear in lists and details. Supported core owners link to their
UID-pinned workspace; unknown owner kinds remain readable references. Related Pods
and CronJob Jobs also link to pinned details. Cluster/Node inventory Pod links use
the same workspace. Existing Phase 1 search links continue through their existing
route and use the shared guarded detail dialog.

Details verify a fresh read before showing controls, even if a cached response
exists. An explicit UID must match; older links without one pin the first verified
UID for that dialog's lifetime. Missing/replaced targets hide tabs, editors,
confirmation dialogs, reveal state and actions. Closing or changing identity
remounts the dialog state. This guards the browser's displayed target; server-side
mutation preconditions/review binding remain Step 3, not a guarantee supplied by
this UI check. A new UID-less URL after a full reload identifies the current name,
not an earlier object incarnation.

## Read status and coverage

Resource lists return additive `coverage` metadata with observation time and an
`objects` source; existing `items` and `truncated` fields remain compatible.
Summaries include UID, resource version and owner references. All shared Pod
inventory views now include UID. Secret value masking is unchanged.

Lists show refresh, returned counts and truncation; a failed refresh retains prior
rows explicitly as last-known data. No matches, empty inventory, initial loading,
failed/unreachable and denied reads remain distinct. Namespace-option failure or
partial coverage does not hide independently readable objects. A selected namespace
missing from the returned choices is retained and labelled.

Details independently report coverage for events and, where applicable, scaling
policies, history, owned Pods and CronJob Jobs. A failed auxiliary read leaves the
main object readable; unavailable lists are not called empty. Incomplete source
counts are lower bounds. Scaling-policy controls are withheld when policy coverage
is unavailable/incomplete. Existing confirmed actions retain their backend policy.

Owned Pods use UID owner references; Deployment ownership follows its ReplicaSets
rather than treating any label match as ownership. Discovery limits in these
existing bounded list helpers remain unchanged. Missing sources and truncated
ReplicaSet/Pod inventories propagate to coverage. Successful reads are periodic
snapshots, not an exhaustive or transactional real-time view of a cluster.

## Verification

Backend tests use the isolated PostgreSQL/Redis test services and a fake Kubernetes
transport. Run pytest processes sequentially; their fixture rebuilds the test schema.
After sourcing `scripts/dev-env.sh`, run from `backend/`:

```bash
pytest tests/test_workloads.py tests/test_inventory_consistency.py tests/test_identity.py -q
pytest tests/test_inventory_consistency.py tests/test_kubernetes.py -q
ruff check app/modules/workloads app/modules/kubernetes/views.py tests/test_workloads.py
ruff format --check app/modules/workloads app/modules/kubernetes/views.py tests/test_workloads.py
mypy app
```

Recorded results: **90 tests passed** in the first combined run; **35 workload
tests passed** after the helper typing refinement; **53 inventory/Kubernetes tests
passed** after adding shared Pod UIDs. These runs overlap and must not be summed as
unique tests. Backend type checking passed for **220 source files**. One existing
TestClient/httpx deprecation warning remains.

Frontend type checking, lint and all **77 unit tests across 14 files** passed.
New workspace-state tests exercise URI round trips, independent list/detail
namespaces, cluster reset, unsupported tabs, cluster scope and owner destinations.
Backend additions cover same-name objects across namespaces for all ten kinds,
UID/version/owner consistency, deletion/recreation, partial/failing independent
sources and exclusion of Pods with matching labels but unrelated owners.

The maintained [browser runner](../scripts/check-phase2-workspaces.py) intercepts
**every** API request with synthetic reads and rejects attempted mutations. It
needs only a current local frontend and installed Playwright Chromium:

```bash
source scripts/dev-env.sh
PHASE2_UI_BASE=http://127.0.0.1:3000 python scripts/check-phase2-workspaces.py
```

It checks all ten kinds with administrator/operator/viewer sessions, keyboard
opening, pinned owner destinations, role controls, and event tabs. Shared behavior
is additionally checked through Deployment tab/history/reload, missing/replaced
and legacy unpinned targets, cancelled obsolete detail reads, failed-refresh
last-known rows, empty/denied/loading states, namespace-source failure, rapid
filter typing, cluster reset and mobile access. This tests UI behavior with
fixtures; real server-side role/tenant authority is covered by the backend identity
regressions. It is not a live Fedora workload drill or production qualification.

Final production-build/browser/runtime results are recorded in the Step 2 evidence
entry in the [acceptance checklist](phase-2-acceptance-checklist.md).

Final verification passed on the Linux production image
`kplatform-test-ui:phase2-step2`: type checking, lint, 77 unit tests and production
build; all three browser roles passed on `localhost:3000`. UI/API readiness and one
process per role were verified after the idle API reload; worker/beat and existing
configuration were preserved. Backups remain paused. Earlier development-page
timeouts and a polling/click race were runner timing issues; a real rapid-typing
defect was fixed with optimistic filter state before the final clean release run.
Temporary dev servers/candidate containers are stopped. Step 2 was subsequently committed/pushed in `3971ea6`; Step 3 was authorized
separately. This historical validation record does not authorize additional steps.
