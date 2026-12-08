# Phase 1 acceptance checklist

**Established:** December 7, 2026, against source baseline `a9605f1`.
**Step 1 status: complete — requirements, source/test mapping and acceptance contract documented.**
**Step 2 status: complete — registration/connection implementation and bounded validation recorded below.**
**Step 3 status: complete — health freshness, concurrency, isolation and bounded validation recorded below.**
**Step 4 status: complete — inventory coverage, navigation and context consistency recorded below.**
**Step 5 status: complete — dashboard source scope and utilization freshness/coverage recorded below.**
**Step 6 status: complete — bounded metadata-search backend and scope/coverage validation recorded below.**
**Step 7 status: complete — global resource search and pinned navigation recorded below.**
**Step 8 status: complete — targeted automated acceptance and reproducible UI runner recorded below.**
**Step 9 status: complete — bounded live Fedora import/read/failure/recovery evidence recorded below.**
**Step 10 status: complete — final requirement/evidence and supported-scope review recorded below.**
**Phase 1 completion: established December 8, 2026, within the [closure contract](phase-1-closure.md).**

Step 1 was inspection/documentation only, with no application changes or tests.
Thomas subsequently authorized Steps 2–10. Their checks and implementation are recorded
below; older test anchors remain identified separately. All criteria now have
recorded evidence under the closure contract; no required item remains unchecked.

The original Phase 1 contains nine requirements: dashboard, cluster registration,
existing-cluster connectivity, health, nodes, namespaces, pods, utilization and
cluster detail pages. Global resource search is an explicit carryover from the
original UI requirements, included by the [ten-step completion plan](phase-1-completion-plan.md).

## Requirement-to-implementation matrix

The ten requirement groups below cover all 39 checked criteria. “Complete” means
functional completion under the [supported scope and limits](phase-1-closure.md),
not production/HA approval. The [automated map](phase-1-automated-acceptance.md)
identifies individual suites; [live validation](phase-1-live-validation.md) separates
real Fedora results from controlled fixtures. Dated step records below preserve
historical snapshots; the closure decision supersedes their old pending-work notes.

| Requirement / criteria | Final delivery | Evidence / qualification boundary | Status |
|---|---|---|---|
| P1-01 Dashboard / 01a–01d | Platform/cluster/SSH health, workload coverage, alerts, activity/operations and measured storage, with scope/age/partial states. | Steps 5/8 presentation and source tests/browser checks; Step 9 real storage and dashboard usability during isolated failure. Catalog counts remain catalog counts. | Complete |
| P1-02 Registration / 02a–02c | Paste/file import, context selection, actionable validation, independent encrypted credentials and tracked operations. | Parser/registration/identity tests; Steps 2/9 certificate/token browser imports and actual workers; viewer denied. | Complete |
| P1-03 Connectivity / 03a–03d | Verified supported kubeconfigs, TLS/address overrides, credential replacement/reconnect and guarded unregister. | TLS client/server and concurrency guards; Step 2 replacement/recovery; Step 9 endpoint fault and four worker import/reconnect operations with cleanup. Generic auth plugins excluded. | Complete |
| P1-04 Health / 04a–04d | Current/stale/unknown/unavailable observations, retained data and independent optional sources. | Freshness/budget/concurrency tests; Steps 3/9 failure/recovery and original/platform independence. Access-path failure, not a physical control-plane outage. | Complete |
| P1-05 Nodes / 05a–05c | Readiness/conditions, inventory/Pods/events, resources, details and coverage. | Inventory/Kubernetes/quantity/UID tests; Steps 4/9 live Node/detail/search/reload and roles. | Complete |
| P1-06 Namespaces / 06a–06c | Namespace inventory/status/rollups and namespace-scoped navigation with explicit coverage. | Inventory/filter/count/tenant tests; Steps 4/9 namespace→Pods, empty state, refresh and scoped reads. | Complete |
| P1-07 Pods / 07a–07c | Pod identity/state/restarts/readiness, node/namespace/problem filtering and consistent detail/search navigation. | Inventory/workload/search/UID/reserved-boundary tests; Steps 4/7/9 live and controlled target/navigation checks. | Complete |
| P1-08 Utilization / 08a–08d | Valid measured CPU/memory distinguished from requests/capacity; identified optional measured filesystem source. | Quantity/sample/coverage/storage tests; live filesystem data and unavailable CPU/memory fallback. Accurate measured CPU/memory is fixture verified while metrics-server is unavailable in Fedora. | Complete |
| P1-09 Detail/context / 09a–09c | Pinned identity/filter/history/reload, context reset, missing/replaced errors and role/keyboard/mobile behavior. | Actual OIDC/API scope tests across two organizations/projects; URL/UID tests and maintained fixture UI runner; Steps 4/7/9 browser qualification. | Complete |
| P1-10 Search / 10a–10h | Pages/operations plus seven resource types; explicit scope/type, grouping, debounce/cancel, partial limits and pinned destinations. | Search pagination/size/deadline/admission/ranking/role tests and UI cap; Steps 7–9 fixture/live navigation and partial search during relay outage. Bounded metadata enumeration, not an exhaustive index. | Complete |

Relevant existing tests are [Kubernetes tests](../backend/tests/test_kubernetes.py),
[identity tests](../backend/tests/test_identity.py), [workload tests](../backend/tests/test_workloads.py),
[connection recovery tests](../backend/tests/test_command_connection_recovery.py),
[machine health tests](../backend/tests/test_machine_health.py), and
[frontend navigation tests](../frontend/tests/navigation.test.ts).
The [OIDC browser harness](../scripts/check-oidc.py) contains additional role/UI checks.
Do not run its broader fixture-mutating checks merely to inspect the checklist.

Existing test anchors for later reuse (inspected, not executed in Step 1):

