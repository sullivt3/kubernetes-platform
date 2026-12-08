# Phase 1 completion and supported scope

**Decision: Phase 1 is functionally complete as of December 8, 2026.** All ten
completion steps and all **39 acceptance criteria** are satisfied within the
contract below. The nine original requirements and global resource-search
carryover are implemented, tested and documented. No required Phase 1 feature
is deferred. This decision does **not** approve a production release or certify HA.

Step 8 implementation/tests are committed as `16b24c9`; Step 9 live evidence is
committed as `4849364`. This Step 10 review reconciles the evidence and current
usage documentation. It makes no application or infrastructure change and does
not claim a fresh regression run, dependency audit or live drill.

## Completed requirement and evidence matrix

Every row is **complete** within its stated boundary. Individual criteria and
historical step records remain in the [acceptance checklist](phase-1-acceptance-checklist.md).
The [automated coverage map](phase-1-automated-acceptance.md) identifies test files;
[Step 9 live evidence](phase-1-live-validation.md) records the actual Fedora drill.

| Requirement / criteria | Delivered behavior | Automated evidence | Browser/live evidence and limit |
|---|---|---|---|
| Dashboard — 01a–01d | Platform dependencies, authorized clusters, registered SSH health, workload coverage, alerts, audit activity, active/recent operations and selected-cluster storage. Scope/read times, unknown/partial/error states and navigation are explicit. | Utilization/health/machine tests and frontend presentation/freshness tests; three-role fixture UI runner. | Step 5 section/role/mobile checks; Step 9 usable dashboard/platform during disposable endpoint failure and real configured filesystem measurements. Catalog counts are not infrastructure health. |
| Registration — 02a–02c | Paste/file input, context inspection/selection, actionable validation, encrypted independent credentials and tracked connection work. | Registration/parser/identity tests cover malformed/oversized/unsupported input, duplicate names and safe error handling. | Administrator certificate paste import and operator token file import through a verified relay and real worker succeeded in Step 9; viewer import denied. |
| Existing-cluster connection — 03a–03d | Verified HTTPS, supported certificate/token access, address/TLS-name overrides, reconnect/replacement, guarded unregister and shared-credential protection. | Verified local TLS client/server tests; registration, credential and active-operation/session guards. | Steps 2/9 import and reconnect; Step 2 replacement/refusal/recovery; Step 9 four worker operations, independent temporary credentials removed while original preserved. Generic external auth plugins are excluded. |
| Health — 04a–04d | Current/stale/unknown/unavailable observations; retained data never becomes current by default. Optional sources stay separate and independent views remain usable. | Clock/source/budget/concurrency and retained-failure/recovery tests. | Step 3 stored/clock/unreachable fixture evidence; Step 9 real temporary endpoint refusal, original direct access/readiness/search independence and worker recovery. No actual Fedora control-plane outage claimed. |
| Nodes — 05a–05c | Identity, conditions/readiness, resource scope, Pods/events, coverage/limits, explicit refresh and details. | Kubernetes/inventory/quantity tests, UID retention and reserved boundaries. | Steps 4/9 real Fedora Node reads, keyboard detail/search/pinned reload and role controls. No node mutation was executed. |
| Namespaces — 06a–06c | Namespace inventory/status/Pod rollups, scoped navigation, empty/error distinctions and partial coverage. | Inventory/count/filter/tenant tests. | Steps 4/9 namespace→Pod links, refresh, empty namespace and scoped reads; capped/denied fixtures remain separate evidence. |
| Pods — 07a–07c | Namespace/node identity, state/readiness/restarts, filtering, details and list/search/navigation consistency. | Inventory/workload/search tests, same-name namespace recovery, UID/event identity and reserved-runtime guards. | Steps 4/9 real Pod views/filter/reload; Step 7 controlled cross-cluster/namespace/replacement/deletion navigation. No new Pod was required for the drill. |
| Utilization — 08a–08d | Measured CPU/memory separated from requests, allocatable and capacity; valid sample age/coverage required. Measured storage has an identified existing source. | Quantity/window/timestamp/zero/coverage/requests tests; fixed monitoring selection/source-age and frontend freshness tests. | Metrics-server was unavailable in Fedora: truthful requests/capacity fallback passed live, while measured CPU/memory accuracy is fixture verified. Original Prometheus filesystem query returned usable data. No addon installed to disguise unavailability. |
| Detail/context — 09a–09c | Pinned URLs and filters, clear missing/replaced targets, context cache/selection reset, permission-aware controls and accessible navigation. | Actual OIDC/API/database tests across two organizations/projects; direct-ID denial before transport; URL and UID tests; maintained UI context-refresh fixture. | Steps 4/7 history/mobile/context and target checks; Step 9 three-role live detail/filter/search/reload. Cross-tenant authority is API test evidence, not a newly performed multi-tenant live outage. |
| Global resource search — 10a–10h | Pages/recent operations plus authorized clusters/machines/Nodes/Pods/Deployments/namespaces/Services; explicit scope/type, debounce/cancel, grouped metadata/status, limits/partial coverage and exact destinations. | Matching/ranking/role/scope/pagination/byte/deadline/admission tests; independent 50-total/ten-per-group UI cap; fixture UI runner for cancel/close/reopen/retry/navigation. | Step 7 all seven kinds and controlled same-name failures; Step 9 real selected Node search/keyboard/reload plus broader partial search during forwarding failure. Search is bounded metadata enumeration, not an exhaustive index. |

## Evidence retained for closure

