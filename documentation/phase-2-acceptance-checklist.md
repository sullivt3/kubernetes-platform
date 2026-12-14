# Phase 2 acceptance checklist

**Established:** December 8, 2026, against source baseline `2b484ea` and the
[Phase 2 completion plan](phase-2-completion-plan.md); that contract was committed
in `53cb885`, the Step 2 implementation baseline.
**Step 1: complete — acceptance contract and evidence ownership documented.**
**Step 2: complete — core resource workspace consistency and bounded validation recorded below.**
**Step 3: complete — server-bound reviews, guarded direct mutations and bounded validation recorded below.**
**Step 4: complete — shared Pod/Deployment/ReplicaSet forms, lossless edits and owner acknowledgement recorded below.**
**Step 5: complete — StatefulSet/DaemonSet forms and observed rollout recorded below (04d verified live in Step 13).**
**Step 6: complete — Job/CronJob forms, run feedback and observed outcomes recorded below.**
**Step 7: complete — Service form, shared builder, allocated-field edits and observed endpoints/addresses recorded below (06d verified live in Step 13).**
**Step 8: complete — ConfigMap/Secret forms, explicit per-key intent and hidden Secret values recorded below (07d verified live in Step 13).**
**Step 9: complete — generic explorer backend: bounded catalog, scoped reads and reviewed dynamic changes recorded below.**
**Step 10: complete — API explorer UI, audited form schemas and generated forms recorded below (09d verified live).**
**Step 11: complete — workload actions, logs, events, pod terminals and value-free apply rejections recorded below.**
**Step 12: complete — automated acceptance map, route-wide authorization tests and combined browser runner recorded below.**
**Step 13: complete — isolated live workload validation recorded below.**
**Step 14: complete — Phase 2 closed; see the [closure record](phase-2-closure.md).**

Thomas authorized establishing this checklist. This step inspected source and
existing tests; it did not implement application behavior, execute those tests,
change infrastructure or perform a live drill. Unchecked criteria below require
recorded evidence before closure, including criteria with existing foundations.
Step 1 completion means the contract exists, not that the product passes it.
Thomas subsequently authorized Step 2; its implementation and evidence are
recorded in [core resource workspaces](phase-2-workspaces.md). Step 3 was then
authorized and is recorded in [reviewed edits and mutations](phase-2-mutations.md).

## Requirements and evidence ownership

The original thirteen requirements are Pods, Deployments, Services, ReplicaSets,
StatefulSets, DaemonSets, Jobs, CronJobs, ConfigMaps, Secrets, YAML editor, logs
and events. Broader guided forms and generic API-resource exploration are explicit
carryovers from the [loose ends](phases-1-8-loose-ends.md), as explained in the plan.
Pod terminals and existing controller actions are retained regression boundaries.

“Owner” identifies the delivery step responsible for behavior/evidence, not a
person assigned automatically. Step 12 consolidates automated acceptance; Step 13
records bounded live validation; Step 14 reconciles the final evidence matrix.

| Group / source | Current source and test anchors | Gap / evidence owner |
|---|---|---|
| P2-01 Core read workspaces / all ten resource kinds | [Registry](../backend/app/modules/workloads/kinds.py), [service](../backend/app/modules/workloads/service.py), [list](../frontend/features/workloads/resource-list.tsx), [detail](../frontend/features/workloads/resource-detail.tsx); workload list/detail tests | Step 2: URL/context/UID, coverage and consistent states; backend and browser evidence |
| P2-02 YAML and mutation contract / YAML editor + all mutation paths | [Apply](../backend/app/modules/kubernetes/apply.py), [routes](../backend/app/api/routes/workloads.py), [review UI](../frontend/features/workloads/yaml-apply.tsx); plan/apply/action tests | Step 3: server/browser guarantees, ownership policy, concurrency, sensitive diffs and multi-object outcomes |
| P2-03 Pods, Deployments, ReplicaSets / original + forms carryover | [Shared form](../frontend/features/workloads/deployment-form.tsx), [builder/parser](../frontend/features/workloads/deployment-manifest.ts), [frontend tests](../frontend/tests/workloads.test.ts) | Step 4 (complete): shared multi-container form, direct Pod/standalone ReplicaSet, lossless edits and ownership handling |
| P2-04 StatefulSets, DaemonSets / original + forms carryover | [Shared form](../frontend/features/workloads/deployment-form.tsx), [builder/parser](../frontend/features/workloads/deployment-manifest.ts), [rollout/prerequisites](../backend/app/modules/workloads/service.py) | Step 5 (04a–04c complete): StatefulSet/DaemonSet forms, observed rollout and storage/service prerequisites; 04d real bound claim persistence verified live in Step 13 |
| P2-05 Jobs, CronJobs / original + forms carryover | [Shared form](../frontend/features/workloads/deployment-form.tsx), [builder/schedule validation](../frontend/features/workloads/deployment-manifest.ts), [outcome/trigger/suspend](../backend/app/modules/workloads/service.py) | Step 6 (05a–05d complete): Job/CronJob forms, schedule/timeZone validation, trigger identity, suspend scope, observed outcomes and template immutability |
| P2-06 Services / original + forms carryover | [Service form](../frontend/features/workloads/service-form.tsx), [shared builder](../frontend/features/workloads/deployment-manifest.ts), [exposure](../backend/app/modules/workloads/summaries.py) | Step 7 (06a–06c complete): shared Service builder, allocated-field edits, immutable cluster IP refusal and observed endpoints/addresses; 06d live connectivity verified in Step 13 |
| P2-07 ConfigMaps, Secrets / original + forms carryover | [ConfigMap/Secret forms](../frontend/features/workloads/config-form.tsx), [builders](../frontend/features/workloads/config-manifest.ts), [per-key review](../backend/app/modules/workloads/reviews.py) | Step 8 (07a–07c complete): ConfigMap/Secret forms, explicit keep/replace/delete per key, server-filled kept Secret values and hidden previews; 07d live consumers verified in Step 13 |
| P2-08 Explorer backend / generic API carryover | Apply discovery; [CRD service](../backend/app/modules/kubernetes/custom_resources.py), [CRD tests](../backend/tests/test_custom_resources.py) | Step 9 complete: [explorer service](../backend/app/modules/kubernetes/explorer.py), [explorer tests](../backend/tests/test_explorer.py); served catalog, bounded access and policy parity |
| P2-09 Explorer UI / generic API and forms carryover | [API explorer](../frontend/features/explorer/explorer.tsx), [schema form model](../frontend/features/explorer/schema-model.ts), [explorer tests](../frontend/tests/explorer.test.ts), [browser runner](../scripts/check-phase2-explorer.py) | Step 10 verified 09a–09d (09d live, December 14) |
| P2-10 Controller actions / existing workload surface | Workload service/routes and scale/restart/history/trigger tests | Step 11 verified 10a–10d: [operations tests](../backend/tests/test_workload_operations.py), [rejections](../backend/app/modules/kubernetes/rejections.py), [browser runner](../scripts/check-phase2-operations.py) |
| P2-11 Logs / original | [Pod I/O](../frontend/features/workloads/pod-io.tsx), log service/routes and log tests | Step 11 verified 11a–11d: container states, explicit log states, bounded follow and upstream close |
| P2-12 Events / original | Resource detail, service event inventory, inventory coverage | Steps 2/11 verified 12a–12d: UID-scoped events, no invented fields, denied/failed/empty/truncated states |
| P2-13 Pod terminal / retained surface | Pod I/O/routes/terminal framing and origin tests | Step 11 verified 13a–13d: target/container validation, access re-check, close codes and value-free audit |
| P2-14 Acceptance and closure / completion plan | [Phase 1 model](phase-1-acceptance-checklist.md), [production gates](production-readiness-review.md) | Steps 12–14: role/tenant API tests, browser journeys, isolated live evidence and closure |

Existing backend anchors below are in [test_workloads.py](../backend/tests/test_workloads.py):
`TestPlan.test_create_update_unchanged_and_errors`, `test_namespace_created_by_manifest`,
`test_unknown_kind`; `TestWorkloadApi.test_apply_dry_run_then_apply`,
`test_list_get_and_history`, `test_scale_restart_delete`,
`test_secrets_redacted_and_reveal_audited`, `test_cronjob_trigger_and_suspend`,
`test_logs`, `test_input_validation`, `test_terminal_rejects_foreign_origin`,
`test_security_resource_inspection_is_scoped_and_read_only`; and
`TestSummaries.test_edit_cleaning_and_redaction` / `TestTerminalFraming`.
These are inspected anchors, not evidence that new requirements already pass.
Reuse [identity tests](../backend/tests/test_identity.py), CRD policy tests and
[frontend navigation](../frontend/tests/navigation.test.ts) /
[inventory state](../frontend/tests/inventory-state.test.ts) tests where relevant.

## Required resource/action contract

All ten kinds require namespace-scoped list/detail, status, events and reviewed
YAML import/edit/export subject to authorization and sensitive-value policy.
“Edit” means supported mutable fields only. API acceptance is separate from
controller convergence. No action silently deletes/recreates an immutable object.

| Kind / API | Guided create and edit requirement | Required additional actions / boundaries |
|---|---|---|
| Pod / v1 | Create standalone Pod; edit mutable fields the served API allows; immutable template changes use owner/YAML explanation | Confirmed delete; container logs and terminal. Owned Pods link to controller; direct edits/deletes explain reconciliation. No invented Pod restart/scale API. |
| Deployment / apps/v1 | Shared pod template, replicas, RollingUpdate/Recreate and optional Service | Scale, restart, rollout status/history and rollback to an existing revision; surface HPA ownership |
| ReplicaSet / apps/v1 | Standalone create, replicas and pod template | Scale and delete; Deployment-owned instances link to owner and require explicit acknowledgement for direct mutations |
| StatefulSet / apps/v1 | Shared template, replicas, serviceName, pod management policy, update strategy and existing PVC/claim templates | Scale, restart, delete; service identity/PVC retention and immutable changes explicit |
| DaemonSet / apps/v1 | Shared template, node targeting, RollingUpdate/OnDelete settings | Restart and delete; no replica scaling |
| Job / batch/v1 | Shared template, Never/OnFailure restart, completions, parallelism, backoff limit, active deadline and TTL | Observe completion/failure; delete; existing immutable template changes refused, create-new remains explicit |
| CronJob / batch/v1 | Job template, schedule, supported timeZone, suspend, concurrency policy, starting deadline and success/failure history limits | Trigger-now, suspend/resume, delete; edits affect future runs, not existing Jobs |
| Service / v1 | ClusterIP (including headless), NodePort, LoadBalancer; selectors, named ports, numeric/named targetPort and protocol | Delete; preserve allocated values on edit. ExternalName is explicit YAML-only advanced behavior; endpoint observation, no infrastructure provisioning |
| ConfigMap / v1 | data, base64 binaryData, labels/annotations, immutable flag; explicit add/change/remove | Delete; immutable data update refused; unknown fields preserved |
| Secret / v1 | Opaque, kubernetes.io/dockerconfigjson and kubernetes.io/tls; data/stringData input, labels/annotations and immutable flag | Audited authorized reveal, confirmed delete. Other types YAML-only under policy; no auto-certificate issuance or credential checking |

### Common form fields and edit semantics

Required pod-template inputs are multiple regular containers (add/remove/reorder),
name/image/pull policy, command/args, named ports/protocols, env literals and
ConfigMap/Secret key references (including optional), envFrom references,
CPU/memory requests/limits, HTTP/TCP/exec startup/readiness/liveness probes with
common timing fields, volume mounts, and emptyDir/existing PVC/ConfigMap/Secret
volumes. Include imagePullSecrets, serviceAccountName, nodeSelector, tolerations
and the existing spread-across-nodes setting. Pod restart policy is kind-correct.

Top-level and template labels/annotations and selector matchLabels are editable;
create validates selector/template consistency. Selector expressions, init and
ephemeral container editing, security contexts, arbitrary affinity/spread rules,
projected/CSI/hostPath volumes and uncommon probe/resource fields are advanced
YAML-only for this closure. Existing such fields survive a supported form edit.
Standalone Pod init-container logs are still required below. Service defaults and
allocated values are distinguished from user-owned input. Secret TLS inputs use
structural validation; accepting them does not certify trust or expiry.

A form must either preserve unrepresented fields while changing only declared
fields, or refuse the lossy conversion with a usable YAML path. Common required
fields cannot be relabelled advanced merely to avoid implementing them. Immutable
fields are locked/explained for edit. Controller-owned status and server-managed
metadata are not sent as desired state; finalizers/owners/unknown spec fields are
preserved unless an authorized explicit change requests otherwise.

## Shared authorization, review and data contract

- Application membership/project scope and permissions are checked server-side,
  followed by the registered Kubernetes credential's RBAC and admission policy.
  Discovery verbs are capability hints, never grants. A scoped Command Center
  grant is not workload API authority; namespace selections alone confer none.
- Existing role contract: admins/operators with project access can read/write;
  viewers can read but cannot mutate, reveal or exec; members without cluster
  permission cannot read clusters. Reveal requires `secrets.reveal`; exec requires
  `terminal.exec`. Preserve existing tenant/reserved/CRD restrictions across paths.
- Dry run produces no durable target mutation. Browser preview invalidation is
  distinct from a server-bound review. Reviews granting execution authority bind
  actor, organization/project, cluster, exact intent, namespace, target UID/version
  and expiry (at most five minutes); changes require a fresh review. New APIs must
  not describe a client-supplied “reviewed” flag as proof of approval.
- SSA default must surface field conflicts without forcing takeover. Any supported
  force-ownership override requires separate explicit reviewed consent and audit.
  Step 3 must document compatibility for today's `force=true` path. Delete uses UID
  preconditions; updates use version/identity or equivalent stale-target guards.
  Destructive confirmation names the target; bulk outcomes name each object.
- Snapshots are labelled with observation time and coverage; retained failed-refresh
  data is last-known, not live. No new exhaustive object cache is implied. Discovery
  cache contains capability metadata, never authority or revealed object values.
  Status/allocated fields/controller ownership are distinguished from desired input.
- Secret entries/reveals are transient and masked by default; no local/session
  storage, URL, ordinary log/audit/error value payload or default export. Redacted
  previews cannot replace actual values; unchanged keys survive without revealing
  them. Unknown custom resource payloads may also be sensitive: reuse CRD policies,
  do not assume only Secret kind needs protection. Application logs/terminal output
  are potentially sensitive user content and are not promised secret-free.

## Explorer and schema closure contract

Catalog all served top-level resource descriptors within explicit limits, including
nonstandard plurals, versions, namespace/cluster scope, verbs and schema availability.
Show preferred version and explicit selected version. A registered kind lookup is
not sufficient. Subresources may be identified as unsupported metadata but cannot
be addressed through a general path/proxy input.

Dynamic mutation eligibility is explicit and fail-closed: the ten core kinds use
their shared policies; existing CRD instances use their guarded service/policies;
other built-ins/custom types remain inspect-only until classified by the existing
policy layer. Sensitive/security and controller-managed inspect-only restrictions
remain. CRD definitions/conversion/storage migration stay in their dedicated flows.
Unsupported reads are also denied with a reason when values cannot be exposed safely.
For eligible resources require create, mutable edit, merge-patch and confirmed
delete, restricted by discovered verbs and schema/admission. No general JSON Patch,
status/scale/exec/proxy subresource access or arbitrary URL forwarding is added.