| Coverage | Existing test names |
|---|---|
| Parsing/selection | `TestKubeconfig.test_contexts_and_auth_types`, `test_unsupported_contexts_explain_why`, `test_minify_keeps_only_selected_context`, `test_invalid_documents` |
| TLS/transport | `TestHttpsClient.test_hostname_mismatch_is_rejected`, `test_untrusted_ca_is_rejected`, `test_client_certificate_from_memory`, `test_rejected_credentials`, `test_unreachable` |
| Import/read/recovery | `TestImportAndLiveData.test_inspect_lists_contexts_without_storing`, `test_import_connects_and_records_health`, `test_live_reads`, `test_unreachable_cluster_returns_503_and_is_marked`, `test_import_while_unreachable_fails_cleanly`, `test_probe_updates_health`, `test_connection_settings_update_and_validation`, `test_import_validation`, `test_unregister` |
| Utilization/completeness | `test_quantities`, `TestViews.test_pod_requests_use_max_of_init_and_sum`, `TestViews.test_summary_alerts_and_state`, `test_list_items_paginates_and_truncates`, `TestImportAndLiveData.test_metrics_server_addon` |
| Tenant/role/context | `test_viewer_cannot_write_administer_or_reveal`, `test_project_grants_and_context_headers_are_selectors_not_authority`, `test_context_switch_validates_membership_and_csrf`, `test_project_lists_details_and_counts_are_isolated`, `test_organization_isolation_and_project_credential_links`, `test_worker_session_inherits_operation_project` in `test_identity.py` |

## Supported connection and authentication contract

This contract concerns the platform's connection to Kubernetes, separately from
OIDC browser sign-in. Reuse the existing parser/client and permission model.

| Method / behavior | Phase 1 contract | Acceptance verification |
|---|---|---|
| Embedded client certificate/key and embedded CA | Supported self-contained kubeconfig over verified HTTPS | Valid certificate connects; missing/malformed key/CA and rejected/expired credentials fail clearly without echoing secret material. |
| Embedded bearer token and embedded CA | Supported self-contained kubeconfig over verified HTTPS | Valid token connects; rejected/expired token is reported as an authentication problem. No automatic token renewal is implied. |
| Multiple kubeconfig contexts | Supported inspection and explicit selection | Only the chosen context/cluster/user is persisted, encrypted; unsupported contexts explain why and cannot be submitted as supported. |
| Pasted YAML or uploaded file | Supported import inputs | Both paths produce the same inspection/validation behavior; parser limit is 512 KiB; oversized/malformed input is rejected server-side and surfaced clearly. |
| API address override and TLS server name | Supported HTTPS address adjustment | Correct signed identity succeeds through another address; hostname/CA mismatch fails. TLS verification cannot be disabled. |
| Stored credential replacement/reconnect | Reuse credential update API and existing connection testing | Updated credentials invalidate cached access; the old credential is no longer used. Invalid replacement has an actionable error and cannot leave an apparently current healthy observation. Document the supported UI path before adding any new wizard. |
| Duplicate registration | Names are unique within an organization; same underlying cluster under different names is not automatically deduplicated today | Duplicate name returns conflict; document multiple-registration behavior. Any accepted registration owns its own stored import credential; unregistering it leaves the cluster and other registrations working. Do not silently adopt/delete another registration's credential. |
| `exec` / `auth-provider` plugins, including kubeconfig cloud/OIDC helpers | Unsupported generic import; do not execute them | Actionable refusal. Existing provider-managed token refresh is a separate integration, not generic plugin support or a requirement to live-test every cloud. |
| External credential/CA file references, basic/anonymous auth, `proxy-url`, HTTP APIs, `insecure-skip-tls-verify` | Unsupported by the existing generic import contract | Explicit refusal; no remote files loaded, helper programs executed or insecure fallback attempted. |

Source: [kubeconfig validation](../backend/app/modules/kubernetes/kubeconfig.py),
[verified transport](../backend/app/modules/kubernetes/client.py),
[connection service](../backend/app/modules/kubernetes/service.py),
[credential routes](../backend/app/api/routes/credentials.py).
Cloud/provider/distribution promotion, new authentication plugins and automatic
credential issuance/rotation are outside this Phase 1 closure.

## Measurable acceptance checklist

These are completion criteria, not claims of fresh test success. Tests may cover
multiple criteria, but evidence must identify which ones they verify.

### P1-01 Dashboard

- [x] **01a:** Dashboard shows platform component health, authorized cluster health,
  running/problem workload summaries, alerts, recent activity and active operations;
  each section's scope and observation time are clear.
- [x] **01b:** Infrastructure health uses registered-machine health observations.
  Provider/distribution catalog counts remain labelled as catalog counts and are
  not presented as actual infrastructure health.
- [x] **01c:** Healthy, empty, loading, denied, stale and failed/partial data states
  have distinct presentations; unavailable values are not fabricated as zero.
- [x] **01d:** Cards/alerts/operations navigate to the correct authorized target.
  A failed managed cluster does not prevent use of the platform/dashboard.

### P1-02 Registration

- [x] **02a:** Paste/file import, context selection, name validation, descriptions,
  supported/unsupported auth explanations and size limits satisfy the contract above.
- [x] **02b:** Successful import creates a tracked connection operation and scoped,
  encrypted registration; ordinary responses/errors/logs do not echo credentials.
- [x] **02c:** Failed import remains understandable and recoverable, with a truthful
  operation/connection state. Duplicate-name and multiple-registration behavior is tested.

### P1-03 Connectivity

- [x] **03a:** Both supported credential types, verified TLS and override/server-name
  behavior are covered. Distinguish unreachable endpoint, rejected authentication,
  insufficient Kubernetes permission and malformed configuration where observable.
- [x] **03b:** Reconnect and stored credential update use current credentials/settings,
  preserve registration identity and invalidate stale client access.
- [x] **03c:** Ordinary connection edits/unregister retain active-operation/session
  guards. Existing administrator-reviewed endpoint recovery remains separate.
- [x] **03d:** Typed unregister removes only that imported registration and its owned
  stored credential; underlying resources and independent registrations are unchanged.

### P1-04 Health and freshness

- [x] **04a:** Initial observation, healthy, degraded, unreachable, authentication/
  permission failure and successful recovery are tested without overwriting
  lifecycle states owned by provisioning/upgrade/delete operations.
- [x] **04b:** Adopt a shared freshness policy: with the existing 60-second probe
  interval, observations older than 180 seconds are visibly stale. Never-observed
  data is unknown; failures retain prior data only as explicitly last-known data.
  Test boundaries with a controlled clock rather than waiting three minutes.
- [x] **04c:** Paused/failed probing cannot leave an apparently current green health
  display indefinitely. Live requests and stored observations are labelled distinctly.
- [x] **04d:** One slow/failing cluster cannot block healthy-cluster/platform use.
  Remote calls remain bounded; partial sources and refresh failure are visible.

### P1-05 Nodes