- **Step 8:** one fresh sequential run of **247 backend cases**, backend Ruff/format,
  Mypy **220 source files**, frontend type/lint/**72 tests in thirteen files**/
  production build, and the maintained synthetic-response UI runner as real local
  administrator/operator/viewer accounts. One existing TestClient/httpx deprecation
  warning remains. Historical test counts are not added to this run.
- **Step 9:** certificate/token imports, two reconnects, three-role live reads/UI,
  isolated forwarding failure/recovery and cleanup on the existing Fedora lab.
  Final state: two Ready nodes, the same 17 healthy active Pod identities,
  original credential/settings unchanged, no drill registrations/credentials/RBAC
  or active work/sessions, backups paused and local UI/API/native roles healthy.
- **Earlier steps:** targeted registration, source/freshness, inventory, dashboard
  and search browser cases supplement those runs. Controlled clocks, refusals,
  large inventories and same-name targets are explicitly identified as fixtures.
- **Step 10:** documentation/criteria/link/evidence consistency review only. Live
  health is an as-tested Step 9 result, not an ongoing availability guarantee.

## Supported behavior and explicit limits

| Area | Supported contract / limit |
|---|---|
| Generic import | Self-contained kubeconfig with embedded CA and client certificate/key or bearer token over verified HTTPS. Paste or file, 512 KiB input limit, supported context selected and stored encrypted. No automatic generic bearer-token renewal. |
| Unsupported generic auth/transport | External credential/CA files, `exec`/`auth-provider` helpers, generic cloud/OIDC plugins, basic/anonymous auth, HTTP, proxy-url and disabled TLS verification are rejected. Provider-managed token refresh remains a separate integration. |
| Credentials/unregister | Replacement/reconnect uses current settings; active work or session cleanup can block edits. Duplicate endpoint registrations remain independent. Unregister forgets platform access and eligible owned credentials; it does not reset nodes, delete workloads or revoke a supplied remote identity. |
| Health/freshness | Normally minute-based cluster probing with a 180-second freshness policy; browser-cached observations also age. Machine SSH liveness expires after three configured probe intervals and is separate from power/Kubernetes state. These policies are not availability SLOs. |
| Inventory/utilization | Coverage/counts apply to returned resources and observation times. Capped lists yield partial/lower-bound figures. Measured aggregates require complete fresh coverage; missing data remains unavailable. PVC requests/capacity are not measured disk consumption. |
| Filesystem data | Optional configured Prometheus root cAdvisor node/device series, up to eight. Raw source samples and latest evaluation are freshness guarded. Not every mount/physical disk and no inferred whole-cluster storage percentage. |
| Search | Trimmed 2–128 characters; 300 ms UI debounce. Selected cluster by default; broader authorized scope is explicit. Six-second remote budget, eight registrations, 500 objects per cluster/kind, four in flight per request/eight per process, 1 MiB responses and at most two seconds/remaining per call. UI requests/displays at most 50 overall and ten per kind; source limits remain visible. No Secret/content search or cursor/index. |
| Identity/navigation | Application read/write policy plus actual cluster credential RBAC; organization/project scopes enforced server-side. Reserved Command Center runtimes excluded. Expected UID mismatch hides replaced-target controls; this is not an atomic precondition for every existing mutation API. |
| Qualification boundary | Existing local management stack and two-node Fedora setup, with multiple registrations/access paths to the same physical cluster. Does not qualify all clouds/distributions, real multi-cluster failover, load, production IdP/edge or storage/HA failure domains. |

## Using the completed Phase 1 features

1. Sign in with your organization's configured identity provider and select the
   organization/project context. Viewer accounts inspect; operators/admins can
   manage the actions permitted by the server.
2. Use **Import cluster**, paste or upload a supported kubeconfig, read/select its
   context and name the registration. Track its connection operation; registration
   and a current successful health observation are separate facts.
3. Open the cluster overview and Nodes/Namespaces/Pods/Events/Topology tabs.
   Follow pinned links, select namespace/node filters and refresh. Read source,
   observation age and coverage notices before interpreting totals or green state.
4. Use the dashboard for registered infrastructure/workload/operation summaries.
   Read measured versus requested labels. Select a cluster for its existing
   configured Prometheus filesystem source; absence is explicit, not zero usage.
5. Open top-bar search with the button or Ctrl+K/Command+K. Pages/operations match
   immediately; type at least two characters for resource metadata, choose the
   desired scope/type and open a grouped result by keyboard or mouse. Refine
   partial results; deleted/replaced targets require a new search.
6. For changed access, use the supported connection settings/credential replacement
   and **Test connection** workflow. To forget an import, use **Settings →
   Unregister** and type its name. Preserve/revoke the underlying remote identity
   separately according to your environment's access policy.

Detailed instructions: [registration](cluster-registration.md),
[health/freshness](cluster-health.md), [inventory](cluster-inventory.md),
[dashboard/utilization](dashboard-utilization.md), [search UI](global-search.md)
and [search API](resource-search.md). Repeatable automated commands are in the
[acceptance guide](phase-1-automated-acceptance.md).

## What remains outside Phase 1

The [production-readiness review](production-readiness-review.md) remains the
release authority: its open dependency, packaging, identity, self-monitoring,
recovery and target-qualification findings are not closed by this functional
milestone. Phase 2 forms/explorer, provider/distribution/HA qualification, actual
workload-volume restores, administration refinements and later integration UI
remain in the [Phases 1–8 loose-ends table](phases-1-8-loose-ends.md).
Independent backup replication is still deferred until a suitable separate
storage destination exists; leave the validated monitoring schedule paused.
No next implementation, rollout, drill, commit or push is authorized by closure
alone. Continue only with Thomas's next instruction.