Generated forms support structural object properties/required fields, strings,
booleans, integers/numbers, enums, nested objects, primitive/object arrays and typed
additionalProperties maps. Nullable/optional/absent differ. Validate constraints
represented by the supported schema; server dry run remains authoritative. Do not
invent defaults. Recursive/unresolved references, unions/combinators, conditional
schemas, preserve-unknown subtrees, embedded resources, special Kubernetes list/map
merge semantics and unhandled validation extensions are explicit YAML fallback
boundaries. Preserve fields already present; do not partially generate a form that
silently erases an unsupported subtree. Schema examples/defaults may contain values
and must not bypass sensitive policy. Missing schema remains usable via approved
YAML where eligible, never a falsely validated generated form.

New explorer acceptance ceilings (requirements, **not measured current behavior**):

| Boundary | Required ceiling / behavior |
|---|---|
| Catalog | 1,024 descriptors; 64 remote discovery/schema requests per refresh; four concurrent requests; ten-second total deadline; 8 MiB aggregate remote bytes |
| Catalog cache | Capability metadata max age 60 seconds; refresh and credential/context change invalidate; stale fallback explicitly labelled, never cached authorization |
| Object enumeration | 500 objects/page, 2,000 objects per logical list, 8 MiB aggregate bytes and ten-second total deadline; explicit continuation/truncation and partial counts |
| Detail/schema | 2 MiB per object/schema response and bounded parser nesting (64 levels); oversized/recursive input rejected or clearly unsupported |
| Mutations | Manifest input retains current 2,000,000-character ceiling with an additional 2 MiB UTF-8 byte ceiling; max 50 documents; reject before execution if exceeded |
| Review | Five-minute maximum lifetime; no reuse across actor/context/text/target changes; sensitive held content encrypted if persistence is necessary |
| Streams | Existing snapshot maximum 2 MiB / 10,000 tail lines; follow tail max 5,000 and 15-minute maximum session; UI buffer max 2 MiB; terminal max 15 minutes; reconnect is explicit |

These are upper bounds, not a requirement to fetch the maximum on every call.
Test limits with fakes and clocks. Document changes to these ceilings explicitly in
Step 9/12 rather than silently weakening the acceptance contract. Interrupted or
partial sources never look like a successful empty inventory.

## Measurable acceptance checklist

Each group contains four criteria: **56 criteria total**. Steps 2–14 verified **all 56**
(P2-01–P2-14). The [closure record](phase-2-closure.md) reconciles them.
The matrix above assigns implementation ownership; Step 12 supplies automated
mapping and Step 13 supplies live evidence where the gate below requires it.

### P2-01 Core resource workspaces — Step 2

- [x] **01a:** All ten kinds show correct identity, owner, relevant desired/current status and namespace/name filters; returned counts disclose coverage.
- [x] **01b:** Loading, empty, forbidden, unavailable, partial and last-known refresh states are distinct; independent readable sources remain usable.
- [x] **01c:** Direct links, reload/back/forward, owner/search navigation and context switches retain intended UID/cluster/namespace; obsolete reads cannot overwrite the new context.
- [x] **01d:** Missing/recreated objects invalidate old details/actions; keyboard and mobile/desktop paths expose essential controls and role-appropriate actions.

### P2-02 YAML and mutations — Step 3

- [x] **02a:** Invalid syntax/schema/admission and immutable changes produce actionable, value-safe errors; dry run does not persist objects; preview changes invalidate approval.
- [x] **02b:** Backend authorization/review guarantees match the documented contract; tampered, expired, cross-actor/context or stale-identity requests fail without target mutation.
- [x] **02c:** Conflict/default-force policy, preservation of fields/owners/finalizers and UID/version guards work across YAML/form/explorer paths; explicit override is audited.
- [x] **02d:** Multi-document create/update/unchanged/failure outcomes are per-object and truthful about partial execution; limits, redacted diff/export and value-free audits hold.

### P2-03 Shared container forms — Step 4

- [x] **03a:** Pod/Deployment/standalone ReplicaSet generate valid manifests for every required common field, including two regular containers and reference-based configuration.
- [x] **03b:** Create/edit validations enforce kind-specific policies and selectors; existing Deployment strategy, replicas and optional Service still work.
- [x] **03c:** Unrepresented/init-container/advanced fields survive edits or conversion is refused explicitly; immutable changes never trigger hidden replacement.
- [x] **03d:** Owned Pods/ReplicaSets retain owner navigation and acknowledgement; accepted desired state and observed rollout remain distinguishable.

### P2-04 StatefulSets and DaemonSets — Step 5

- [x] **04a:** StatefulSet form covers its declared identity/template/replica/update/PVC fields, including headless Service prerequisites and invalid immutable edits.
- [x] **04b:** DaemonSet form covers node targeting/update behavior; no misleading replica control; template changes preserve scheduling fields.
- [x] **04c:** Readiness and rollout reflect observed controller state; missing storage/service prerequisites and OnDelete behavior have actionable explanations.
- [x] **04d:** With a real bound disposable PVC, data survives the supported StatefulSet Pod recreation; controller deletion/retention behavior is recorded without a backup or universal CSI claim. *(Verified live in Step 13 on a claim bound to a disposable hostPath PersistentVolume — not CSI or dynamic provisioning evidence. Step 5 added the retention UI and fixture/unit evidence.)*

### P2-05 Batch workloads — Step 6

- [x] **05a:** Job/CronJob forms generate all required common/batch fields; invalid schedules, policies and unsupported timeZone fail clearly.
- [x] **05b:** Trigger-now returns the created Job identity/owner; suspend/resume affects future scheduling and cannot imply an existing Job was stopped.
- [x] **05c:** Running, succeeded, failed, retry/deadline and delayed observation states are tested; API success alone is not Job success.
- [x] **05d:** Existing Job template immutability, CronJob future-template edits and confirmed cleanup preserve unrelated runs/resources.

### P2-06 Services — Step 7

- [x] **06a:** Standalone and Deployment-attached creation share the declared Service builder, selectors, named/numeric ports/protocols and supported types/headless behavior.
- [x] **06b:** Editing preserves allocated fields; invalid type/port/immutable transitions surface API conflicts without hidden recreation.
- [x] **06c:** Endpoints and assigned/pending addresses are observed independently of submission; missing LoadBalancer infrastructure is explained without installation.
- [x] **06d:** Live selected-Pod connectivity is checked in the disposable fixture; no-endpoint/mismatched selector and ExternalName YAML-only states are demonstrated with controlled fixtures where appropriate. *(Verified live in Step 13: both selected Pods answered through the Service; the mismatched-selector Service had no endpoints and failed; ExternalName stayed YAML-only. Step 7 added unit and fixture evidence for the other states.)*

### P2-07 Configuration and Secrets — Step 8

- [x] **07a:** ConfigMap data/binaryData and common Secret types meet field/type/key/size/encoding validation; immutable updates fail clearly.
- [x] **07b:** Leave-unchanged, replace and delete are explicit per key; masked/withheld keys survive edits and redaction markers can never be applied as values.
- [x] **07c:** Reveal requires permission and value-free audit; sensitive inputs/diffs/reviews/errors/exports respect the shared data contract, including browser persistence checks.
- [x] **07d:** Form/YAML round trips preserve unrelated keys/fields; disposable consumers observe intended configuration without recording real credentials. *(Step 8 covers the lossless round trips; Step 13 verified live that a consumer Pod saw form edits to a ConfigMap and a Secret, with synthetic values recorded only as hashes.)*

### P2-08 Explorer backend — Step 9

- [x] **08a:** Served groups/versions/plurals/scope/verbs/schema coverage are discovered beyond the fixed registry; removed versions and partial/denied discovery are explicit.
- [x] **08b:** List/detail and eligible create/edit/merge-patch/delete validate discovered paths, identifiers and scope; no arbitrary URL/subresource proxy exists.
- [x] **08c:** Real API tests reject cross-tenant/project, viewer writes, reserved resources, inspect-only mutations and sensitive reveal/CRD policy bypasses.
- [x] **08d:** Cache age/invalidation, deadlines, request/object/byte/concurrency limits and truncation meet the ceilings above under slow, oversized and failing sources.

### P2-09 Explorer UI and schemas — Step 10