- [x] **05a:** Names, roles/conditions, Ready status, versions, capacity/allocatable
  resources, pod counts and available usage match the returned source inventory.
- [x] **05b:** Node detail shows the intended node, its Pods/events and source limits.
  Unsupported/missing metrics do not conceal otherwise readable node data.
- [x] **05c:** Pagination/truncation reaches consumers. If underlying node/Pod lists
  are incomplete, dependent counts and totals disclose that coverage.

### P1-06 Namespaces

- [x] **06a:** Namespace inventory, status and workload summaries refer to the
  selected cluster and respect the caller's organization/project access.
- [x] **06b:** Namespace selection shows only matching resources; empty namespace,
  no namespaces and unreadable/partial inventory are distinguished.
- [x] **06c:** Namespace and Pod-list limits remain visible through rollups, filters
  and selection controls; incomplete counts cannot look complete.

### P1-07 Pods

- [x] **07a:** Names/namespace/node, phase/reason, readiness, restarts and available
  detail fields reflect actual objects, including pending/failing/terminating cases.
- [x] **07b:** Namespace/node/problem filtering and refresh target the correct
  cluster. Empty and incomplete results are labelled; invalid filters fail safely.
- [x] **07c:** List/detail/search entry points agree on resource identity. Ordinary
  resource access continues to protect reserved Command Center runtime resources.
  Existing Phase 2 mutation/log/terminal features are regression boundaries, not new scope.
  Step 4 verified list/detail identity and reserved-resource protection; Steps 6–7
  subsequently verified metadata-search boundaries and pinned navigation.

### P1-08 Utilization

- [x] **08a:** CPU/memory capacity, allocation/requests and actual usage have explicit
  units and labels; requested values are never described as measured usage.
- [x] **08b:** With metrics-server available, displayed usage matches its readings.
  Without it, requests/capacity remain usable and the usage source is unavailable.
- [x] **08c:** Forbidden, failed, stale and partially available metric sources are
  identified without converting them to false zero usage or universally healthy data.
- [x] **08d:** Dashboard storage utilization uses existing measured data only when
  available. PVC requests/capacity are labelled separately from actual disk usage.
  No new monitoring stack, storage driver or metrics-server installation is required
  merely to satisfy the unavailable-data case.

### P1-09 Detail, navigation and context

- [x] **09a:** Direct URLs, tabs, refresh and supported namespace/node filters retain
  the correct cluster/resource identity; missing/deleted targets have clear states.
- [x] **09b:** Switching cluster or organization/project clears incompatible selection
  and obsolete cached/in-flight results. No prior-context data is displayed as current.
- [x] **09c:** Admin/operator/viewer controls match API permissions. Supported pages
  work by keyboard and at mobile/desktop widths without hiding essential actions.

### P1-10 Global resource search

**Backend portions verified in Step 6; UI/navigation verified in Step 7.**
Actual backend bounds are stricter than the initial ceilings: six seconds,
500 objects per cluster/kind and eight registrations, with four concurrent sources
per request/eight per process. The dialog requests at most 50 hits and displays
at most ten per group. See [backend contract](resource-search.md) and
[global search](global-search.md). Steps 8–10 subsequently completed the bounded qualification and closure review;
see the [final closure decision](phase-1-closure.md).

- [x] **10a:** Retain page/recent-operation results; add authorized clusters,
  registered infrastructure, Nodes, Pods, Deployments, Namespaces and Services.
  Infrastructure search uses existing inventory, not new live cloud API discovery.
- [x] **10b:** Default remote search to the selected cluster, with an explicit
  all-authorized-clusters option. Organization/project scope remains enforced
  server-side; an empty scope never falls back to another tenant's resources.
- [x] **10c:** Initial search contract: trimmed, case-insensitive metadata-name
  matching; 2–128 characters for remote resource queries; 300 ms input debounce;
  at most 10 displayed results per resource group and 50 resource results overall.
  Local page search may continue for shorter input.
- [x] **10d:** Initial remote-search bounds: at most four simultaneous remote calls
  per search, an eight-second response budget and at most 1,000 enumerated objects
  per resource kind per cluster. Return partial/limited coverage and unvisited
  sources explicitly; never perform unbounded full-fleet reads for every keystroke.
  Test stalled sources, enumeration limits and budget exhaustion.
- [x] **10e:** These initial bounds are Phase 1 acceptance targets, not measured
  production SLOs. Preserve source continuation/truncation information; do not
  claim an exhaustive search from a capped first batch. Update this checklist
  before changing the output, enumeration or deadline contract.
- [x] **10f:** Results identify kind, cluster, namespace where applicable, name and
  available status. No Secret values, unrestricted object payloads, management
  credentials or reserved runtime resources are searchable.
- [x] **10g:** Selecting a result changes cluster context when necessary and opens
  the exact resource/detail. Identically named resources in different namespaces/
  clusters remain distinct; deleted results fail gracefully.
- [x] **10h:** Keyboard navigation, loading, no-match, permission/partial/source-error
  states and obsolete-request cancellation work. Out-of-order responses cannot
  replace results for a newer query/context. Remove the misleading connected-
  resources empty-state promise once the real feature is implemented.

## Verification and evidence required for closure

| Evidence gate | Required result | Planned step |
|---|---|---|
| Automated behavior | Map the criteria above to meaningful parser/client/service/API/UI tests. Reuse existing coverage; add stale-clock, partial-source, auth, search-limit/navigation and multi-tenant cases where absent. | 8 |
| Role/tenant boundaries | Exercise admin/operator/viewer and two organizations/projects using actual API authorization, including direct resource IDs and search results. Scoped terminal grants are not a replacement for ordinary platform resource permissions. | 8, 9 |
| Live integration | On Fedora, verify both supported authentication paths using disposable access where needed, import/reconnect/detail/dashboard/resource views and search. Distinguish live observations from fixtures for failure-only cases. | 9 |
| Safe fault isolation | Fail only a disposable registration's forwarding endpoint; prove other cluster views and management access still work. Simulate missing metrics/permission/large-list cases where a live change would disrupt the original cluster. | 8, 9 |
| Checks | Relevant backend tests, Ruff/format/type checks; frontend tests/type/lint/production build, plus browser checks for the affected flows. Record exact runs and failures; do not add historical counts as though they were a fresh suite. | 8, 9 |
| Cleanup/postflight | Remove only owned test registrations/resources/grants. Confirm original registration, credentials, nodes/workloads and current backup pause state are preserved; leave no active test operation/session. | 9 |
| Closure record | Every criterion has source/test/live evidence or a specific scope decision. Record explicit limits, refresh stale descriptions and update the roadmap/handoff. Any unresolved required item prevents marking Phase 1 complete. | 10 |

The existing kubeconfig, quantity, TLS, live-read, failure/recovery and identity tests
remain useful baseline coverage. Navigation tests that check route existence do
not by themselves verify browser navigation or resource-search behavior.

## Scope decisions and explicit deferrals

- Required: the nine original items plus global metadata search and the dashboard
  overview carryovers in the approved completion plan. Reuse existing resources;
  do not scaffold replacement modules or repeat completed Phase 8 implementation.
- Excluded: new workload forms/mutations, generic dynamic-resource exploration,
  provider/distribution implementations, new auth plugins, CSI installers, Velero
  recovery qualification, additional workflow/remediation actions and HA certification.
- Supported Phase 1 import is defined by authentication/transport capability, not
  a claim that every cloud/provider/lifecycle path is production-qualified.
- This work does not resolve [production release gates](production-readiness-review.md).
  Known dependency findings remain unremediated. No production deployment, fleet
  capacity certification or exact 600-second interactive-token denial guarantee is implied.
- Preserve independent-storage deferral and paused monitoring backups. Live tests
  later require authorization through their delivery step; Step 1 grants none.

## Historical implementation and validation records

These entries are dated snapshots. Old “unstarted” and commit/push notes describe
their original checkpoints; the current closure decision appears at the top and
in the Step 10 record. They do not authorize more work.

## Step 1 completion record

- [x] Mapped the nine core requirements and search carryover to existing UI/backend code.
- [x] Identified existing tests and remaining gaps without claiming fresh execution.
- [x] Defined supported connection/authentication and duplicate-registration behavior.
- [x] Defined measurable acceptance criteria and delivery-step/evidence ownership.
- [x] Separated required closure from optional extensions and production qualification.
- [x] Linked the checklist from the plan and project handoff.

Step 1's original handoff proposed Step 2; Thomas subsequently authorized it.

## Step 2 completion record

Completed December 7, 2026, against baseline `a9605f1`.
Criteria **02a–02c and 03a–03d** are verified within the boundaries below.
See the [registration guide](cluster-registration.md) for the supported user flow.

| Evidence | Result / scope |
|---|---|
| Registration and credential regressions | New `backend/tests/test_cluster_registration.py` covers malformed structures, ambiguous names/references, safe endpoint inspection, unsupported impersonation/file references, matching 512 KiB limits, duplicate-name/independent registration behavior, shared-credential unregister, validated rotation/cache refresh, and active operation/active or closing session guards. |
| Combined backend verification | **194 passed** across registration, Kubernetes, API, configuration/secrets, Command Center sessions/recovery and identity tests. Includes real local HTTPS transport tests for CA/hostname verification, address override, embedded client certificate, rejected authentication and unreachable APIs. These are controlled transport fixtures, not cloud qualification. One existing TestClient/httpx deprecation warning remains. |
| Static checks | Ruff check/format passed for changed backend modules and registration tests; Mypy passed across **214 source files**. |
| Frontend verification | Type checking, ESLint, **53 tests across nine files**, and Linux production Docker build passed after the final layout fix. New input tests cover UTF-8 byte limits, oversized/unreadable/empty files and name truncation. |
| Administrator browser flow | Delayed inspection response after input edit was ignored; oversize file refused; unsupported current context disabled and supported context selected; pasted import and its operation succeeded; duplicate name returned 409. |
| Operator / duplicate behavior | Real operator file import completed against the same Fedora endpoint under another name, owning a separate encrypted credential. |
| Replacement / reconnect | Browser typed-name confirmation was enforced. A structurally valid invalid token cleared earlier health and failed connection verification; fresh dedicated read-only access then passed Settings → Test connection. Registration identity was retained. Replacement worked at mobile and desktop sizes. |
| Viewer / unregister | Viewer import page and write APIs were refused and replacement controls absent. Incorrect unregister confirmation returned 428. Browser typed unregister succeeded; the independent registration still returned live health. |
| Cleanup / postflight | Temporary registrations, service account, namespace and UID/label-checked RBAC fixtures were removed and browser logins logged out. Original registration endpoint/settings/credential ciphertext were unchanged. Fedora finished with **two Ready nodes and 17 healthy active pods**, no active operations/sessions, and backup schedules paused. |

The live imports used a dedicated short-lived read-only service account; bootstrap
administrator credentials were not submitted to the browser. Tokens remained in
memory. Ignored `.tools/phase1-step2-validation/` contains the private driver,
allowlisted result metadata and a credential-free unregister screenshot. Regression
and build output is also ignored under `.tools/step2-*`.

Initial harness URL/accessibility-selector errors were corrected with successful
fixture cleanup. Live replacement then exposed an auto-sizing textarea expanding
the confirmation button beyond the viewport. Fixed-size textareas, minimum-width
constraints and a scrolling replacement dialog resolved it; the final build and
live run passed. Native API/worker/scheduler were reloaded while idle without
configuration changes; local UI is `kplatform-test-ui:phase1-step2`. No migration,
dependency update, node reconfiguration or production deployment was performed.

The checked connection criteria do not close health freshness, partial inventory,
dashboard/utilization or search acceptance. Production dependency findings remain
unresolved, independent repository replication is deferred, and monitoring backups
remain paused. **Step 3 was next after Step 2; Thomas subsequently authorized it, as recorded below.**
Thomas subsequently authorized committing and pushing the pending Steps 1–2 work.

## Step 3 completion record

Completed December 7, 2026, against committed baseline `ccff26d`. Thomas authorized
Step 3; **04a–04d** are verified within the scope below. See
[cluster health and freshness](cluster-health.md) for the UI/API contract.