- [x] **09a:** Group/version/resource/scope choices retain identity/history, partial catalog selections and correct empty/denied/unsupported states across context switches.
- [x] **09b:** Every declared schema construct generates valid controls/manifests, including nested arrays/maps, required/nullable/optional values and constraints without invented defaults.
- [x] **09c:** Unsupported/missing/recursive schema uses explicit reviewed YAML fallback; unknown fields and sensitive content remain protected during conversion.
- [x] **09d:** A built-in outside the dedicated registry is discovered/inspected, and an eligible served sample CRD instance is created/edited/patched/deleted with existing CRD protections. *(Verified live on December 14, 2026 with inert Calico NetworkSets in the driver's owned namespace, through the API and the browser form.)*

### P2-10 Controller actions — Step 11

- [x] **10a:** Scale/restart/Deployment history/rollback target current identity and supported revisions; actual generation/rollout progress is shown separately from request success.
- [x] **10b:** HPA/owner conflicts are visible; no forced takeover or misleading replica control for unsupported kinds.
- [x] **10c:** Trigger/suspend and controller mutations follow common authorization, confirmation, review and audit rules from every entry point.
- [x] **10d:** Controlled failing rollout, stale target, denied action and retry cases preserve truthful outcomes without duplicate unintended work. A Kubernetes rejection at apply, such as an out-of-range node port that passed its dry run (Step 7 live finding), shows the failing field and reason without submitted values. *(Reproduced from the recorded Kubernetes Status format with fixtures; not re-run against a live cluster in Step 11.)*

### P2-11 Logs — Step 11

- [x] **11a:** Current/previous and regular/init-container choices read the intended Pod/container; absent previous logs differ from denied or unavailable logs.
- [x] **11b:** Snapshot tail/timestamps and follow behave as declared; unsupported combinations are explicit and do not silently select another container.
- [x] **11c:** Output/session limits hold; tab/target/context changes and disconnect close upstream streams and bound browser memory.
- [x] **11d:** Viewer reads and denied/reserved/expired-session cases are tested; arbitrary application log contents are never certified secret-free.

### P2-12 Events — Steps 2/11

- [x] **12a:** Events refer to the current object's UID/namespace, not a different incarnation sharing its name.
- [x] **12b:** Time, type, reason, message and repetition/source information reflect returned events; unsupported fields are absent rather than fabricated.
- [x] **12c:** Empty, unreadable, failed and truncated event sources are distinct without hiding readable object details.
- [x] **12d:** Refresh/context changes clear obsolete event responses; tenant/reserved-resource authorization matches the object path.

### P2-13 Pod terminal — Step 11

- [x] **13a:** API/WebSocket identity and permission checks reject viewers, inaccessible projects, reserved runtimes and foreign origins before exposing a session.
- [x] **13b:** Selected regular container, input/output framing, resize, exit and unavailable shell/container failures work with explicit states.
- [x] **13c:** Disconnect, context/target change, expiry and maximum duration close the upstream exec; reconnect requires deliberate action and fresh checks.
- [x] **13d:** Audits record identity/outcome without credentials or terminal contents; client transport cannot reveal the cluster kubeconfig/token.

### P2-14 Qualification and closure — Steps 12–14

- [x] **14a:** Automated acceptance maps all 56 IDs to named tests and gaps; backend API authorization is tested with real principals, not only mocked UI hiding.
- [x] **14b:** Reproducible browser journeys cover authorized admin/operator and denied viewer mutations, form/review/explorer flows, context/history and stream cleanup.
- [x] **14c:** Isolated live validation records prerequisites, owned fixtures, outcomes, UID-safe cleanup and postflight state; blocked required gates stay open. *(Step 13; see its evidence section.)*
- [x] **14d:** Closure reconciles plan/README/loose ends/AGENTS, supported fields/actions/schema and evidence; no required item is silently deferred or described as production/HA qualification. *(Step 14: [closure record](phase-2-closure.md).)*

## Baseline checks and later execution gates

**Step 1 checks:** unique sequential criterion IDs; all original requirements mapped;
resource/action/common-field and explorer/schema policy enumerated; delivery/test
owners assigned; documentation links and diff formatting checked. These checks do
not require a running Docker/Fedora environment or expose `.env.test-services`.

**Step 12 automated baseline:** focused backend workload/apply/CRD/identity/inventory
regressions; frontend manifest/schema/navigation/state tests; changed-code lint,
type checking and frontend build when application changes warrant them. Add cases
for the gaps above before claiming pass. Use fake API stores, clocks, bounded
stream fixtures and real authenticated platform API requests; record exact commands,
versions, counts and limitations. Do not run the broad mutating OIDC harness merely
for inspection. A maintained browser acceptance runner must label fake vs real data.

**Step 13 prerequisites and gates:**

1. Confirm API/UI/worker/scheduler and Postgres/Redis/OIDC health; verify the Fedora
   control-plane and worker addresses, Ready state, CNI/DNS and VM headroom before
   reserving small CPU/memory-bounded test workloads. Do not infer availability from
   the earlier Phase 1 drill. Keep original workloads/access settings unchanged.
2. Record cluster UID/registration, exact image versions/digests, tool/server versions,
   inventory and existing Pod UIDs. Use an explicitly owned disposable namespace and
   fixture labels; acknowledge cluster-scoped sample CRD effects before live creation.
   Do not modify an existing user CRD or rely on name prefixes as ownership proof.
3. Use non-sensitive synthetic ConfigMap/Secret data and modest pinned images with
   a known shell/log emitter/web endpoint. A fake SMTP or external notification
   destination is unnecessary. No real credentials in artifacts/screenshots/audits.
4. A real bound disposable PVC is required for P2-04d; record provisioner, access mode,
   reclaim/retention behavior and postflight cleanup. If no safe storage is available,
   that gate stays blocked; emptyDir is not acceptable persistence evidence. No new
   CSI installer, storage migration, restore drill or physical host outage is implied.
5. Exercise create/read/edit/delete across ten kinds; Deployment rollout/rollback,
   supported scaling/restarts, CronJob manual run, Service reachability, configuration
   consumer, multi-container logs/events/terminal and generic custom-resource changes.
   Use bounded waits with actual ready/failed observations, not arbitrary long sleeps.
   External load-balancer success/timeZone/unsupported schemas may use clearly labelled
   fixture evidence; no cloud controller installation is required for this lab scope.
6. Scope faults to disposable fixtures. Capture safe preconditions and actual outcomes;
   UID-check deletion of every owned fixture, restore altered temporary settings and
   compare original Pod identities/node health. Report failed cleanup rather than
   broad deleting namespaces or persistent volumes. Keep backup schedules paused.

## Closure boundary and next authorized work

Steps 1–14 are complete, and **Phase 2 is closed** ([closure record](phase-2-closure.md)): the acceptance contract, four core-workspace criteria, four
shared-mutation criteria, four shared-container-form criteria, three StatefulSet/
DaemonSet criteria, four batch-workload criteria, three Service criteria, three
configuration/Secret criteria, four explorer-backend criteria, four explorer-UI
criteria, sixteen action/log/event/terminal criteria and two automated-acceptance criteria
(14a–14b) have mapped evidence below; the [automated acceptance map](phase-2-automated-acceptance.md)
names the tests for all 56. Step 13 verified P2-04d (real bound claim persistence, on a
hostPath PersistentVolume), P2-06d (live Service connectivity), P2-07d (live configuration
consumers) and P2-14c (isolated live validation); Step 14 verified P2-14d. No Phase 2 step
remains. **Begin no further work without Thomas's instruction.**

Phase 1 stays closed under its existing contract. Full OpenAPI/operator-specific
wizards, arbitrary auth plugins, new infrastructure/providers/controllers, writable
Command Center profiles, storage migration/Velero restore qualification, notifications,
physical HA certification and production release gates are separate. Independent
backup replication remains deferred and validated backup schedules remain paused.
Steps 4–14 and Step 8b were committed and pushed to branch `claude` on instruction; they are not merged.

## Step 2 completion evidence — December 8, 2026

Implemented P2-01a–01d against `53cb885`; see [behavior and test map](phase-2-workspaces.md).
Lists retain namespace/name filters, resource UID and detail tab in URLs; reload,
history, owner/related-resource links and cluster changes preserve/reset the right
identity. Fresh detail verification, first-read pinning for older links and keyed
dialog state hide obsolete/error targets and controls. Backend summaries include
UID/version/owners; independent related-source failures and truncation reach the UI.
Owned Pods follow UID references, including Deployment → ReplicaSet → Pod.

Evidence for **01a**: ten-kind same-name namespace/UID/version/owner API cases,
ownership regression and all-ten-kind browser reads. **01b**: backend partial/failed
auxiliary-source case and browser partial, empty, loading, denied, namespace failure
and explicitly last-known failed-refresh states. **01c**: workspace-state tests and
browser pinned owner navigation, tabs/history/reload, legacy first-read pinning,
replacement/missing targets, cancelled obsolete reads and cluster reset. **01d**:
real backend identity/tenant regressions plus fixture administrator/operator/viewer
controls, keyboard opening and narrow-viewport dialog access.

Validation passed: 90 combined workload/inventory/identity cases; 35 workload cases
after helper refinement; 53 inventory/Kubernetes cases after shared Pod UID changes
(overlapping runs, not additive unique totals); Ruff check/format; Mypy 220 source
files. Final Linux image checks passed frontend type checking, lint, 77 unit tests
across 14 files and production build. The final maintained browser runner passed
all three roles against the released `localhost:3000` image, including rapid typing
and empty/denied/loading cases. Earlier development-run timing failures and the
initial dropped-character defect were corrected; only the final clean run establishes
release acceptance.

Local UI is `kplatform-test-ui:phase2-step2`; idle API reloaded without configuration
changes. UI/API readiness and one process per role verified; worker/beat unchanged,
no active operations/Command Center sessions and backup schedules paused. Temporary
UI candidates/dev servers were stopped. No Fedora workload mutation/drill, access
grant, dependency or migration change is included; Step 13 owns live qualification.
The four Step 2 checks do not satisfy Step 3's server-side mutation preconditions or
reviews, or close the remaining event/action/stream criteria owned by Step 11.

## Step 3 completion evidence — December 8, 2026

[Mutation contract, compatibility and reproduction](phase-2-mutations.md) records
the delivered behavior. Public YAML execution now requires a five-minute encrypted
server review bound to actor/context, exact manifest/namespace/options, connection
and target identities; it cannot rely on a browser flag. Locked single-use receipts
prevent concurrent/replayed execution, including after partial/uncertain outcomes.
Defaults/admission/identity are rechecked; new write dispatch stops on expiry or
budget exhaustion. Create-only POST refuses raced-object adoption; existing SSA
updates carry UID/version and default force off. Force needs separate typed consent,
a fresh review and value-free audit. There is no automatic immutable replacement.

Direct actions retain authenticated audited calls rather than being falsely labelled
as approved dry runs. They require target preconditions, including observed HPA
identity/absence and typed policy-delete confirmation. JSON patch tests, metadata
preconditions and delete options close write-time identity races. Policy PUT retains
unrepresented fields and refuses foreign policy ownership. Full YAML preserves
unrepresented fields; owner/finalizer omission is retained, while explicit field
removal remains a visible declarative operation. Controller status/managedFields
are not user desired state. Unclassified/inspect-only resource writes stay blocked;
existing classified Gateway/network/storage capabilities remain available.

Evidence for **02a**: parser/byte/document/depth/cycle/duplicate limits; authoritative
nonpersisting dry run; safe immutable/admission paths; browser proposal invalidation.
**02b**: actual OIDC actor/project/org/viewer requests, tamper/expiry/connection/
category checks, concurrent claim and UID/version/create/update races. **02c**:
force conflict/consent/audit, metadata/status/unrepresented-field retention, owned
policy checks, common UI hooks and admission-identity protection. **02d**: typed
confirmation in API/UI, fresh input per reopening, encrypted payload/cleared receipt,
no value echoes/default Secret export/storage, partial/unknown/skipped results and
non-replayable requests. These are transport/fixture protocol cases, not a new live
Kubernetes mutation drill.

Validation observed: 196 combined backend regression cases, then 73 final workload/
review cases including 38 review cases (overlapping runs, not additive); Ruff check/
format; Mypy 222 source files. Linux image typecheck/lint, 81 frontend tests/15 files
and production build passed. Both maintained mutation and workspace browser runners
passed administrator/operator/viewer sessions against localhost:3000, with every API
request intercepted; writes affected only synthetic fixture memory.

Local UI is `kplatform-test-ui:phase2-step3`; API reloaded without configuration or
migration changes. UI/API/proxy readiness and one process per role verified, worker/
beat preserved, backup schedules paused. No live Fedora workload mutation/drill,
new access grant or independent backup replication. Temporary servers and the exact
stopped UI rollback container are removed after acceptance. The prior image remains
available. Production release gates and Step 11/13 qualification remain separate.

## Step 4 completion evidence — December 9, 2026

Implemented P2-03a–03d against `5cf571c` (committed on branch `claude`). The existing
Deployment form was extended in place rather than replaced:
[`deployment-form.tsx`](../frontend/features/workloads/deployment-form.tsx) is now the
shared Pod/Deployment/ReplicaSet form and
[`deployment-manifest.ts`](../frontend/features/workloads/deployment-manifest.ts) its pure
builder, parser, validator and immutable-field guard. New create routes are
`/workloads/pods/new` and `/workloads/replicasets/new` (permission `clusters.write`,
like `/workloads/deployments/new`); list headers offer **New pod**/**New ReplicaSet**.
Existing objects of the three kinds gain an **Edit form** tab in the detail dialog
for users who can write; viewers do not see it.

**Fields.** Multiple regular containers (add/remove/reorder) with name, image, pull
policy, command/args (one item per line), named ports/protocols, literal env and
ConfigMap/Secret key references (optional flag), envFrom ConfigMap/Secret with prefix,
CPU/memory requests/limits, HTTP/TCP/command startup/readiness/liveness probes with
delay/period/timeout/failure/success thresholds, per-container mounts (read-only,
sub-path) and emptyDir/ConfigMap/Secret/existing-PVC volumes. Pod-level image pull
secrets, service account, node selector, tolerations and the existing spread setting.
Object and pod-template labels/annotations and selector matchLabels are editable;
creation requires selector labels that the template also carries. Deployments keep
replicas, RollingUpdate (max surge/unavailable) or Recreate, and the optional Service
on create, now targeting named ports. Pods choose Always/OnFailure/Never; controller
templates keep Kubernetes' required Always policy.

**Lossless edits and immutability.** Edits parse the detail endpoint's cleaned object
and merge only declared fields onto it, keeping key order and every other field.
Unrepresented content — init/ephemeral containers, security contexts, affinity, other
spread constraints, selector expressions, field/resource env references, hostPath/
projected/other volumes, gRPC or other probe handlers, multi-line command/args or
metadata values, extra resource names and unknown keys of ports/mounts/probes — is
kept and listed in a "Kept unchanged" note; those rows are read-only (removable) in
the form. Name/namespace and controller selectors are locked on edit. The guard
refuses selector changes and every Pod spec change except container/init-container
images, active deadline, termination grace period and added tolerations, with an
"edit the owner or create a new object" message; nothing is deleted and recreated.
Both create and edit end in the unchanged Step 3 review/apply path; edits carry the
observed UID/resourceVersion and the form reloads from the new version after apply.

**Ownership and outcomes.** Controller-owned Pods and ReplicaSets keep owner links and
now require an explicit acknowledgement before scale, delete, YAML edit or form edit
in the detail dialog. This is a browser intent prompt; server authorization, UID/
version preconditions and admission are unchanged. Delete text names the owner (or
states that an unowned Pod is not recreated). After an accepted apply, the form says
Kubernetes accepted the desired state and that rollout/readiness are observed
separately on the object's detail view.

Evidence for **03a**: unit tests build a two-container Deployment/Pod/ReplicaSet with
every common field, ConfigMap/Secret key and envFrom references; backend regressions
create the same shapes of Pod, ReplicaSet and Deployment through the shared review/
apply API. **03b**: validator tests cover names, replicas, Pod restart policy, selector/
template consistency, strategy limits, ports and port names, probe ports/paths/
timings, mounts/volumes, references, tolerations and the Service port rule; Deployment
strategy/replicas/Service are tested in unit and browser runs. **03c**: a live-shaped
Deployment with server defaults and advanced fields round-trips byte-for-byte as an
object; declared changes, container reorder/add/remove and the Pod/selector immutable
guard are tested; the browser edits a Deployment-owned ReplicaSet and its reviewed
manifest keeps init containers, security context, owner references and selector.
**03d**: browser checks for owner link, disabled Scale/Delete before acknowledgement,
identity-bound review after it, viewer withholding, and the accepted-vs-observed
notice; a backend regression keeps owner references on an omitted-owner edit and
rejects a stale identity with 409.

Validation observed: 77 backend workload/review cases (including 4 new), Ruff check/
format; host frontend typecheck, lint and 88 Vitest cases across 15 files (10 workload
builder/parser cases). The Linux check image passed typecheck, lint, 88 tests and the
production build. A temporary candidate UI on `127.0.0.1:3001` passed the maintained
mutation runner, extended with Step 4 form journeys, for administrator/operator/
viewer, and the Step 2 workspace runner for all three roles; every API request was
intercepted and writes touched only synthetic fixture memory. The candidate was then
stopped. Mypy was not rerun because no backend application code changed.

**UI refresh, Help and regression (same day).** The guide source
`documentation/kube-platfrom.html` gained the Step 4 form guidance (capability map and
a "Guided Pod, Deployment and ReplicaSet forms" section); the PDF was re-rendered from
it with the same Chromium build as a tagged PDF with outline, and
`scripts/generate-help-guide.py` regenerated `guide.json` and the served PDF (23
topics, 78 sections). The local test UI was replaced with `kplatform-test-ui:phase2-step4`
(same port/memory/restart settings); its build passed typecheck, lint, 88 tests and
the production build. API readiness through the UI proxy reported database (head
`0023`), Redis, one worker and the secret store healthy. Against `localhost:3000`
the Phase 1 UI suite (real OIDC sign-in, browser writes blocked), the Phase 2 workspace
and mutation/form runners passed for administrator/operator/viewer, and a fixture
Help check found the new section by search for administrator and viewer. The full
backend suite against `kplatform_test` gave 1,485 passed and 1 failed; Ruff check,
Ruff format (293 files) and Mypy (222 files) were clean. The one failure,
`test_command_center.py::test_bounded_transport_deadline_closes_slow_response`,
predates Step 4: commit `ece426e` added `KubeClient._connect_timeout`, and the test's
hand-built client never sets it. It failed the same way when run alone, and neither file
changed in Step 4. A follow-up commit set the attribute in the test fixture; all 54
Command Center tests then passed. Live-drill scripts
(`check-command-*`) and the mutating OIDC harness were deliberately not run.

API, worker/beat and backup schedules were untouched. No live Fedora workload mutation/
drill, access grant, dependency or migration change is included; Step 13 owns live
qualification. Step 11 still owns controller action/HPA convergence feedback beyond
these notices.

## Step 5 completion evidence — December 9, 2026

Implemented P2-04a–04c on branch `claude` (committed and pushed on instruction). The shared form
from Step 4 was extended in place rather than duplicated: new create routes are
`/workloads/statefulsets/new` and `/workloads/daemonsets/new` (permission
`clusters.write`); list headers offer **New StatefulSet**/**New DaemonSet**, and existing
objects of both kinds gain the **Edit form** tab for users who can write.

**StatefulSet fields.** Everything from the shared pod template, plus replicas, the
governing Service name (defaulting to the object name), optional creation of that
Service as headless (`clusterIP: None`, selecting the selector labels, carrying named
container ports) applied *before* the StatefulSet, OrderedReady/Parallel Pod
management, RollingUpdate with partition or OnDelete, minimum ready seconds, volume
claim templates (name, size, access mode, StorageClass chosen from the installed list
with the default marked) mountable by name, and PVC retention on delete/scale-down.
Names are limited to 52 characters so Pod names and revision labels stay within 63.
Defaults the server would add (`podManagementPolicy`, `updateStrategy.type`) are written
only when chosen or already present, so unchanged edits produce no diff.

**DaemonSet fields.** No replica control (the form says one Pod per eligible node),
RollingUpdate max unavailable/max surge or OnDelete, minimum ready seconds, and no
spread constraint. A scheduling preview lists nodes admitted by the node selector and
NoSchedule/NoExecute taints, including the tolerations the DaemonSet controller adds;
it states that affinity, resources and admission are not evaluated.

**Immutability.** The StatefulSet guard allows only the fields the API server accepts
on update (`replicas`, `ordinals`, `template`, `updateStrategy`, `revisionHistoryLimit`,
`persistentVolumeClaimRetentionPolicy`, `minReadySeconds`); service identity, Pod
management and volume claim templates are locked in the form, and any change is
refused with "create a new StatefulSet (existing claims and data are not migrated)".
DaemonSet selectors are refused like other controllers'. Unrepresented StatefulSet/
DaemonSet spec fields and advanced claim templates are listed as kept unchanged.

**Observed state (backend).** StatefulSet rollout now waits for the controller to
observe the new generation, reports OnDelete and a held partition as `waiting` (with
the number of Pods on the current template), and otherwise reports updated/ready
progress. DaemonSet rollout adds the generation check, `waiting` for zero eligible
nodes and OnDelete, and misscheduled-Pod counts. Detail responses for both kinds now
carry `rollout`; StatefulSet detail adds `stateful`: governing Service state (headless,
not headless, selector mismatch, missing, unspecified, unavailable), each claim
template with StorageClass state (present, missing, default, no default, unknown),
claims matched by `<template>-<name>-<ordinal>` with phase/capacity/class and whether
the ordinal is beyond current replicas, and the retention policy. Service, claims and
StorageClasses are separate coverage sources, so one denied read does not hide the
others. The list endpoints, Deployment rollout and workflow rollout waits are unchanged.

**Lifecycle wording (UI).** The StatefulSet detail's *Identity and storage* panel
explains each Service/class/claim problem with its fix, warns that non-Bound claims
keep Pods Pending (StorageClass, provisioner, binding mode), and states retention:
claims follow their ordinal across restarts and recreation; scale-down and delete keep
or remove them per policy; a deleted claim's volume follows its reclaim policy; and no
restart, recreation or deletion backs up or restores data. Restart says OnDelete
replaces no Pod; Scale says scale-down removes the highest ordinals and what happens
to their claims; Delete says whether claims are retained. The new `waiting` rollout
state has its own badge.

Evidence for **04a**: unit tests build a StatefulSet with a headless Service first,
claim templates mounted by name, partition, retention and OnDelete/Parallel; validate
name length, Service name, strategy, partition, sizes, classes and name clashes;
round-trip a live-shaped StatefulSet with server defaults exactly; and refuse claim
template, Service and Pod-management edits while allowing replicas/partition/retention.
Backend regressions create a guided StatefulSet (and its headless Service in one
two-document review) through the shared review/apply path. The browser creates one
with a claim template and OnDelete and edits an existing one with an identity-bound
review that keeps claim templates and security context. **04b**: unit tests build a
DaemonSet without replicas or spread constraint, validate its update limits, edit a
live DaemonSet keeping host network, priority class, node selector, affinity and
tolerations, switch it to OnDelete and refuse selector changes; the eligibility preview
is unit tested; the browser checks the absent replica field and the node preview.
**04c**: backend tests cover every StatefulSet/DaemonSet rollout state, the
Service/class/claim prerequisite states, claim matching that excludes another
StatefulSet's claims, and independent partial reads; the browser checks the `waiting`
badge, missing-Service, missing-StorageClass and Pending-claim explanations, the
retained ordinal beyond replicas, and the OnDelete restart and retention delete text.
**04d is not claimed**: it needs a real bound disposable PVC under the Step 13 gate.

Validation observed:
- **Backend:** the full suite against `kplatform_test` gave 1,493 passed, 0 failed
  (2 warnings: the existing Starlette deprecation notice and a paramiko SSH thread EOF
  in SSH tests). Ruff check, Ruff format (293 files) and Mypy (222 files) were clean.
  Targeted runs: 84 workload/review cases, including 7 new (rollout states, two
  prerequisite tests, DaemonSet detail, two guided kinds added to the shared-review
  test, and a two-document StatefulSet-with-Service review).
- **Frontend:** typecheck, lint and 93 Vitest cases across 15 files, 15 of them
  workload builder/parser cases with 5 new. The Linux check image
  `kplatform-test-ui:phase2-step5` passed typecheck, lint, the 93 tests and the
  production build, which includes both new routes.
- **Browser, temporary candidate on `127.0.0.1:3001`:** the maintained
  mutation/form runner, extended with the Step 5 journeys, and the Step 2 workspace
  runner passed for administrator/operator/viewer. Every API request was intercepted,
  and writes touched only synthetic fixture memory. The candidate was then removed.

**UI refresh, Help and regression (same day).** The guide source gained a
"StatefulSets and DaemonSets" section, and its capability-map and workload text were
updated. The PDF was re-rendered as a tagged PDF with outline, and
`scripts/generate-help-guide.py` regenerated `guide.json` and the served PDF (23
topics, 79 sections). After the backend suite passed, the local test UI was replaced
with `kplatform-test-ui:phase2-step5` (same port, memory and restart settings). The
previous container was stopped as `kplatform-test-ui-rollback-step4`, and its image
remains available. API readiness through the UI proxy reported the database (head
`0023`), Redis, one worker and the secret store healthy. Against `localhost:3000`:
- the Phase 1 UI suite passed for all three roles (real OIDC sign-in with existing
  test accounts, synthetic resource responses, browser writes blocked);
- a fixture Help check found the new section by search for administrator and viewer;
- the served PDF matched the repository copy.

Live-drill scripts and the mutating OIDC harness were deliberately not run.

API, worker/beat and backup schedules were untouched. No live Fedora workload mutation/
drill, access grant, dependency or migration change is included. P2-04d and the real
StatefulSet Pod-recreation evidence belong to Step 13.

## Step 6 completion evidence — December 9, 2026

Implemented P2-05a–05d on branch `claude` (committed and pushed on instruction). The shared form was extended
in place: new create routes are `/workloads/jobs/new` and `/workloads/cronjobs/new`
(permission `clusters.write`); list headers offer **New Job**/**New CronJob**, and
existing objects of both kinds gain the **Edit form** tab for users who can write.

**Job fields.** The shared Pod template with restart policy Never (default) or
OnFailure (Always is refused), completions, parallelism, NonIndexed/Indexed completion
(Indexed needs completions), retry limit (`backoffLimit`), active deadline and TTL after
finished, with text that a run succeeds only when the stated completions succeed and
that TTL deletion removes the Job, its Pods and their logs. The controller-generated
selector is not asked for. **CronJob fields.** The same Job template under
`jobTemplate`, plus schedule, time zone, concurrency (Allow/Forbid/Replace), starting
deadline (with a warning below 10 s), successful/failed history limits and suspend;
the form says CronJob schedules are separate from platform workflow schedules. Defaults
the server adds (`completionMode`, `concurrencyPolicy`, `suspend`) are written only when
chosen or already present, so unchanged edits produce no diff.

**Schedule validation.** Five fields with ranges, non-zero steps, lists, month/day
names and `?` in the day fields, or one of the supported macros; unsupported macros
and `TZ=`/`CRON_TZ=` prefixes are refused with the failing field named. `timeZone` must
be an IANA name (not `Local`); it is refused below Kubernetes 1.25 when the cluster
version is known, and left to the strict server dry run when it is not, which the form
states.

**Immutability.** Job edits may change parallelism, active deadline, retry limit, TTL,
suspend and metadata; the selector, Pod template, completion mode, Pod failure/success
policies, per-index retry limit, `managedBy` and completions (except an elastic Indexed
Job keeping completions equal to parallelism) are refused with "create a new Job (to
change future scheduled runs, edit the CronJob)", never recreated. Every CronJob spec
field is mutable; the edit note says changes apply to runs created afterwards and
existing Jobs keep their template.

**Observed outcome (backend).** `summaries.job_outcome` derives `pending`, `running`
(including retry back-off and `FailureTarget`/`SuccessCriteriaMet` while Pods finish),
`succeeded`, `failed` (retry limit with failed count and `backoffLimit`, active
deadline, or the condition reason) and `suspended` from True conditions and counts. The
Jobs list row and Job detail carry `outcome`; CronJob rows add `concurrency`. Run now
copies the template's labels and annotations, adds `cronjob.kubernetes.io/instantiate:
manual`, and returns the created Job's name, namespace, UID and CronJob owner. Suspend
and resume return `active_jobs`, the runs that keep going.

**UI wording.** Applying a Job or CronJob says Kubernetes accepted it and that this is
not a successful run. The Job panel shows the outcome with its message, Pod counts,
retries used against the limit, deadline, start/finish/duration, automatic cleanup and
a hint while pending. The CronJob panel shows schedule, concurrency, last scheduled/
successful time, running Jobs and history, and states that suspending never stops a
running Job. Run now links to the created Job with its owner; the suspend toast names
any Jobs that continue. The CronJob Jobs tab shows each run's outcome badge. Delete
text says a Job's Pods and logs go but other runs stay, and that a CronJob's Jobs and
their Pods are garbage-collected.

Evidence for **05a**: unit tests build a Job and a CronJob with every batch field,
validate restart policy, integers, Indexed completions, schedules (valid ranges,
names, macros; invalid fields, zero steps, unknown macros, `TZ=` prefixes), time zones
and the version gate, and round-trip live-shaped objects exactly. Backend regressions
create a guided Job and CronJob through the shared review/apply path. The browser
creates both and checks the schedule and time-zone errors. **05b**: the backend test
checks Run now returns the Job identity and CronJob owner with copied annotations and a
`pending` outcome, and that suspend returns `active_jobs` and resume works; the browser
checks the linked Run now notice, the identity-bound request and the suspend toast
naming the continuing Job. **05c**: backend tests cover every outcome state, including
retry back-off, deadline, failure/success targets, suspension and an unstarted Job; the
browser checks the failed Job's retry-limit outcome and the CronJob Jobs-tab badges,
and the accepted-not-successful notice. **05d**: unit tests refuse Job template,
completions and completion-mode edits while allowing parallelism/deadline/TTL, allow
elastic Indexed completions, and allow every CronJob field; the backend test confirms a
confirmed delete of one run leaves the other; the browser checks the locked Job edit and
the delete wording. All Job/CronJob browser evidence uses fixtures; no real Job ran.

Validation observed:
- **Backend:** the full suite against `kplatform_test` gave 1,496 passed, 0 failed
  (1 warning: the existing Starlette deprecation notice), in 31m35s. Ruff check, Ruff
  format (293 files) and Mypy (222 files) were clean. Targeted runs: 87 workload/review
  cases, 3 of them new (outcome states and two guided kinds in the shared-review test),
  plus the extended trigger/suspend test.
- **Frontend:** typecheck, lint and 98 Vitest cases across 15 files, 5 of them new
  Job/CronJob cases. The Linux check image `kplatform-test-ui:phase2-step6` passed
  typecheck, lint, the 98 tests and the production build, which includes both new routes.
- **Browser, temporary candidate on `127.0.0.1:3001`:** the maintained mutation/form
  runner, extended with the Step 6 journeys, and the Step 2 workspace runner passed for
  administrator/operator/viewer (the viewer sees no create pages, edit form or Run
  now). Every API request was intercepted, and writes touched only synthetic fixture
  memory. The candidate was then removed.

**UI refresh, Help and regression (same day).** The guide source gained a "Jobs and
CronJobs" section, and its capability-map and workload text were updated. The PDF was
re-rendered as a tagged PDF with outline, and `scripts/generate-help-guide.py`
regenerated `guide.json` and the served PDF (23 topics, 80 sections). After the backend
suite passed, the local test UI was replaced with `kplatform-test-ui:phase2-step6`
(same port, memory and restart settings). The previous container was stopped as
`kplatform-test-ui-rollback-step5`, and its image remains available. API readiness
through the UI proxy reported the database (head `0023`), Redis, one worker and the
secret store healthy. Against `localhost:3000`:
- the Phase 1 UI suite passed for all three roles (real OIDC sign-in with existing
  test accounts, synthetic resource responses, browser writes blocked);
- a fixture Help check found the StatefulSet and the Jobs/CronJobs sections by search
  for administrator and viewer;
- the served PDF matched the repository copy.

Live-drill scripts and the mutating OIDC harness were deliberately not run.

API, worker/beat and backup schedules were untouched. No live Fedora workload mutation/
drill, access grant, dependency or migration change is included.

## Step 7 completion evidence — December 9, 2026

Implemented P2-06a–06c on branch `claude`, committed on instruction. A new create route,
`/networking/services/new` (permission `clusters.write`), and a **New Service** list header
button open the standalone form; existing Services gain the **Edit form** tab for users who
can write. P2-06d (live selected-Pod connectivity) is not claimed.

**One builder.** `buildServiceObject` in the shared manifest module builds every Service:
the standalone form, a Deployment's optional Service and a StatefulSet's governing headless
Service (`serviceFromWorkload` maps the workload's selector, labels and TCP/UDP container
ports onto the same input). Fields: name (DNS-1035, or a leading digit on Kubernetes 1.36+), namespace, type (ClusterIP, headless,
NodePort, LoadBalancer), selector, labels, annotations, ports (name, port, numeric or named
target port, TCP/UDP/SCTP, node port), session affinity, external and internal traffic
policy, load-balancer class and publish-not-ready addresses. Validation covers names, a
required selector on create, port names when there are several, unique names and
port/protocol pairs, target-port syntax, node-port numbers and the class format. A live
selector preview counts matching and ready Pods in the namespace, and node ports already
used by another Service are flagged before the dry run. ExternalName and selectorless
Services are YAML-only: the edit form says so instead of opening.

**Allocated fields and immutability.** Edits merge onto the cleaned live object: the cluster
IP(s), IP families and other unrepresented fields are listed as kept, and a blank node port
keeps the allocated one. Changing between ClusterIP, NodePort and LoadBalancer keeps the
cluster IP and removes node ports, health-check node port, traffic policy, class and
node-port allocation that the new type cannot carry. Switching to or from headless changes
`spec.clusterIP`, and changing a LoadBalancer's class is refused too; both are blocked with
"create a new Service instead (no hidden replacement)".

**Observed exposure (backend).** Service detail adds `exposure` from `summaries.service_exposure`:
Pods matched by the selector (listed with readiness; `manual` without a selector),
named target ports no selected Pod declares, EndpointSlice endpoints (ready, not ready,
terminating) and the address: cluster IP, node ports, an assigned LoadBalancer address,
`failed` from controller events, or `no_controller` when there is no address and no
controller events after 120 s (never concluded when events are unreadable). Pods and
EndpointSlices are separate coverage sources. Deployment, StatefulSet, DaemonSet and
ReplicaSet detail add `services`, the Services whose selector matches the Pod template.

**UI wording.** Applying a Service says acceptance does not show selected Pods, ready
endpoints, DNS or an external address. The **Endpoints and addresses** panel shows each
state with its explanation and links selected Pods; a LoadBalancer without an implementation
names cloud integrations and MetalLB, says the platform does not install one and lists the
working node ports. Workload details list the selecting Services, or offer **Create a
Service for these Pods**, which opens the form prefilled with the selector and named ports.

Evidence for **06a**: unit tests show the Deployment and StatefulSet companion Services equal
the standalone builder's output and build each type with named/numeric targets and
protocols; a backend regression creates a two-port NodePort Service through the shared
review; the browser creates a standalone Service and a Deployment-prefilled one through the
same review. **06b**: unit tests round-trip a live LoadBalancer Service exactly, keep the
allocated node port and cluster IP, drop type-specific fields on LoadBalancer→ClusterIP,
validate that switch, and refuse headless↔virtual IP and class changes; a backend
regression edits a Service to ClusterIP keeping its cluster IP and IP families; the browser
checks the kept-fields note, the locked class, the identity-bound edit review and the
refused headless switch. **06c**: backend tests cover every selection, endpoint and address
state, including unreadable reads, fresh vs. controller-less LoadBalancers, failure and
progress events, and API detail with selector-filtered Pods and EndpointSlices; the browser
checks the no-controller, no-endpoint and undeclared-target-port explanations. **06d is not
claimed**: no-endpoint, unready, undeclared-port and ExternalName YAML-only states are shown
with unit/fixture evidence only; live connectivity belongs to Step 13.

Validation observed:
- **Backend:** the full suite against `kplatform_test` gave 1,499 passed, 0 failed
  (1 warning: the existing Starlette deprecation notice), in 38m47s. Ruff check, Ruff
  format (293 files) and Mypy (222 files) were clean. New: the exposure-state unit test, the
  Service detail/attachment API test and the guided Service review test.
- **Frontend:** typecheck, lint and 104 Vitest cases across 15 files, 6 of them new Service
  cases. The first candidate's browser run found that switching a live LoadBalancer Service
  to ClusterIP left Review disabled, because validation still checked node ports and traffic
  policy that the builder drops; those checks were limited to NodePort/LoadBalancer, a unit
  test was added, and the image was rebuilt. The Linux check image
  `kplatform-test-ui:phase2-step7` then passed typecheck, lint, the 104 tests and the
  production build, which includes the new route.
- **Browser, temporary candidate on `127.0.0.1:3001`:** the maintained mutation/form runner,
  extended with the Step 7 journeys, and the Step 2 workspace runner passed for
  administrator/operator/viewer (the viewer sees no create page, edit form or prefilled
  create link). Every API request was intercepted, and writes touched only synthetic
  fixture memory. The candidate was then removed.

**UI refresh, Help and regression (same day).** The guide source gained a "Services: create,
edit and check endpoints" section, and its capability-map and workload text were updated.
The PDF was re-rendered as a tagged PDF with outline, and `scripts/generate-help-guide.py`
regenerated `guide.json` and the served PDF (23 topics, 81 sections). After the backend
suite passed, the local test UI was replaced with `kplatform-test-ui:phase2-step7` (same
port, memory and restart settings). The previous container was stopped as
`kplatform-test-ui-rollback-step6`, and its image remains available; the stopped Step 5
rollback container was removed (its image remains). API readiness through the UI proxy
reported the database, Redis, workers and the secret store healthy. Against `localhost:3000`:
- the Phase 1 UI suite's first run passed administrator and operator, but the viewer timed
  out after 5 s waiting for the replaced-object notice after a reload; an unchanged rerun
  passed all three roles (real OIDC sign-in with existing test accounts, synthetic resource
  responses, browser writes blocked);
- a fixture Help check found the StatefulSet, Jobs/CronJobs and Services sections by search
  for administrator and viewer;
- the served PDF matched the repository copy.

The maintained live-drill scripts and the mutating OIDC harness were not run.

**Local API restart (same day).** The local API process had been running since December 8,
older than the Steps 4–7 backend changes, so the refreshed UI was talking to an outdated
backend. With the platform idle (no active operations or open Command Center sessions,
backup schedules paused), the API alone was restarted with its usual command, settings and
log, under the user's standing approval. Its readiness was healthy. The Phase 1 UI suite and
the Help check then passed again against the matched backend. Worker and beat were not
restarted.

**Level 1 live dry run, Steps 2–7 (same day, authorized).** A private driver ran Phase 1-style
bounded checks against the Fedora `test-cluster` (Kubernetes v1.37.2, 2 Ready nodes,
17 active Pods). Nothing was applied: every write was a server dry run through the
platform's review endpoint.
- **Owned, scoped identity.** The driver created a labelled temporary Namespace and
  ServiceAccount, plus a read-only ClusterRole and a namespaced Role allowing
  get/list/create/patch on eight workload kinds, each with its binding. A 15-minute
  TokenRequest was held in memory and imported as a temporary platform registration.
  SelfSubjectAccessReviews confirmed that create and patch were allowed in the fixture
  namespace. They also confirmed that the following were refused: delete there, create in
  `default`, patch in `kube-system`, and reading Secrets.
- **Step 2 reads.** Lists and details for Pods (17), Deployments (7), ReplicaSets (24),
  DaemonSets (3), Services (7) and the empty StatefulSet, Job and CronJob kinds. Every detail
  matched its list row's UID.
- **Observed state.** `kube-dns` reported selection, endpoints and address as ready, ready
  (2 endpoints) and assigned, with complete Pod and EndpointSlice coverage. The ten live
  Deployments and DaemonSets reported rollout complete, and each Deployment listed the
  Services that select it. The browser showed the kube-dns endpoints panel and the coredns
  Services region.
- **Lossless round trip.** All 58 live workload and Service objects parsed into the forms and
  rebuilt unchanged, with no immutable-field change and none skipped.
- **Server dry runs.** The real form builders produced the following, and each passed the
  form and the server dry run as a create: a two-container Pod, a Deployment with a NodePort
  Service, a ReplicaSet, a StatefulSet with a headless Service and claim template, a
  DaemonSet, a Job, a CronJob with a time zone, and ClusterIP (named target), headless and
  LoadBalancer Services. Kubernetes refused a minute-61 schedule, an unknown time zone and
  a Job with `restartPolicy: Always`; the form also refuses the first and third. Two Service
  cases were accepted by the server:
  - **Node port 80.** The API server uses the default 30000–32767 range (a read-only check
    of its flags), but Kubernetes checks the range only when it allocates a port, so a dry
    run accepts it and only apply fails. The form's warning had said the dry run refuses it.
    It was corrected, along with the Help text, and the image was rebuilt as
    `kplatform-test-ui:phase2-step7b`.
  - **`1web`.** Kubernetes accepts Service names that start with a digit from 1.36, where
    `RelaxedServiceNameValidation` is on by default (alpha and off by default in 1.34–1.35).
    At the user's request, the form now follows the cluster's reported version. On 1.36 and
    later it allows a leading digit. On earlier versions, or when the version is unknown, it
    requires a leading letter. The same rule covers a Deployment's or StatefulSet's companion
    Service, and edits do not re-check an existing name.
- **Roles.** Operators could dry-run; viewers received 403.
- **Cleanup.** No object persisted in the fixture namespace. The driver removed the
  registration and deleted the owned objects with UID preconditions. The original
  connection was unchanged, 2 nodes were Ready, and the active Pod UID set equalled the
  baseline (17 healthy). A first attempt stopped in preflight before creating anything, on a
  driver import error. A second run passed everything except the two Service cases above.
  A rerun with documented expectations passed with no findings.

After the wording fix, frontend checks (typecheck, lint, 104 tests) and the
`phase2-step7b` Linux image passed. Both maintained browser runners passed for all three
roles on a temporary candidate, and the local UI was swapped to `phase2-step7b`.

The version-aware Service name rule followed. `serviceNameError` in the shared module is used by
`validateService` (on create) and by `validateWorkload` (for companion Services), and the form
passes the cluster's reported version. Frontend checks passed, now with 105 tests including
a version-matrix test. The `phase2-step7c` image passed as well. The mutation runner's
name assertion was updated to the new message, and both runners then passed for all three
roles on a temporary candidate. The local UI now runs `phase2-step7c`, with the previous
container stopped as `kplatform-test-ui-rollback-step7b`; the `rollback-step7a`
container was removed. The Help guide gained the name rule and was regenerated, the Help
check passed, and the served PDF matched the repository copy.

One rerun of the live driver stopped in preflight because the Fedora host was unreachable,
before creating anything. After the user brought the host back, the final rerun passed with
no findings on v1.37.2. The form and the server both accepted `1web`, and every other result
matched the run above: 58-object lossless round trip, the same creates and refusals, and
roles. Cleanup returned the cluster to baseline: 2 Ready nodes, the active Pod UID set
unchanged (17 healthy), and the original connection unchanged.

Worker, beat and backup schedules were untouched. No live Fedora workload was mutated, and
no persistent access grant, dependency or migration change is included. P2-06d belongs to
Step 13.

## Step 8 completion evidence — December 9, 2026

Implemented P2-07a–07c on branch `claude`, committed on instruction. New create routes,
`/configuration/configmaps/new` and `/configuration/secrets/new` (permission
`clusters.write`), and **New ConfigMap**/**New Secret** list header buttons open the forms.
Existing ConfigMaps and Secrets gain an **Edit form** tab for users who can write. P2-07d
(disposable consumers observing the configuration) is not claimed.

**ConfigMaps.** `config-manifest.ts` builds ConfigMaps from rows: UTF-8 text keys go in
`data`, and files that are not UTF-8 text go in `binaryData` as base64. Fields: name (DNS
subdomain), namespace, labels, annotations, immutable and data. Validation covers key
syntax (letters, digits, '-', '_', '.'; not '.' or '..'), unique keys (re-adding an
existing key points to Replace), base64 for binary values and the 1 MiB object limit.
Edits merge onto the cleaned live object, so annotations and unrepresented fields are kept.
Every existing key shows its value and needs **Keep unchanged**, **Replace value** or
**Delete key**. An immutable ConfigMap locks its data and flag and explains that a new
object is needed; labels and annotations stay editable. The Data tab now lists
`binaryData` keys with their sizes.

**Secrets.** Opaque, registry credentials and TLS are covered; other types say they are
edited in YAML. Registry fields (server, username, password or token, optional email)
build `.dockerconfigjson`, and TLS checks for PEM certificate and private-key blocks. The
form states that no registry login or certificate issuance is implied. Values are built
as base64 `data` (never `stringData`), and redaction placeholders (`<redacted>`, the masked
dots) are refused as values. A Secret's type is locked on edit.

**Editing without loading values (backend).** Form edits of an existing ConfigMap or
Secret use a **guarded replace** (`edit_mode: "replace"`): one PUT of the whole desired
object carrying the reviewed `resourceVersion`, so Kubernetes refuses it if anything changed
after the review. Workload forms keep server-side apply. Replace is accepted only for one
existing v1 ConfigMap or Secret with `expected_target` and without force. It was chosen
after the Level 1 live run (below) showed server-side apply cannot edit objects that `POST`
or `kubectl create` made. The apply review accepts `secret_keys` `{keep, remove}` only with
replace on one existing Secret. Every existing key must be kept, replaced (sent in `data`)
or removed. `merge_secret_keys` copies kept values from the live Secret into the sealed
desired object, so they never reach the browser or the response. `check_secret_plan`
refuses the review if the dry run would keep a removed key or admission changed a kept
value. Undecided keys, overlapping choices and vanished keys are refused, naming only safe
key names. The choices and edit mode are stored in the encrypted review and must match on
execute, and execute revalidates with the same method. Audit records the edit mode and the
kept and deleted counts only. A cluster credential needs the `update` verb on ConfigMaps and
Secrets for form edits. When Kubernetes denies a review request (401/403), the platform now
reports "Kubernetes denied this action" with a hint about the missing verb. It used to say
the outcome was unknown.

**Secret review (frontend).** The Secret form uses its own review panel. It shows a YAML
preview in which every value is replaced by `<hidden: N bytes>` or "kept unchanged on the
server", plus lists of kept and deleted keys. It submits the real values and choices, and
offers no editable YAML, export or download. The confirmation names deleted keys. Entered
values live only in component state: mutations keep no cache, nothing goes to local or
session storage, and the form clears its values once a create is applied.

**Validation (December 9–10, 2026):**
- **Backend:** after the guarded replace and the permission-error mapping, the full suite
  passed against the disposable `kplatform_test` database (1,506 passed, 34m17s). Ruff
  check, Ruff format (293 files) and Mypy (222 files) were clean. `test_workload_reviews.py`
  (55 tests) was rerun on the final file and passed. The Step 8 review tests cover:
  - keep/replace/delete through a single PUT with the reviewed resourceVersion, no values in
    the response, ciphertext or audit, and choices and edit mode bound to execute;
  - refusal of a target that changed after review;
  - refusal of undecided, overlapping and vanished keys, force, non-replace modes and kinds
    other than one existing Secret/ConfigMap, and redaction markers;
  - refusal of a deletion that Kubernetes would keep;
  - a Kubernetes 403 reported as a permission denial, not an unknown outcome;
  - ConfigMap edits by guarded replace, and a binary, immutable ConfigMap through the
    shared review.
  Existing tests continue to cover viewer reveal denial and the value-free reveal audit.
- **Frontend:** typecheck, lint and 110 Vitest cases (5 new ConfigMap/Secret cases covering
  build, lossless edit, validation, hidden preview, per-key choices, TLS and registry). The
  Linux check images `phase2-step8`, `phase2-step8b` and the final `phase2-step8c` each
  passed typecheck, lint, the 110 tests and the production build with both new routes.
- **Browser, temporary candidate on `127.0.0.1:3001`:** the mutation/form runner, extended
  with Step 8 journeys, passed for administrator/operator/viewer. The journeys cover:
  - a ConfigMap created with a text key and an uploaded binary file;
  - a lossless replace/delete edit bound to the target version;
  - the immutable lock;
  - a Secret create, checking: the placeholder refusal, a hidden preview without the
    value, no editor or export, real base64 sent, and the value absent from the page and
    from browser storage after apply;
  - TLS PEM validation and registry credentials;
  - an existing Secret edit whose review and execution carry `{keep: [password],
    remove: [old]}` and only the replaced value.
  The viewer sees no create pages, edit form or reveal button. The Step 2 workspace runner
  also passed for all three roles. The first candidate run failed only on an ambiguous
  runner selector, which was fixed. Every API request was intercepted, and writes touched
  only synthetic fixture memory.

**UI refresh, Help and regression (December 9–10, 2026).** The guide gained a "ConfigMaps and
Secrets: create and edit safely" section, which describes the guarded replace and the `update`
permission it needs, and the capability map was updated. The PDF was re-rendered, and
`scripts/generate-help-guide.py` regenerated `guide.json` and the served PDF (23 topics, 82
sections). The final image `kplatform-test-ui:phase2-step8c` passed on a temporary `:3001`
candidate: the Help check and the fixture runner for all three roles passed, and form edits
send `edit_mode: "replace"` with no take-ownership option. After the backend suite passed, the
local test UI was switched to `phase2-step8c` on December 10. The previous container was
stopped as `kplatform-test-ui-rollback-step8b`, and the older Step 7c/8 rollback containers
were removed (images remain). The local API was restarted with the platform idle (no active
operations or open sessions, schedules disabled) to run the final code, and its readiness
was healthy. Against `localhost:3000`, the Help check found the Step 5–8 sections for
administrator and viewer, the served PDF matched the repository copy, and the Phase 1 UI
suite passed all three roles.

**Level 1 live dry run (December 9–10, 2026; authorized).** The live driver ran against the
Fedora cluster (Kubernetes v1.37.2). It used a temporary namespace, a ServiceAccount
restricted to that namespace, and labelled synthetic fixtures. Every write was a server dry
run through the platform review.
- **First run: a real product issue.** Secrets and ConfigMaps created by `POST` or by
  `kubectl create` could not be edited through server-side apply. Changing their keys gave a
  field ownership conflict, and a deleted key stayed, even with force. The user chose the
  guarded replace (above).
- **Second run.** Every replace returned a misleading "request failed; inspect live state".
  The cause was the driver's Role, which lacked `update`. A PUT needs that verb, and
  server-side apply only needed `patch`. The client raises its own 401/403 error, and the
  review mapped it to an unknown outcome. Both are fixed: the Role grants `update` on
  ConfigMaps and Secrets only (scope asserts confirm no `update` on Deployments or outside
  the namespace), and the review reports a permission denial (new test).
- **Final run passed, with cleanup verified** (17 healthy pods, original connection
  unchanged, schedules paused):
  - Secrets created by apply, `POST` and `kubectl create`: keep `a`, replace `b`, delete
    `c` all produced a reviewed update that removes `c`. Keeping every key reported
    unchanged.
  - An undecided key was refused (422, naming `a`). A stale reviewed version was refused
    (409). A type change was refused as immutable (422).
  - ConfigMaps created by apply and by `POST`: a value was replaced and a binary key
    deleted. An immutable ConfigMap data change was refused (422).
  - Five form-built creates passed and four negatives were refused by form and server.
  - Secret values were absent from every list, detail and review response. The audited
    reveal worked and a viewer reveal was refused (403).
  - Fixtures were unchanged after the dry runs, and nothing persisted.

P2-07d (consumers observing configuration) still belongs to Step 13. Worker, beat and
backup schedules were untouched. No live Fedora mutation, access grant outside the
temporary namespace, dependency or migration change is included.

## Step 9 completion evidence — December 10, 2026

Implemented P2-08a–08d on branch `claude`, committed on instruction. The backend is
`backend/app/modules/kubernetes/explorer.py`, with routes under `/clusters/{id}/explorer`
(catalog, resources, resource, reveal, reviews, execute). The UI belongs to Step 10. No
migration: reviews use the existing encrypted `custom_resource_reviews` table with
category `explorer`.

**Catalog (08a).** Reads `/api`, `/apis`, each served group version, the CRD list and the
OpenAPI v3 index. Each descriptor records group, version, plural, kind, scope, verbs, short
names, preferred version, subresource names (information only), source (`api`, `crd`, or
`unverified` when CRDs cannot be read) and schema availability (`structural`, `none`,
`openapi_v3`, `unavailable`, `unknown`). Group versions that are forbidden, unavailable,
removed, too large, past the deadline or over the request limit are listed in `partial`.
They never look like an empty inventory. Invalid identifiers are counted, not trusted.

**Reads and paths (08b).** Group, version, resource, namespace and name are validated by
pattern and then against the discovered catalog. A subresource, a `/` in a name or an
unknown plural is refused, and there is no URL or proxy input. Scope is enforced: a
cluster-scoped type refuses a namespace, and a namespaced one needs it for item paths.
Lists are metadata-only (identity, conditions, label count, controller owner). Detail
shows the YAML only for kinds the workload registry already shows (never Secrets). Other
content needs the audited `/reveal` (`secrets.reveal`), and Secrets are refused there in
favour of the Secret reveal. A removed API returns 404 and invalidates the cache.

**Changes and policy (08b, 08c).**
- Actions: create, update (guarded replace with the reviewed resourceVersion), JSON merge
  patch (uid/resourceVersion preconditions) and delete (preconditions), limited to the
  verbs discovery advertises.
- Eligibility is fail-closed. Only the workload-apply writable set (through the same
  `reviews.parse` policy, not Secrets or Namespaces) and served, established CRD instances
  qualify. CRD instances use the same parser without the fixed-kind check, plus the CRD
  metadata rules and the definition stamp. CRD definitions, security resources and
  everything else are inspect-only, with a reason.
- Merge patches cannot touch `status`, server metadata or integration ownership markers.
  Controller-owned targets need an explicit acknowledgement (428 otherwise).
- Reviews are encrypted, last five minutes, and are bound to the author, cluster,
  connection, live discovery and target. Execution rechecks all of these plus the dry-run
  result, marks the attempt before writing, and returns the recorded result on repeat. An
  interrupted attempt must be reviewed again.
- Two existing error mappings in `reviews.request` were corrected because the explorer
  exposed them. A refusal by the reserved-runtime guard, which happens before any request,
  is now a 403, not "request failed; inspect live state". The Kubernetes 401/403 mapping
  from Step 8b also applies.

**Limits (08d).** Catalog: 1,024 descriptors, 64 requests, four concurrent, ten seconds
and 8 MiB per refresh (CRD list 4 MiB, other documents 2 MiB). The capability cache lasts
60 seconds, is keyed to the connection stamp and is invalidated by refresh, credential or
context change and removed APIs. Authorization runs on every request, and per-principal
policy is never cached. A stale fallback is labelled and kept at most ten minutes. Lists:
500 per page, 2,000 per logical list (continuations are bound to their list), 8 MiB and
ten seconds per page. Objects: 2 MiB and 64 levels. Manifests and patches: 2,000,000
characters and 2 MiB, one object. These match the acceptance ceilings unchanged.

**Validation (December 10, 2026):**
- **Backend:** the full suite passed against the disposable `kplatform_test` database
  (1,526 passed, 24m15s, after the dry-run delete fix), and Ruff check, Ruff format (296 files) and Mypy (224 files) were clean. The
  20 tests in `test_explorer.py` run through the real platform API (auth, DB, audit,
  encryption) against a fake cluster with injectable slow, oversized and failing sources.
  They cover:
  - catalog coverage beyond the registry, policy classes and partial sources;
  - cache age, refresh, credential-change invalidation and stale fallback;
  - request, byte, deadline and descriptor ceilings, discovery concurrency at most four,
    and unreadable CRD definitions;
  - list paging, continuation binding and the 2,000 ceiling;
  - path validation, the absence of a subresource proxy, and removed versions;
  - denied, oversized, too-deep and unreachable reads;
  - withheld detail content and audited reveal;
  - a CRD create/patch/update/delete through reviews, including status preservation,
    stale versions, idempotent results, and a delete review that leaves the object in
    place;
  - expiry, definition binding and retry refusal;
  - merge-patch refusals (status, finalizers, ownership markers, kind, non-objects);
  - refusals for inspect-only types, Secrets, CRD definitions, reserved runtimes and
    unserved versions;
  - workload apply policy parity and controller acknowledgement;
  - viewer read-only access, operator audited reveal, and sibling-project and
    foreign-organization isolation (404).
- **Level 1 live dry run (authorized, Kubernetes v1.37.2).** The existing driver ran
  Steps 2–8 again and added a Step 9 stage. It used the temporary namespace and
  ServiceAccount. For Step 9 the identity added read-only CRD definitions, leases and the
  OpenAPI index, plus verbs for one inert CRD type (Calico `NetworkSet`) in its own
  namespace only. Scope asserts confirm no NetworkSet rights in `default`, no
  GlobalNetworkSet or CRD writes, and no lease writes. One labelled NetworkSet fixture was
  created. `/execute` was never called; every change was a review with a server dry run.
  - **First run: a real defect, found before commit.** The explorer's delete review sent
    `dryRun=All` only as a query parameter next to a `DeleteOptions` body. Kubernetes reads
    options from the body and ignored the query, so the review deleted the driver's own
    fixture. Nothing outside the owned fixtures was affected, and cleanup passed with 17
    healthy pods. A probe in a separate owned namespace reproduced it with a raw request.
    The fix puts `dryRun: ["All"]` in the body (the CRD and definition services already
    did). The test fake now behaves like Kubernetes (with a body, only the body's dryRun
    counts), and a regression assertion was added. A second probe confirmed that a
    body-dry-run delete leaves the object in place. No other dry-run delete in the backend
    used the query-only form.
  - **Final run passed, with cleanup verified** (17 healthy pods, original connection
    unchanged, schedules paused):
    - Catalog: 95 descriptors from 29 requests (523 KB), no partial sources, no
      truncation and no rejected entries. Sources were API and CRD; schemas were OpenAPI
      v3 and structural. 19 types qualified as workload, 23 as custom resource and 53 as
      inspect-only. A second request was served from the cache.
    - Leases (a built-in outside the registry) were inspect-only. The node-lease list was
      complete with two rows. Detail withheld the content, and the audited reveal
      returned it.
    - The Secret reveal through the explorer was refused (403), and the Secret detail
      held no values. coredns detail showed registry YAML. `pods/exec` was refused (422),
      an unknown plural returned 404, and a namespace on a cluster-scoped type was refused
      (422).
    - NetworkSet reviews: create, merge patch, update and delete all passed their dry
      runs, with field paths only. A stale version was refused (409), a status patch
      (422), an ownership marker (403), a lease change and a CRD-definition delete (403,
      inspect-only). A GlobalNetworkSet create outside the identity's rights got a clear
      "Kubernetes denied this action" (403). A ConfigMap label patch passed through the
      workload policy.
    - Roles: the operator review passed. The viewer saw the catalog with "Changes require
      cluster write permission", and the viewer's review and reveal were refused (403).
    - The fixture's resourceVersion and spec were unchanged, no NetworkSet or
      GlobalNetworkSet was created, and the ConfigMap fixture was unchanged.
- **Local services:** the local API was restarted with the platform idle (no active
  operations or open sessions, schedules disabled), first to serve the explorer routes and
  again for the dry-run delete fix. Readiness was healthy. The test UI is unchanged
  (`phase2-step8c`); there is no Step 9 UI. Worker, beat and backup schedules were
  untouched.

No live mutation outside the owned temporary namespace, and no dependency or migration
change, is included.

## Step 10 completion evidence — December 10, 2026

Implemented P2-09a–09d on branch `claude` (not committed). P2-09d was verified by an
authorized Level 1 live run on December 14, 2026, which also found and fixed two UI defects
(see below).
The UI is **Kubernetes → API explorer** (`/kubernetes/explorer`). The code is in
`frontend/features/explorer/`, with the client in `frontend/lib/api/explorer.ts`. The
backend adds one audited endpoint, `POST /clusters/{id}/explorer/schema`. There is no
migration.

**Catalog workspace and identity (09a).**
- The URL holds the cluster, type (`api`, `res`), namespace, name filter, catalog search,
  and a UID-pinned object (`obj`, `objNs`, `uid`, `tab`). Type and object choices push a
  history entry; filters and tabs replace it.
- A link without a UID pins the first verified object. A replaced object hides every tab
  and control for the old identity. A cluster change clears every explorer key. An
  organization or project change keeps the existing cache and session reset.
- The cluster-link rule moved from the workload list into a shared `LinkedClusterScope`:
  a `?cluster=` link is honoured only for an authorized, connected cluster.
- A selected type missing from the catalog stays selected and is never replaced. If the
  catalog is partial, the failing source is named; otherwise it reads "not served".
  Other served versions are offered as explicit choices.
- Malformed links are ignored with a notice. A selected namespace missing from the
  choices is kept and labelled. The catalog header shows the type count, cache
  source/age or stale fallback, request count, ignored entries, partial sources and
  truncation.
- Lists load pages of 100, up to the 2,000-object server ceiling, and show coverage. A
  failed refresh keeps the last-known rows and says so. Loading, empty, filtered-empty,
  denied (403), removed and unreachable reads are distinct, as are types without `list`.
- Controller owners link to the dedicated workspace for registry kinds, or to the
  explorer when exactly one preferred type has that kind. Otherwise they stay plain text.

**Schema-driven form (09b).**
- The new endpoint (`secrets.reveal`, audited as `explorer.schema`) returns a bounded,
  form-ready schema. CRDs use the definition's version schema. Built-ins use the group
  version's `/openapi/v3/...` document matched by `x-kubernetes-group-version-kind`, with
  `$ref`s inlined.
- Ceilings: 8 MiB source document, 2 MiB result, 20,000 nodes and 32 levels. These are
  new, explicitly documented limits; the existing ceilings are unchanged.
- `status` and server metadata are left out. Metadata is limited to name, namespace,
  labels and annotations; apiVersion and kind are fixed.
- Controls cover objects, maps (`additionalProperties`), arrays of scalars, objects or
  arrays (add, remove, reorder), strings, integers, numbers, booleans, enums,
  integer-or-string (both the CRD `x-kubernetes-int-or-string` and the built-in
  `format: int-or-string`) and scalar unions.
- Fields are marked required or nullable. Optional fields can be unset; nullable fields
  can be set to null.
- Advisory checks cover required fields, type, enum, minimum/maximum (inclusive or
  exclusive), multipleOf, int32 range, lengths, patterns (skipped if JavaScript cannot
  compile them), item counts, uniqueness and `x-kubernetes-list-type` set/map keys, and
  entry counts. Kubernetes stays authoritative through the review dry run.
- Nothing is invented. A new object gets identity only. Defaults and examples are removed
  on the server and only counted. CEL rules are counted, never sent. An emptied number is
  unset, never 0. Containers start empty, and scalar list items or map entries need a
  typed value. Invalid typed input is reported as "Not applied" and blocks review.

**Fallback and conversion safety (09c).**
- Missing schemas (no published schema, or a kind the document does not describe) and
  unavailable ones (denied, too large, over the limits, not a structural object) offer
  only the reviewed YAML editor, with the reason. A falsely complete form is never shown.
- Recursive references, unions, embedded objects, free-form or preserved-unknown content,
  untyped nodes and depth-limited nodes are listed as YAML-only paths. Their values are
  shown as kept, never editable or dropped.
- The form edits the parsed manifest itself, so fields the schema does not describe and
  YAML-only values are kept exactly.
- Parsing and writing use YAML 1.1, matching the server's PyYAML, so strings such as
  `on`, `yes` and `0777` stay strings.
- Conversion to the form is refused, with the reason, for multiple documents, aliases,
  explicit tags, non-string keys, timestamps, binary or set values, integers beyond exact
  JavaScript precision, non-finite numbers, and the plain `y`/`n` scalars that the two
  parsers read differently. Comments are reported as not kept.
- Withheld content needs the audited reveal before editing. Secrets never pass through
  the explorer. Manifests are not stored in the URL or browser storage.

**Changes (09d).**
- Create, edit (guarded replace), merge patch and delete use the Step 9 reviews. The
  review is bound to the exact request (and to the controller acknowledgement), so any
  edit or expiry makes it stale.
- Confirmation repeats the object name. A controller-owned object needs an explicit
  acknowledgement, and the server's 428 answer is handled as well.
- Kubernetes returns field paths only; values stay withheld. Delete is a background
  request that closes the object view.
- A built-in outside the registry (Lease) is discovered and inspected. A served CRD
  instance goes through create, edit, merge patch and delete in the browser runner and in
  the backend fake-cluster tests.
- Live evidence: see the December 14 Level 1 run below.

**Validation (December 10, 2026):**
- **Backend:** the full suite passed against the disposable `kplatform_test` database (1,529 passed, 26m37s), and Ruff check, Ruff format (296 files) and Mypy (224 files) were clean. A first full run had one failure in `test_remediation_restarts.py`, an observed status of `observing` instead of `pending`, in code Step 10 does not touch. That file then passed three times on its own (39 tests each), and the full rerun passed. It is recorded as an existing timing flake. The explorer tests grew to 23, adding the schema resolver
  (`$ref` inlining, recursion, withheld defaults/examples/CEL, int-or-string, scalar
  unions, free-form objects, node and depth limits) and the endpoint (CRD and OpenAPI
  sources, missing, denied, oversized, undescribed kind, unknown type 404, audit, viewer
  403).
- **Frontend (Linux image `kplatform-test-ui:phase2-step10`):** typecheck, lint and
  production build passed, with 126 Vitest tests in 16 files. The new
  `tests/explorer.test.ts` has 16 tests for URL identity and history, retained or partial
  selections, catalog filtering, owner links, controls for every construct, immutable
  nested edits, typed-input parsing, constraint validation, kept fields, the YAML 1.1
  round trip and conversion refusals.
- **Browser fixtures (`scripts/check-phase2-explorer.py`, candidate on :3001):** passed
  for operator and viewer. Coverage: catalog coverage and partial sources; search,
  selection and history; retained partial, missing and malformed selections; paging to
  the end; filter retention; denied and empty states; a retained missing namespace; the
  replaced-object guard; Lease inspection and audited reveal; owner links; the
  schema-form create with an exact manifest (nothing invented); "Not applied" blocking;
  the alias refusal; the missing-schema fallback; an edit that keeps undescribed and
  YAML-only fields; merge patch with stale-review invalidation; delete; controller
  acknowledgement; UID pinning; and the cluster-switch reset. The viewer sends no reveal,
  schema or change requests.
- **Regressions:** `check-phase2-workspaces.py` (three roles) and
  `check-phase2-mutations.py` (all forms) passed against the candidate. The Help check
  found the new "Explore every API resource" section and the Step 5–8 sections, and the
  served PDF matched the repository copy.
- **Local test UI and API (standing approval):** after the full suite passed and an idle check (no active operations or sessions, no enabled schedules), the local API was restarted to serve `/explorer/schema`. The :3000 test UI now runs `phase2-step10`, with `phase2-step8c` kept as the rollback. The Phase 1 UI suite passed for all three roles against it. Worker, beat and backup schedules were left unchanged (paused).

**Level 1 live run (authorized December 14, 2026, Kubernetes v1.37.2).**
- **Preflight:** API ready and workers responding (the first probe ran while workers
  reconnected after a Docker restart); both nodes Ready; 17 active pods ready; no leftover
  fixture namespaces; NetworkSet CRD served. OpenAPI v3 documents: core 1.53 MiB, apps
  0.69 MiB, coordination 0.11 MiB, all under the 8 MiB limit.
- **Scope:** the existing driver (`.tools/phase2-live-dryrun/live.py`) ran Steps 2–9 again
  and added a Step 10 stage. Steps 2–9 still apply nothing outside the driver's fixtures.
  Step 10 executed changes only on inert Calico NetworkSets (TEST-NET-1 192.0.2.0/24) in
  the owned temporary namespace, through the scoped identity (no cluster-scoped writes:
  GlobalNetworkSets, CRDs and Leases stay denied).
- **Live schemas:** NetworkSet (CRD), Pod, Deployment and Lease (OpenAPI v3) all returned
  `available`. No `status` property, and no default, example or CEL keys, reached the
  browser. Sizes: Deployment 294 KiB (1,382 nodes, 274 defaults withheld), Pod 281 KiB;
  only server-written `managedFields[].fieldsV1` was YAML-only. A viewer got 403; reads were
  audited as `explorer.schema`.
- **Executed through the API:** create; repeat execute returned the recorded result; edit
  (guarded replace from the audited reveal, labels kept, field `change /spec/nets`); merge
  patch; a review followed by an out-of-band change was refused at execute with 409 and
  left the object unchanged; delete (the object was gone). Each step's live value was
  checked against the cluster.
- **Executed through the browser (:3000, real sign-in):** the generated form created a
  NetworkSet (label and `nets` set through map and list controls, exact live spec), edited
  it through the form after the audited content load, and deleted it. The Deployment form
  (Pod template schema) rendered in 0.4 seconds without being sent.
- **Result:** passed with no findings. Only the Step 9 fixture remained before cleanup; all
  15 owned objects and the namespace were removed (UID-checked), the temporary registration
  and credential were deleted, the original connection was unchanged, both nodes were
  Ready, the 17 active pod UIDs were unchanged, and schedules stayed paused. An independent
  post-run check confirmed no fixture namespaces, cluster roles, bindings or
  GlobalNetworkSets remained, and the system was idle.
- **Defects found and fixed (runs 1–3 stopped in the browser stage; cleanup passed each
  time):**
  1. After an executed change, the Change tab kept the resourceVersion from the earlier
     audited reveal, so the next review was refused as a changed object (409). The change
     panel now remounts on the re-read object after every executed change. The fixture
     runner now bumps resourceVersions and enforces them in reviews; it fails on the old
     image and passes on the fix.
  2. The fixed `apiVersion`/`kind` fields offered **Unset**, and the Create button read
     "Review edit (replace)" until a name was entered. Both are fixed, with fixture-runner
     assertions. A third stop was the driver's own mistake: `replicas` appears only after
     **Add spec**, by design.
- **After the fixes:** frontend checks (126 Vitest tests, lint, typecheck, build), the
  explorer fixture runner (both roles) and the Phase 1 UI suite (three roles) passed. The
  :3000 test UI runs `phase2-step10c`, with `phase2-step10b` as the rollback. The backend
  was unchanged after its full-suite pass, so the API was not restarted again.

## Step 11 completion evidence — December 14, 2026

Implemented P2-10a–13d on branch `claude` (committed and pushed). A Level 1 live run passed
(below). There is no migration.

**Controller actions (10a–10d).**
- Scale, restart, rollback, Run now and suspend results carry `generation`,
  `observed_generation` and `resource_version`. The detail view shows "Kubernetes accepted
  the request (generation N)" separately from the controller's observation, and says when the
  object was replaced instead of reporting progress.
- HorizontalPodAutoscalers that target a scalable workload are listed in an Autoscalers
  region. Direct scaling is refused (409) while one exists and refused as "could not confirm"
  when autoscalers cannot be read; the UI disables Scale, and Autoscale when a foreign
  autoscaler exists. The platform-managed policy is only the platform-labelled HPA; deleting
  a foreign one through it is refused (428).
- Run now and Suspend/Resume use confirmation dialogs. Run now sends a client run token
  recorded as `kplatform.io/run-token`; a retry with the same token returns the existing Job
  (`repeated: true`), and a foreign Job holding the name is a 409.
- Apply and review rejections are reduced by `backend/app/modules/kubernetes/rejections.py`
  to the field and an allowlisted reason (for example "outside the cluster's valid node port
  range (30000-32767)", "cannot be changed after creation", admission webhook/policy names,
  quota) without submitted values or raw messages, including echoed Secret values. The
  node-port case is reproduced from the recorded Kubernetes Status format and was verified
  in the Level 1 live run.
- A failing rollout keeps its observed reason (existing `ProgressDeadlineExceeded` coverage);
  stale targets are refused before any write; viewers are denied by the server.

**Logs (11a–11d).**
- Pods report `container_states` (regular, init, ephemeral, state, reason, previous-log
  availability). A snapshot or follow reads exactly the chosen container; an ambiguous or
  unknown choice is refused with a `log_state` rather than defaulted.
  Not started, no previous instance, replaced (UID mismatch), not running, denied (403) and
  unavailable states are distinct from an empty log.
- Snapshots honor tail, previous and timestamps, return `X-Log-Container` and
  `X-Log-Truncated`, and are bounded. Follow honors the capped tail and timestamps and is
  bounded to 15 minutes, 16 MiB, 16 KiB per line, 16 sessions and 4 per user. Access is
  re-checked every 30 seconds, refusals arrive as `error` then `end` events, and a disconnect
  closes the upstream stream (`LineStream.close`). The browser keeps at most 5,000 lines and
  4 MiB, cancels requests on change, closes the stream on tab, target or option change, and
  keeps a finished session's output until the options change or Refresh is used.
- Reserved runtimes are refused before Kubernetes is called, and a sibling project cannot see
  the cluster (404, or a `not_found` stream event). The UI states that logs may contain
  sensitive data; nothing certifies log contents as secret-free.

**Events (12a–12d).**
- Events are read for the current UID. Count is null when Kubernetes gives none,
  `first_seen` and series last-observed times are shown, and no source is invented.
  Denied and failed event reads are distinct from "Kubernetes returned no events for this
  object", and truncation is reported without hiding object details.

**Pod terminals (13a–13d).**
- Before a session opens, the server checks the login, `terminal.exec`, origin, project
  scope, reserved runtimes, the Pod UID and a running regular container (init and ephemeral
  containers are refused). Refusals use
  distinct close codes (4404 not found, 4409 changed/not running, 4403 denied, 4422
  invalid). The session is audited (`pod.exec`, `pod.exec.refused`) with the container and
  Pod UID, never contents. Access is re-checked every 10 seconds alongside the existing session
  time limit, resize frames are integer-only and clamped, malformed frames are ignored, input
  frames are capped at 64 Ki characters, and the UI never reconnects automatically.

**Validation.**
- Backend: `tests/test_workload_operations.py` (27 tests) plus updated workload, review
  and explorer tests passed (147 focused). The full backend suite
  passed (1,556) on a rerun with nothing else running. The first run had two Linux-installer
  subprocess timeouts (30 s) while image builds and browser runners loaded the machine; that
  file passed alone (48). Ruff, Ruff format and Mypy are clean (a Mypy typing fix in
  `rejections.py` came before the rerun).
- Frontend: image `kplatform-test-ui:phase2-step11` built with typecheck, lint, 138 Vitest
  tests (17 files, including 12 new operation tests) and the production build passing.
- Browser (fixture-only; nothing reaches FastAPI or a cluster):
  `check-phase2-operations.py` passed for operator and viewer (four consecutive passes; one
  earlier run had a click timeout while the backend suite and an image build were running).
  It found and fixed two UI defects: a finished follow session was immediately replaced by
  a snapshot reload, hiding its lines and end reason; and a refused Restart left its
  confirmation open for a blind retry. `check-phase2-mutations.py`,
  `check-phase2-workspaces.py` (three roles) and `check-phase2-explorer.py` passed against
  the candidate.
- Help: a "Workload actions, pod logs, events and shells" section was added and the Run now
  text updated; the PDF was re-rendered as a tagged PDF with outline and
  `scripts/generate-help-guide.py` regenerated `guide.json` and the served PDF (23 topics,
  84 sections).
- **Local test UI and API (standing approval):** after the full suite passed and an idle
  check (no active operations or open connections), the local API was restarted to serve the
  new log, stream, trigger and terminal contracts. The :3000 test UI now runs
  `phase2-step11`, with `phase2-step10c` kept stopped as the rollback. The Help check (three
  roles; served PDF matches the repository copy; search finds the new section) and the Phase 1
  UI suite (three roles) passed against it. Worker, beat and backup schedules were left
  unchanged (paused).

**Level 1 live run (authorized December 14, 2026).** Run by
`.tools/phase2-live-dryrun/step11.py` against `test-cluster` (Kubernetes v1.37.2, 2 nodes).
It used a temporary ServiceAccount with no delete, no Secret reads, no HPA writes and no
kube-system logs or exec, a temporary registration, and an owned labelled namespace. Busybox
fixtures (a Pod with init, app, sidecar and crash-looping containers, a Deployment and a
CronJob) were created through the reviewed apply. Final run: passed.
- Logs: container-exact app and init output. Crash previous gave `no_previous`, with the
  latest run in the current log. `choose_container` and `unknown_container` gave 422, a
  wrong UID gave `replaced`, tail and timestamps were honored, a viewer could read, and
  kube-system gave 403 `denied`. Follow opened with container and Pod UID, streamed
  timestamped lines, released its slot five times in a row, and gave `error`/`end` for an
  unknown container. In the browser: init, previous and a 101-line follow that closed on tab
  change.
- Events: after a same-name recreation, 5 old-incarnation events were excluded, and the shown
  reasons matched Kubernetes for the current UID. Count, first/last seen and source were
  present (BackOff count 2).
- Terminal: a foreign origin got HTTP 403 at the handshake. Readable closes: viewer 4403,
  init container 4422, wrong UID 4409. Kube-system was accepted, then got an error message
  "Kubernetes refused the terminal: forbidden (RBAC)". A scoped scripted shell and a browser
  shell (the chooser listed app, "crash · Error" and side) both ran a command and ended
  "Success". `pod.exec` and `pod.exec.refused` audits carried no input.
- Actions: viewer scale gave 403. Scale to 2 showed accepted generation 2 while observed was
  still 1, then observed 2, ready 2 and the rollout complete. A stale scale gave 409 with
  replicas unchanged. Restart and rollback (to revision 1, which removed the restart stamp)
  both worked. With a driver-created HPA, it was listed, scale was refused (409, replicas
  unchanged) and the UI Scale button was disabled.
- CronJob: Run now returned `repeated: false`. A retry with the same token returned
  `repeated: true` with the same UID, leaving one Job with the run-token annotation. The Job
  succeeded with the expected log. Suspend and resume took effect in the spec; viewer
  trigger gave 403.
- Apply rejection: a Service with nodePort 40123 passed the dry run. Execute was rejected
  with "spec.ports[0].nodePort: outside the cluster's valid node port range
  (30000-32767)", with no value echoed and no Service created. The node-port case is
  therefore now verified live.
- Cleanup: all objects deleted with UID checks and the namespace removed. The original
  connection was unchanged, 2 nodes were ready, the 17 baseline active Pod UIDs were
  unchanged, and backup schedules stayed paused.
- Defects found and fixed during the run:
  1. For `previous=true` on a stopped crash-looping container, the kubelet returns HTTP 200
     with "unable to retrieve container logs for containerd://…" (or a "failed to try
     resolving symlinks … no such file or directory" message). This text was shown as log
     output. It is now recognized and reported as `no_previous`/`unavailable`, with a test.
  2. Terminal refusals were sent before `accept()`, which Starlette turns into an HTTP 403
     handshake. Browsers then saw only code 1006 (TestClient had hidden this). The terminal
     now accepts a same-origin socket first and closes with readable codes. It is mounted
     outside the router-wide auth dependency and authenticates in its handler. A foreign
     origin is still refused at the handshake. Tests were updated to require accept-then-close.
- A browser-terminal failure through :3000 was first suspected to be WebSocket compression
  through the Next.js proxy. Root-cause probes disproved this: Python, Chromium and the UI
  terminal all worked through :3000 with permessage-deflate. The cause was the live driver's
  Playwright frame listener, which did not fire in its long-lived page. The driver now reads
  the terminal text instead. No product or configuration change was made for it.
- Observation (no change): guarded actions use the resourceVersion. A controller status
  update between a read and an action, such as a CronJob recording a finished Job, therefore
  gives the by-design 409 "refresh" response.
- After the fixes: the focused tests (137) passed, and then the full backend suite passed
  (1,557, nothing else running). Ruff, Ruff format and Mypy are clean. The local API was
  restarted under standing approval after an idle check. The frontend was unchanged, so
  :3000 still runs `phase2-step11`.

## Step 12 completion evidence — December 14, 2026

Implemented P2-14a–14b on branch `claude` (committed and pushed). No application code changed;
this step adds tests, a map, a combined browser runner and documentation. No live run is
part of Step 12.

**Criterion map (14a).** [phase-2-automated-acceptance.md](phase-2-automated-acceptance.md)
names the backend tests, frontend test titles and browser checks for each of the 56 IDs,
and what each set does not establish. P2-04d, P2-06d, P2-07d and P2-14c are marked as
Step 13 live gates; P2-14d is the Step 14 review.
`test_phase2_acceptance.py::test_acceptance_map_names_existing_tests` reads the map and
fails on a missing, repeated or out-of-order criterion, a criterion without an automated
reference (except 14c/14d), or a reference that no longer resolves. During writing it
caught one wrong test name in the draft.

**Real authorization across every route (14a).** `backend/tests/test_phase2_acceptance.py`
uses signed OIDC tokens, real memberships and the isolated PostgreSQL database; only the
identity provider's HTTP and the Kubernetes transport are fixtures.
- The route table (24 HTTP routes: workload and explorer routes plus the shared Pod,
  event and namespace reads) must equal what the application serves, and the pod terminal
  must be the only Phase 2 WebSocket. A new route without these checks fails the suite.
- Two projects in one organization and a second organization, with a duplicated
  registration name: from each scope, every route and the terminal for every other scope's
  cluster give 404 (or a `not_found` stream event, or close code 4404) and nothing reaches
  the Kubernetes transport.
- Viewer, operator and platform-admin call every route with a valid body. Viewers get 403
  on every write, reveal, schema and review route and 4403 on the terminal, without a
  Kubernetes request; writers are never refused with 401, 403 or 422.
- Writing the test confirmed two designed behaviors, now recorded in the map: the
  explorer's schema route requires `secrets.reveal` (schemas can carry values), and a
  delete without an expected target is refused (428) before scope is resolved, without
  reaching Kubernetes or revealing the cluster.

**Browser journeys (14b).** `scripts/check-phase2-acceptance.py` runs the workspace,
mutation/form, explorer and operations runners in order and writes an allowlisted summary
to the ignored `.tools/phase2-step12/`. Each runner now takes its roles from
`PHASE2_ROLES` (default platform-admin, operator and viewer), so the explorer and
operations runners also run as platform-admin. Every request and terminal socket is
intercepted; the summary labels the data as fixture data, not live qualification.

**Validation (December 14, 2026).**
- Backend: `test_phase2_acceptance.py` (6 tests) and the focused Phase 2 command in the
  map (10 files, 270 passed). Ruff check, Ruff format (299 files) and Mypy (225 source
  files) are clean. Application code is unchanged since the Step 11 full suite (1,557
  passed), so the full suite was not rerun.
- Frontend: typecheck, lint and 138 Vitest tests (17 files) passed. The frontend source is
  unchanged, so the `phase2-step11` production build stands.
- Browser: the combined runner passed against the :3000 UI (`phase2-step11`) for
  platform-admin, operator and viewer: workspaces 110 s, mutations 124 s, explorer 54 s,
  operations 49 s.
- Gaps kept open: the Step 13 live gates above. Mobile and keyboard paths are checked in
  the workspace runner only. Browser runners do not establish server authorization; the
  backend tests do.
- Environment: no API, worker, beat or UI change. Backup schedules stay paused.


## Step 13 completion evidence — December 14, 2026

Thomas authorized Step 13. It is the isolated live workload validation on the lab cluster,
driven through the platform API, terminals and the :3000 UI. One run (`phase2-step13-df6ffdfc`)
passed every check and cleaned up. Four earlier runs stopped early. Two of them found real
product defects, which were fixed with regression tests. The other two found driver bugs.
P2-04d, P2-06d, P2-07d and P2-14c are now verified, giving **55 of 56**. Only P2-14d (Step 14) remains.

**Storage decision.** The cluster has no StorageClass or CSI driver. Thomas chose a disposable
hostPath PersistentVolume:

- 64Mi, `DirectoryOrCreate` at `/var/lib/kplatform-phase2/<run>` on tsnode1;
- ReadWriteOnce, reclaim Retain, labelled with the fixture;
- `claimRef` pre-bound to the StatefulSet claim `data-p2-db-0`.

This is a real bound PVC. It is **not** evidence of dynamic provisioning, CSI behavior,
backup or multi-node storage.

**Prerequisites (preflight):**

- Platform: API ready (database, redis, workers, secret_store ok); beat process running; UI 200.
- Cluster: Kubernetes v1.37.2, UID `0f4ace3b-…`; tsnode1 (192.168.18.11, 4 CPU / 7.9 GiB) and
  worker1 (192.168.18.8, 2 CPU / 1.9 GiB) Ready; CNI and DNS ready.
- Baseline: 17 active Pods with their UIDs recorded; no StorageClass or CSI driver; backup
  schedules paused.
- Image: `busybox:1.37.0` pinned by digest `sha256:a7dbc319…89ec`. It was already present on
  tsnode1, so fixtures were pinned there with `imagePullPolicy: Never`, with CPU and memory
  limits on every container.

**Owned fixtures:**

- An owned disposable namespace and fixture labels.
- A temporary platform registration that uses an owned ServiceAccount identity:
  - cluster-wide reads;
  - namespace-only writes, delete, Secret reads and exec;
  - nothing in `default` or `kube-system`;
  - no PersistentVolume, namespace or HPA writes (checked with access reviews before use).
- The hostPath PV, created by the driver identity.
- Synthetic ConfigMap and Secret values only; the Secret values are recorded as SHA-256 prefixes.

**Outcomes (run `phase2-step13-df6ffdfc`).** The fixtures were built with the real form builders
(`deployment-manifest.ts`, `config-manifest.ts`) and applied through reviews.

1. **Create across ten kinds.** One batch review applied the ConfigMap, Secret, Deployment +
   ClusterIP Service and an orphan Service, with every per-object action matching the dry run.
   Separate reviews applied the following, all 200/ok:
   - the two-container Pod;
   - the ReplicaSet;
   - the StatefulSet with its headless Service and claim template (Retain/Retain);
   - the DaemonSet;
   - the Job (2 completions);
   - the CronJob;
   - an ExternalName Service, through YAML.
2. **Observed outcomes.** A viewer read all ten kinds (200). Deployment, StatefulSet and
   DaemonSet rollouts completed and the Job succeeded. Secret values were withheld. The
   StatefulSet showed headless storage, with claim `data-p2-db-0` Bound at 64Mi to the PV.
3. **P2-06d.**
   - The p2-web Service selected 2 ready endpoints. From the consumer's terminal,
     `wget http://p2-web:8080` reached both selected Pods (`mode=live`).
   - The orphan Service had no selection and no endpoints, and the same request failed.
   - The ExternalName Service showed exposure `external_name` with endpoints not applicable.
     The Service form refused it (YAML-only).
4. **P2-07d.**
   - The consumer first printed `cfg=live env=live` and the token/extra hashes.
   - Two form edits returned 200:
     - a ConfigMap guarded replace;
     - a Secret edit that kept `token` (its value never sent to the browser) and replaced `extra`.
   - A stale edit returned 409.
   - Within 41 s the mounted volumes showed `cfg=edited`, the same token hash and a new extra
     hash. The env value stayed `live` until restart, as documented.
   - Admin reveal returned 200; viewer reveal returned 403.
5. **Actions.**
   - Deployment form edit: 200, keeping 2 unsupported fields; new Pods served `mode=edited`.
   - Operator scale to 3: 200, generation 3; at acceptance 2 replicas were observed, then the
     rollout completed.
   - Rollback to revision 1 removed the form annotation.
   - DaemonSet restart replaced its Pod; ReplicaSet scale to 2 by the operator returned 200.
   - CronJob Run now: 200, `repeated` false, owner CronJob; the Job succeeded with log
     `cron run …`. Suspend returned 200, with `spec.suspend` true.
   - Viewer scale, delete and apply review returned 403, and the viewer terminal closed with
     4403. Replicas stayed 3.
6. **P2-04d.**
   - A token was written to `/data` through the platform terminal.
   - Platform delete of `p2-db-0` returned 204. The Pod was recreated with a new UID on the
     same node; its boot log showed the same `first=` timestamp and token, and a read-back
     matched. The claim stayed Bound.
   - Events showed only the current Pod UID; 7 events from the previous Pod were excluded.
   - After the StatefulSet delete, the claim was retained (Retain) and Bound.
7. **Logs and explorer.**
   - Follow on the consumer gave `open` and then lines.
   - Explorer create, merge-patch and delete of an inert Calico `NetworkSet` returned 200 each.
     A viewer review returned 403.
8. **Browser** (:3000): the StatefulSet showed its Bound claim, the Service endpoints linked to
   their Pods, and a viewer had no Scale or Edit form controls.
9. **Deletes.** For each of the ten kinds, delete without confirmation returned 428 and confirmed
   delete returned 204. All objects and workload Pods were gone afterwards.

**UID-safe cleanup and postflight:**

- A pinned Pod emptied the volume (Succeeded, 0 entries left).
- The claim and then the PV were deleted with UID preconditions. The PV went Released (Retain)
  before its delete.
- The temporary registration, credential, ServiceAccount, bindings and namespace were removed
  with UID checks.
- Postflight:
  - 2 nodes Ready;
  - the same 17 Pod UIDs, all healthy;
  - PVs back to the four monitoring volumes;
  - the original cluster connection unchanged;
  - schedules paused.
- Every earlier run also cleaned up and passed postflight.

**Confirmation run.** Thomas then asked for a repeat run to show a clean first-attempt pass.
Run 6 (`phase2-step13-a20e3e7b`) used the same driver, API and UI with nothing changed in
between. Every stage passed on the first attempt, with no findings:
- P2-07d propagation took 48 s;
- cleanup passed;
- 2 nodes were Ready, with the same 17 baseline Pod UIDs, all healthy;
- PVs were back to the four monitoring volumes, the connection was unchanged and schedules
  stayed paused.

**Host leftovers.** hostPath leaves its directory behind. Five empty directories remain on
tsnode1, from runs 2–6 (run 1 never mounted its volume):

```text
/var/lib/kplatform-phase2/phase2-step13-{e215bc7e,7ab92cd4,baee4bbf,df6ffdfc,a20e3e7b}
```

The platform identity cannot remove host paths. Thomas removed them from the host on December 14, 2026 (reported by Thomas; not re-checked by the platform).

**Product defects found live and fixed.** Both stopped any reviewed object of that shape from
being created: execute failed with 409 "Admission/defaulting changed after review".

1. **Pod with the default token mount.** ServiceAccount admission adds a projected volume named
   `kube-api-access-<5 random>` on every dry run, so the reviewed and execute-time hashes never
   matched.
2. **Job.** A create dry run assigns a fresh UID and copies it into `spec.selector` and the
   template labels (`batch.kubernetes.io/controller-uid`, `controller-uid`).

**Fix.** `drift_comparable()` in `backend/app/modules/kubernetes/apply.py` is used only for the
review and explorer drift hashes; diffs and the GitOps fingerprint are unchanged. It normalizes:

- the generated token volume name and its mounts, on Pods, and only for volumes with a projected
  `serviceAccountToken` source;
- the object's own UID value.

Any other difference still refuses the review.

**Regression tests** in `backend/tests/test_workload_reviews.py` (each fails without the fix):

- `test_reviewed_pod_with_admission_generated_token_volume_can_be_applied`
- `test_drift_comparison_ignores_only_the_generated_token_volume_name`
- `test_reviewed_job_whose_dry_run_generates_its_uid_can_be_applied`
- `test_drift_comparison_ignores_only_the_objects_own_generated_uid`

[phase-2-mutations.md](phase-2-mutations.md) documents the normalization.

**Driver bugs (not product defects).** Each was fixed in the private driver
(`.tools/phase2-live-dryrun/step13.py`, not committed):

- Run 1 expected action `created` instead of `create`.
- Run 3 scaled with a stale resourceVersion; this 409 is by design. The driver now reads fresh
  and retries once.
- Run 4 read the wrong key of the Run now response (`job`).

**Validation:**

- The four new tests and 216 related review, workload, explorer, custom-resource, acceptance and
  GitOps tests passed.
- Ruff, format and Mypy (225 files) are clean.
- The full backend suite passed: 1,567 tests, 1 warning, 31 min. The 6 acceptance tests, including the map check, were then rerun against the final docs and passed.
- The frontend is unchanged, so the :3000 UI (`phase2-step11`) was not swapped.

**Environment:**

- The local API was restarted after idle checks to load the fix (current pid 92286).
- Worker, beat, the backup schedules and the original cluster connection are unchanged.

## Step 14 completion evidence — December 14, 2026

Thomas authorized Step 14 after Step 13 was committed and pushed (`eaf7ab3`). P2-14d is checked:
**all 56 criteria are verified and Phase 2 is closed.** The
[closure record](phase-2-closure.md) is modelled on Phase 1's and contains:
- the requirement/evidence matrix for all fourteen groups;
- the retained evidence;
- the supported contract: dedicated forms, schema-generated forms, YAML-only advanced fields,
  explorer eligibility, unsupported operations, limits, authorization and the qualification
  boundary;
- usage steps;
- the work that remains outside Phase 2.

**Reconciled documents:**
- the plan (status line and Step 14 paragraph);
- this checklist;
- the automated map (14d row);
- README (both Phase 2 entries);
- loose ends (Phase 2 row and plan paragraph);
- AGENTS (Phase 2 marked closed, with the closure record linked);
- STATUS.

No required item was deferred. Full OpenAPI/operator wizards and CSI/dynamic-provisioning
qualification were never in the Phase 2 contract and are recorded as outside it.

**Help.** Two stale statements in `documentation/kube-platfrom.html` were corrected:
- the capability table said there was "no full dynamic API explorer yet";
- the StatefulSet note deferred persistence to "Step 13".

The PDF was re-rendered with Playwright Chromium (`page.pdf`, CSS page size, backgrounds,
tagged, outline). `scripts/generate-help-guide.py` regenerated `guide.json` and the public PDF
(23 topics, 84 sections). No other application code changed.

**Validation:**
- **Backend:** application code is unchanged since the Step 13 full suite (1,567 passed). The
  6 Phase 2 acceptance tests, including the map check, passed against the final documents.
- **Frontend:** typecheck, lint, 138 Vitest tests (17 files) and the production build passed.
- **UI:** :3000 was swapped to `kplatform-test-ui:phase2-step14` (same settings; `phase2-step11`
  kept for rollback). It serves the regenerated PDF (matching SHA-256). The Help check passed
  for platform-admin, viewer and operator, and the Phase 1 UI suite passed.
- **Phase 2 combined fixture browser runner on :3000.** Host load average was 25–40 throughout.
  - **First run:** workspaces failed while a page was still "Loading page…". That run was
    alongside the 6-test pytest run.
  - **Second run (alone):** workspaces and mutations failed at different steps.
  - In both runs explorer and operations passed.
  - Rerun on its own, workspaces passed for all three roles, and so did mutations.
  - These were intermittent timing failures that did not reproduce. The only UI change was Help
    content.
  - **Third run:** started once load had dropped to about 8, with nothing else running. All four
    runners passed for all three roles in one combined run: workspaces 146 s, mutations 171 s,
    explorer 81 s, operations 74 s.

**Environment:**
- API pid 92286 (unchanged since Step 13); worker, beat and backup schedules unchanged.
- The five empty Step 13 directories on tsnode1 were later removed by Thomas with host access.
- Step 14 was committed and pushed to branch `claude` on instruction.