| Evidence | Result / scope |
|---|---|
| State and freshness policy | New `kubernetes/health.py` evaluates saved observations at response time: current at age ≤180 seconds, stale above 180, unknown without usable successful data, unavailable after a failure. Retained data is explicitly last known; success and attempt timestamps remain separate. |
| UI behavior | Dashboard/list/detail/picker use a shared freshness badge/notice. Browser time updates every five seconds even without fresh responses. Stored/live sources, last attempts, partial sources and failed refreshes are visible; stale/unknown/unavailable coverage cannot produce an all-clear. |
| Optional source handling | Unreadable readiness is unknown/degraded. Missing/denied/failed metrics retain readable core health with unavailable usage and explicit partial-source messages. Existing Pod truncation also marks partial coverage. Node/namespace completeness and deeper metric-sample validation remain Steps 4–5. |
| Concurrency and isolation | Row locks are acquired after remote reads, refreshing lifecycle state before saving. Connection/credential changes invalidate in-flight results. Bounded transport/pagination and eight-way probes preserve independent healthy commits; inventory remains database-only. |
| Backend verification | **149 passed** across `test_cluster_health_freshness.py`, Kubernetes, registration, API and identity. Covers controlled clock boundaries, unknown timestamps, initial/degraded/failure/recovery states, lifecycle ownership and concurrent upgrades, in-flight rotation, optional-source refusal, read budgets and a healthy probe committing before a deliberately blocked peer. Existing verified HTTPS/authentication tests remain included. One existing TestClient/httpx deprecation warning remains. |
| Static/frontend verification | Ruff check/format passed; Mypy passed across **215 source files**. Frontend type checking, ESLint, **57 tests across ten files** and Linux production build passed. New frontend cases cover aging a frozen response, error priority and conservative unknown/server-stale handling. |
| Browser/live verification | Real stale API metadata on a temporary registration appeared as stale/last known on dashboard/list. An advanced browser clock with frozen inventory responses aged a current badge into stale; this did not pause the scheduler or wait a real three minutes. A fixture-only unreachable loopback address returned 503 with retained data while original Fedora health and management readiness returned 200. Operator error views and administrator/viewer recovery/live metadata passed. |
| Cleanup/postflight | Temporary registration removed with shared original credential retained; test logins logged out. Original endpoint/settings/ciphertext unchanged; **2 Ready Fedora nodes/17 healthy active pods**, no active operations/sessions, backups paused and replication deferred. Local UI/API and one process per role verified; the stopped rollout container was removed. |

Private drivers, allowlisted metadata and credential-free screenshots are ignored
under `.tools/phase1-step3-validation/`; checks/build output is under `.tools/step3-*`.
Native API/worker/scheduler reloaded while idle without config changes; current UI
is `kplatform-test-ui:phase1-step3`. No migration, dependency update, original
connection reconfiguration or Kubernetes workload/host/network changes occurred.

This closes the Step 3 observation contract, not all inventory/dashboard/metrics
acceptance or production qualification. Remaining production review findings stay
open, replication deferred and backup schedules paused. **Step 4 was subsequently
authorized and completed below.** Step 3
implementation, tests, documentation and evidence records were subsequently
authorized by Thomas for commit and push.

## Step 4 completion record

Completed December 7, 2026, against baseline `ece426e`. Thomas authorized inventory
consistency only. **05a–05c, 06a–06c, 07a–07b and 09a–09c** are verified for the
current inventory/detail UI. **07c remains partly open for future resource search**;
its list/detail identity and reserved-resource boundaries passed. See
[inventory behavior and API compatibility](cluster-inventory.md).

| Evidence | Result / scope |
|---|---|
| Enumeration/rollups | New coverage records preserve Node, namespace, Pod and event limits. Legacy arrays remain supported with coverage headers; UI requests envelopes without breaking shared array consumers. Row/detail coverage prevents partial rollups appearing complete. Health also retains Node truncation. |
| Node/details | Missing/forbidden metrics retain readable node facts and requests with measured usage unavailable. Optional detail event failure differs from no events; UID filters exclude prior-object history. Unknown Ready conditions remain Unknown. Failed/deleted targets cannot retain cached mutation controls as current. |
| Count consistency | Node counts/requests use active Pods; namespace totals and detail rows include all phases. Topology uses one Pod read for its rollups/tiles and reports Pods on omitted nodes separately from unscheduled Pods. UI explains independent read times and lower bounds. |
| Navigation/filters | URL-backed tabs, namespace/node/problem/warning filters, namespace→Pods, node→Pod detail and Pod→node links retain pinned identity. Refresh, browser history and valid selections absent from partial option lists are handled. Authorized deep links synchronize the top bar; cluster changes clear targets/filters and cancel obsolete reads. |
| Identity/context | Scoped children remount by cluster. Organization/project switch clears selected-cluster storage and reloads query/router state. Account refresh detects changed user/context/permission signatures and reloads; cross-tab detection follows existing account polling. Backend identity regressions enforce actual organization/project isolation; the browser exercised the context-switch/cache-reset path using its existing authorized context. |
| Backend verification | **191 passed** across inventory consistency, Kubernetes, health freshness, workloads, identity, Command Center sessions and API tests. Final **13 overlapping inventory cases** also passed after explicit no-store header checks. Includes simulated pagination/caps, optional-source refusal, count scopes, filters, event limits/UIDs, missing targets, reserved-resource refusal and Unknown conditions. One existing TestClient/httpx deprecation warning remains. |
| Static/frontend verification | Ruff check/format; Mypy **216 source files**; frontend type checking, ESLint with no warnings, **61 tests across eleven files**, and Linux production build passed. URL-state tests prevent incompatible filters being reused or resurrected. |
| Live Fedora/browser | Real inventory totals and topology agreed; keyboard node→Pod detail, reload, namespace/node filters, Clear filters, empty namespace, Back navigation, refresh, warning-event scope and missing targets passed. Controlled partial responses and delayed/aborted old detail responses verified warnings and isolation without changing cluster data. Mobile node details, enabled operator controls, disabled viewer controls and context-cache reset passed; no mutation controls were executed. |
| Cleanup/postflight | Temporary registration and all test logins removed; original shared credential retained. Original endpoint/settings/ciphertext unchanged. Fedora **2 Ready nodes/17 healthy active pods**, no active operations/sessions, UI/API ready and one process per role. Backups paused; independent replication deferred. |

Initial browser assertions were adjusted to await URL-driven state, use actual
accessible tab names and ARIA selection, and await checkbox navigation. Final
checks passed; each earlier attempt removed its fixture and preserved the source.
Partial/delayed browser responses were controlled fixtures, not a real 5,000-object
cluster or cross-tenant production qualification.

Private drivers, allowlisted metadata and credential-free screenshots are ignored
under `.tools/phase1-step4-validation/`; test/build output is under `.tools/step4-*`.
Native API/worker/scheduler reloaded while idle without configuration changes;
UI is `kplatform-test-ui:phase1-step4`. No migration, dependency update, Kubernetes
workload mutation or host/network change occurred. The stopped rollout container
was removed after validation. Step 5 was subsequently authorized and completed below.
Thomas subsequently authorized committing and pushing the completed Step 4 work.

## Step 5 completion record

Completed December 7, 2026, against baseline `ed312e8`. Thomas authorized dashboard
and utilization completion. **01a–01d and 08a–08d** are verified within the current
dashboard's documented source scope. See [dashboard and utilization](dashboard-utilization.md).
Resource search and broader Phase 1 qualification remain Steps 6–10.

| Evidence | Result / scope |
|---|---|
| Dashboard scope | Registered-machine SSH health, current running/problem Pod observations with coverage, cluster/source alerts, selected-cluster storage, authorized audit activity and active/recent operations. Provider/distribution counts are labelled catalogs. Scope, read/sample times, refresh and destination links are explicit. |
| CPU/memory contract | Actual usage, workload requests, allocatable resources and capacity have separate labels/units. Unique NodeMetrics samples require valid timestamps/windows and quantities; explicit zero is retained. CPU/memory completeness is independent, and aggregate measured usage requires every returned Node plus complete Node inventory. Missing/stale/invalid samples stay unavailable; truncated Node/Pod inventories mark request totals incomplete. |
| Backend verification | **151 passed** across dashboard utilization, Kubernetes, monitoring, machine health, inventory, identity and health freshness. Subsequent **64 overlapping utilization/Kubernetes/monitoring cases** passed after coverage changes; final **24 overlapping utilization/monitoring cases** passed after the source-age query guard. These counts are separate runs, not unique tests to sum. One existing TestClient/httpx deprecation warning remains. |
| Static/frontend verification | Ruff check/format, Mypy **217 source files**, frontend type checking, ESLint, **65 tests across twelve files**, and Linux production build passed. Presentation tests cover real zero, invalid/stale values, independently aging SSH checks, workload exclusion/lower bounds, filesystem gaps and missing storage values. |
| Real Fedora/browser | Configured Prometheus `node_disk` query returned **ok** with usable filesystem series; only that fixed metric was requested. Real SSH inventory, workload coverage, dashboard sections, administrator audit link, operator/viewer access explanations with no audit request, pinned Pod links and mobile layouts passed. Fedora metrics-server was unavailable: real views correctly showed requests/capacity and missing measured coverage. Exact measured CPU/memory values, zero and aggregation are established by backend fixtures, not claimed as live metrics-server evidence. No addon was installed. |
| Controlled edge states | Empty cluster/machine/operation responses, forbidden/partial metrics and no false all-clear were verified. Frozen responses plus an advanced browser clock aged machine/platform/workload/CPU-memory observations without a real scheduler outage. Focused browser checks cover loading, failed inventory with independent sections usable, and storage zero, latest-point gap, empty/denied states and monitoring link. |
| Cleanup/postflight | Test logins logged out; no fixture cluster or credential created. Original connection settings/endpoint/ciphertext unchanged. Fedora **2 Ready nodes/17 healthy active Pods**, no active operations/sessions, backup schedules paused and replication deferred. UI/API readiness and one native process per role verified; exact stopped rollout container removed after success. |

The focused loading harness was corrected for request timing and retry handling;
these were validation-script changes. Controlled responses are not actual host,
tenant or production outages. Existing production review findings remain open.

Native API/worker/scheduler reloaded while idle without configuration changes;
PID handoff remains `.tools/notifications-validation/local-pids.json`. UI is
`kplatform-test-ui:phase1-step5`. Ignored private evidence lives under
`.tools/phase1-step5-validation/` and `.tools/step5-*`. No migration, dependency,
host/network, workload, monitoring configuration or backup policy change occurred.
**Steps 6–10 remain unstarted.** Thomas subsequently authorized committing and pushing this work, then starting Step 6.

## Step 6 completion record

Completed December 7, 2026, after Step 5 was committed and pushed as `c6a7bda`.
Thomas then authorized starting Step 6. This completes the resource-search
**backend**; combined search/navigation acceptance remains unchecked until Step 7.

| Evidence | Result / scope |
|---|---|
| Search types/identity | All seven entity types supported through one metadata-only endpoint. Saved cluster names/machine names and SSH hosts; live names/namespaces/labels. Allowlisted responses include resource/cluster identity, namespace, source/read time and bounded status summaries, with deterministic exact/prefix/substring ranking. No Secret endpoint, annotation/content search or raw resource payload returned. |
| Authorization | Existing encrypted Kubernetes access and reserved adapter reused. API policy requires cluster-read access, plus infrastructure-read access for machines. Explicit and ORM organization/project constraints, selected-cluster 404 without fallback, assigned-machine scope and reserved namespaces/Pods are tested. Real OIDC dependencies cover unauthenticated, member-denied and viewer/operator/admin reads plus project-header isolation. |
| Bounded/partial reads | Six-second remote budget; eight registrations; 500 objects per source; 200-row requested pages; 1 MiB response cap; two-second/remaining transport timeouts; four in flight per request/eight admitted per process. Bounded database match and final result counts. Repeated pagination, source refusal/absence, response/cluster/result truncation and saturated capacity are explicit coverage states. Slow-peer fixture verifies timely return with fast-peer results and no ORM work in background workers. |
| Automated verification | Search tests cover machine binding/address lookup, literal SQL wildcard characters, metadata-only matching, scope, credentials/access absence, limits, redaction, overload and slow peers. **144 tests passed** in the final clean sequential search/authorization/inventory/API/Kubernetes run, including 23 search cases; one existing TestClient/httpx deprecation warning remains. Ruff check/format and Mypy **220 source files** passed. No frontend source changed, so Step 5's frontend build/test evidence is retained without claiming a new UI search test. |
| Live Fedora | Real administrator/operator/viewer sessions queried saved clusters, selected Nodes with Ready status, assigned worker1 and namespace-scoped collections covering all seven requested kinds. Source coverage was complete. These were read-only API checks through the running frontend proxy, not new dialog behavior or a live failure/overload drill. |
| Cleanup/postflight | Test logins logged out, no fixture registration/credential created, original endpoint/settings/ciphertext unchanged. Fedora **2 Ready nodes/17 healthy active Pods**. Idle native API/worker/beat reloaded from the backend configuration directory; UI/API readiness and one process per role verified. No active operations/sessions; backups paused and independent replication deferred. |

An initial 20-case search run passed. Two later test launchers overlapped on the
isolated test database; those runs were stopped and their results discarded.
The final regression run used one test process and rebuilt the test schema.
Development data and Fedora were unaffected. Remote-search limits do not certify
database/provider-token latency or broader production/HA readiness.

PID handoff remains `.tools/notifications-validation/local-pids.json`; UI remains
`kplatform-test-ui:phase1-step5` because no frontend rollout was needed. Private
drivers/allowlisted reports are ignored under `.tools/phase1-step6-validation/`;
test/static logs are under `.tools/step6-*`. No dependency, migration, cluster
workload, host/network, monitoring or backup-policy changes occurred.
**Steps 7–10 remain unstarted. Step 6 changes are not committed or pushed.**

## Step 7 completion record

Completed December 7, 2026. Thomas authorized completing global resource search
and navigation. **10a–10h and the remaining search portion of 07c** are verified
for the supported UI/API contract; this does not close Steps 8–10 or establish
production readiness. Guide: [global search](global-search.md).

| Evidence | Result / scope |
|---|---|
| Dialog behavior | Preserves immediate permission-filtered page and recent-operation matching. Resources use a 300 ms debounce, selected-cluster default, explicit all-authorized scope and type controls. Grouped rows identify kind/name/cluster/namespace/status; requests cap at 50 hits and display caps at ten per group. The old connection-enables-search promise is removed. |
| Source/access states | Pending, short/long input, absent selection, complete empty, failed/retry and partial/limited states remain distinct. Expandable source coverage identifies omitted work; resource failures do not hide local page/operation matches. Backend authorization, project scopes and reserved-resource exclusions remain authoritative. |
| Cancellation/context | Input/type/scope/access-context changes hide obsolete rows immediately, clear pending timers and abort the previous browser request. Closing unmounts state; reopening starts fresh. Async callbacks check their abort signal before publishing. Existing identity/context changes reload caches. This does not forcibly terminate server work already admitted under Step 6 bounds. |
| Result identity | Cluster UUID and machine UUID routes; Kubernetes destination pins cluster/kind/namespace/name/UID. Authorized destinations synchronize the selector; changing the cluster from a resource page clears the target. Existing Node/workload views are reused; namespace results show summary/coverage and a pinned Pod link. Node/namespace summaries now retain UID; changed/missing expected UID hides details/actions and explains replacement. This is a read/navigation safeguard, not an atomic mutation API precondition. |
| Automated checks | **60 backend tests passed** across search, inventory consistency and workloads, including UID retention across node/namespace/workload details. Ruff check/format and Mypy **220 source files** passed. Frontend type/lint, **71 tests across thirteen files**, and final Linux production build passed. New tests cover all destination types, same names in different scope, invalid identities/path injection, UID mismatch, group caps and local matching. One existing backend TestClient/httpx deprecation warning remains. |
| Real Fedora/browser | Real page/operation matching/navigation, all seven resource kinds by mouse, Node selection by keyboard and pinned reload, operator/viewer reads, explicit broader scope without a selected cluster and mobile layouts passed. No Pod exists in default; real Pod checks use an existing kube-system Pod. No workload was created. |
| Controlled browser cases | Controlled clock verifies debounce; held requests verify abort on newer query/scope, with previous rows hidden. Partial/group caps, coverage details, failed search with retained recent operations, retry, empty/short/long input, same-named Pods in different cluster/namespace targets, replacement UID and deleted targets are fixtures. The second registration and namespace exist only in browser responses; no real registration, namespace or access grant was created. |
| Cleanup/postflight | Test logins logged out, original endpoint/settings/ciphertext unchanged, Fedora **2 Ready nodes/17 healthy active Pods**. No active operations/sessions; backup schedules paused and independent replication deferred. Native API/worker/beat reloaded while idle without config changes; one process per role and UI/API readiness verified. Exact stopped rollout containers removed after successful final validation. |

Initial browser assertions were corrected to distinguish native select options
from command-list results, await the resource group instead of matching a recent
operation, use a controlled clock for debounce under build load, and expect the
shared safe not-found message. Earlier attempts cleaned up successfully. These
were harness corrections; controlled clock/cross-cluster/error fixtures are not
claims of a real scheduler, tenant or multi-cluster outage.

Final test UI: `kplatform-test-ui:phase1-step7-final`. PID handoff remains
`.tools/notifications-validation/local-pids.json`; ignored validation material is
under `.tools/phase1-step7-validation/` and `.tools/step7-*`. The search button text
was constrained to fit the existing top bar; the final image repeated frontend
checks after that adjustment. No dependency/migration/host/network/workload/
monitoring/backup-policy change occurred. Thomas subsequently authorized committing and pushing the completed Steps 6–7
implementation, tests and documentation. **Steps 8–10 are unstarted.**

## Step 8 completion record

Completed December 7, 2026, against committed/pushed Steps 6–7 baseline `487dbf8`.
Thomas authorized targeted automated acceptance coverage. The
[automated acceptance map](phase-1-automated-acceptance.md) links every criteria
group to reusable tests and separates prior browser evidence from fresh execution.
**Phase 1 remains open: Steps 9–10 have not started.**

| Evidence | Result / scope |
|---|---|
| Fresh backend regressions | **247 tests passed** across new Phase 1 acceptance, registration, health freshness, inventory, utilization, resource search, Kubernetes TLS/client behavior, machine health, monitoring, identity, API and workload tests. One existing TestClient/httpx deprecation warning remains. This is one fresh sequential run, not a sum of historical runs. |
| Added API boundaries | Four new cases use real OIDC/JWT/API/database authorization with simulated upstream transports. Two organizations and two projects have positive inventory/search results and negative direct cluster/machine IDs. Withheld IDs cannot reach the Kubernetes transport. Viewer reads survive while writes are denied; operator reads/writes follow existing authority. Same-name namespace search distinguishes permission failure, safe error redaction, recovery and a complete empty result. |
| Frontend boundary fix | A new test failed because seven ten-result groups could total 70 if a response exceeded the requested limit. The grouping helper now independently caps the UI at 50 overall and ten per group, preserving a limited-results warning. Existing normal backend responses were already capped by the requested limit. |
| Frontend/static checks | **72 frontend tests in thirteen files**, type checking, ESLint and Linux production build passed. Backend Ruff check and format cover app/tests (**290 files formatted**); Mypy **220 source files** passed. The maintained UI script also passed Ruff/format and Python compilation. |
| Maintained UI acceptance | `scripts/check-phase1-ui.py` passed for real local administrator/operator/viewer logins with synthetic cluster/resource responses. Covers immediate local matching, selected-scope default/no silent fallback, controlled-clock 300 ms debounce, server metadata matches, request caps, obsolete-row hiding, abort on input/scope/close, fresh reopen, partial/error/retry/empty states, keyboard selection of another pinned cluster, UID replacement/deletion and role-visible controls. A synthetic account-context refresh verifies clearing selection and reloading at root; real cross-tenant authority is proven separately by the API cases. |
| Reproducibility/cleanup | The new UI runner blocks browser mutations, never forwards fixture cluster paths to Kubernetes, closes held routes and logs out in `finally`. It creates no real registration/namespace/credential. Source passwords remain environment-only. Final UI/API readiness, one native API/worker/beat process per role, no active operations/sessions and paused backups were verified; the exact stopped rollout container was removed. |

The first new multi-tenant fixture needed an explicit organization header after a
second membership changed the implicit alphabetical default. Initial UI fixtures
needed the rendered-button hydration wait and the normal Service labels field;
held-request teardown was corrected to release routing tasks. These were fixture
corrections. The overall UI result cap was the only application behavior change.

The UI runner uses synthetic data and does not qualify Fedora connectivity,
credential import, worker orchestration or real multi-cluster outages. No new
Fedora workload or networking test was run; Step 9 owns that full campaign.
Production findings and deferred independent replication remain unchanged.

Test UI is `kplatform-test-ui:phase1-step8`; backend processes/configuration were
unchanged. PID handoff remains `.tools/notifications-validation/local-pids.json`.
Allowlisted UI results/rollout/postflight evidence are ignored under
`.tools/phase1-step8-validation/`; logs under `.tools/step8-*`. No dependency,
migration, host/network, workload, monitoring or backup-policy changes occurred.
Thomas subsequently authorized committing and pushing the completed Step 8
implementation, tests and documentation. **Steps 9–10 remain unstarted.**

## Step 9 completion record

Completed December 8, 2026 against `16b24c9`. Thomas authorized live end-to-end
validation. Detailed evidence and boundaries: [live validation](phase-1-live-validation.md).
**Step 10 remains unstarted; Phase 1 is not yet declared closed.**

| Gate | Fresh result |
|---|---|
| Preflight | Local UI/API, API/worker/beat roles and healthy PostgreSQL/Redis/Keycloak/Mailpit; Fedora two Ready nodes/17 healthy active Pods; no active work/sessions and backups paused. |
| Supported import | Administrator certificate paste import and operator short-lived read-only token file import succeeded through a verified TLS forwarding endpoint, with independent encrypted credentials. Four successful real worker operations cover two imports and two reconnects; inline mode was disabled. |
| Three-role UI/API | Health/Nodes/namespaces/Pods/events/topology, utilization, selected Node search/keyboard navigation/reload, namespace→Pod links, node filters, refresh, empty namespace, mobile views and viewer restrictions passed. Viewer import POST was denied; no workload/node actions were executed. |
| Source limits | Real metrics-server readings were unavailable; requests/capacity fallback and disabled viewer install control were truthful. Existing Prometheus filesystem measurements returned usable data. No addon or monitoring configuration changed. Missing/denied/large-list/slow-peer edge fixtures retain their separate automated evidence. |
| Failure isolation | Stopping only the temporary loopback forwarding listener produced real 503/unavailable/retained health and unreachable views. Original direct access, management readiness and broader partial search remained usable. This is access-path isolation on one physical cluster, not a second cluster or real Fedora-host outage. |
| Recovery | Restoring the same listener and real worker reconnects restored current health for both registrations. Original endpoint, TLS identity, node networking and credentials were preserved. |
| Cleanup/postflight | Both registrations, their two independent encrypted credentials and owned namespace/SA/ClusterRole/binding removed; UIDs/ownership checked. Relay stopped and logins logged out. Original active Pod UID set unchanged; final two Ready nodes/17 healthy Pods, UI/API ready, one process per native role, no active work/sessions, backups paused. |

The initial temporary kubeconfig's null TLS name was corrected to the original
verified hostname/IP after cleanup; a supplemental Pod selector was corrected
from button to the existing link. These were harness corrections. No application
code changed, so earlier automated counts/build checks are retained rather than
claimed as newly rerun. No dependency/migration/host/network/workload/monitoring/
backup-policy change or production/HA approval occurred. Independent repository
replication remains deferred.

Private evidence is ignored under `.tools/phase1-step9-validation/`; raw credentials
were kept in memory. UI stays `kplatform-test-ui:phase1-step8`, with unchanged
native configuration and PID handoff `.tools/notifications-validation/local-pids.json`.
Thomas subsequently authorized committing/pushing Step 9 evidence and completing
Step 10. The closure decision is recorded separately below once reviewed.


## Step 10 completion record

Completed December 8, 2026 after Step 9 evidence was committed/pushed as `4849364`.
Thomas authorized the closure review. Reviewed all **39 unique checked criteria**
across the nine core requirements and search carryover. No required Phase 1 item
remains open under the supported contract; no unchecked item was waived or hidden.

Published [Phase 1 closure](phase-1-closure.md) with the completed requirement/
evidence matrix, source and authentication contract, concrete usage steps, limits,
known live-versus-fixture boundaries and outside-phase work. Updated the current
matrix, plan, README, loose-ends table, guides, production-review cross-reference
and agent handoff; historical validation records remain dated snapshots.

Verification was documentation-only: criterion counts/uniqueness, evidence
references, repository links/anchors and diff/added-content checks. Reused the
247-backend/72-frontend Step 8 evidence and successful Step 9 live/views/postflight
records without claiming a newly executed suite or drill. No application,
configuration, dependency, migration, workload, host or backup change occurred.

**Phase 1 is functionally complete.** Production readiness and HA/provider/storage
qualification remain separate and retain their open findings. Independent backup
replication stays deferred and monitoring backup schedules stay paused. No next
feature/drill is authorized by closure. Thomas subsequently authorized committing
and pushing this closure milestone; Step 9 is on GitHub as `4849364`.
