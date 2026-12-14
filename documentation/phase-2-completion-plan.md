# Phase 2 completion plan

Recorded December 8, 2026, against baseline `2b484ea`.
**Status: Phase 2 complete — all fourteen steps and 56 criteria verified; see the [closure record](phase-2-closure.md).**
Thomas authorized establishing the [acceptance checklist](phase-2-acceptance-checklist.md).
It defines 56 acceptance criteria (49 verified in Steps 2–11; 7 pending), per-kind
actions/common fields, explorer/schema limits, evidence ownership and environmental
gates. No application
implementation or live validation was performed in Step 1. Phase 1 remains closed
within its [documented contract](phase-1-closure.md). Do not restart the project,
replace its resource-management architecture or begin Step 12 automatically.
Step 2 implementation and bounded evidence are recorded in
[core resource workspaces](phase-2-workspaces.md); Step 3 is recorded in
[reviewed mutations](phase-2-mutations.md); Step 4–8 evidence is in the
[acceptance checklist](phase-2-acceptance-checklist.md#step-4-completion-evidence--december-9-2026)
([Step 5](phase-2-acceptance-checklist.md#step-5-completion-evidence--december-9-2026),
[Step 6](phase-2-acceptance-checklist.md#step-6-completion-evidence--december-9-2026),
[Step 7](phase-2-acceptance-checklist.md#step-7-completion-evidence--december-9-2026),
[Step 8](phase-2-acceptance-checklist.md#step-8-completion-evidence--december-9-2026),
[Step 9](phase-2-acceptance-checklist.md#step-9-completion-evidence--december-10-2026)).

The plan has **14 focused steps to finish Phase 2 completely**. Much of its backend
and daily-operation UI already exists. The main additions are broader guided
creation/editing and a generic discovered-resource explorer; the remaining steps
make the existing flows consistent, safe to use and demonstrably complete.
This is a delivery sequence, not a time estimate or a promise to finish in one turn.

## Original requirements and closure scope

The original Phase 2 lists thirteen items, preserved here so future work does not
rely on an attachment outside the repository:

- Pods, Deployments and Services.
- ReplicaSets, StatefulSets and DaemonSets.
- Jobs and CronJobs.
- ConfigMaps and Secrets.
- YAML editor, logs and events.

The [loose-ends table](phases-1-8-loose-ends.md) adds **broader guided forms and a
generic API-resource explorer** to the completion work. The explorer is an explicit
carryover from the original project's full Kubernetes API discovery requirement,
not a claim that it was one of the thirteen Phase 2 bullets. Existing pod terminals
and deployment history/rollout/rollback are also in the workload-management surface
and must retain their existing behavior and permission boundaries.

Completion means the supported ten core resource kinds can be inspected and
managed through clear, authorized flows; guided forms cover the agreed common
fields; advanced fields retain a reviewed YAML path; and discovery provides a
useful explorer with supported schema-driven editing and explicit limits.
It does not mean a custom wizard for every installed API or schema construct.

## Inspected starting point

This table describes source inspection, not a new runtime test or production claim.

| Area | Implemented starting point | Completion work |
|---|---|---|
| Lists/details | Kind registry, generic workload routes, typed frontend resource tables/dialogs, owner/status summaries and events. Phase 1 added coverage and pinned search targets. | Consistent namespace/filter/detail/history state, refresh/cancellation, source limits and owner-aware navigation across all core kinds. Most workload tables still keep their own local selection/filter state. |
| Guided creation | Deployment form with optional Service, manifest generation/validation, probes/resources/env/volume inputs and shared YAML review. | Extend shared form building to the other core kinds; review the existing Deployment form rather than replacing it. Define fields and edit behavior explicitly. |
| Actions | Scale, restart, deployment history/rollback, CronJob trigger/suspend and confirmed delete; direct API calls are audited. | Reconcile capability/ownership rules, concurrency/stale-target handling, status/error feedback and review/confirmation across entry points. Do not queue every single-request mutation through Celery. |
| YAML | Syntax/linting, templates, import/export, discovery-resolved server dry run, diffs and apply. UI ties Apply to a successful dry run of its current text. | Check server/UI review guarantees, namespace/text/context changes, field ownership/conflicts, immutable fields, multi-document partial outcomes and sensitive-value handling. Current apply uses forced server-side field ownership; make that policy explicit rather than silently retaining or changing it. |
| ConfigMaps/Secrets | Existing views/YAML, Secret masking, explicit audited reveal, and rejection of redaction-marker apply. | Usable guided forms and non-destructive edits; no accidental reveal, placeholder overwrite, value logging or unnoticed key deletion. |
| Discovery/explorer | `kubernetes/apply.py` resolves a known manifest's API version/kind. Dedicated views use a fixed kind registry. Phase 8 has a separate CRD explorer with structural schema hints and guarded instance operations. | A catalog across served API groups/versions/resources and a generic workspace. Reuse discovery, CRD policies and schema helpers; do not expose a second unrestricted raw API proxy. |
| Logs/events/terminal | Snapshots and SSE log following, container selection, object events and WebSocket pod exec exist. | Recheck replaced Pods/containers, previous logs, stream cleanup, scopes, errors, origin checks and viewer/exec permissions. This is pod interaction, not expansion of Loki or Command Center profiles. |
| Tests | Workload, identity, Kubernetes, inventory/search tests; frontend manifest/template/schema/navigation tests; Phase 1 three-role browser evidence. | Acceptance mapping and targeted gaps, then fresh isolated workload mutation/stream/browser validation. Earlier Phase 1 read checks do not establish Phase 2 write behavior. |

Primary source anchors:

- [Workload service](../backend/app/modules/workloads/service.py),
  [kind registry](../backend/app/modules/workloads/kinds.py) and
  [routes](../backend/app/api/routes/workloads.py).
- [Discovery/apply](../backend/app/modules/kubernetes/apply.py),
  [reserved-runtime guard](../backend/app/modules/kubernetes/reserved.py) and
  [existing custom-resource service](../backend/app/modules/kubernetes/custom_resources.py).
- [Resource tables](../frontend/features/workloads/resource-list.tsx),
  [detail/actions](../frontend/features/workloads/resource-detail.tsx),
  [Deployment form](../frontend/features/workloads/deployment-form.tsx),
  [manifest generation](../frontend/features/workloads/deployment-manifest.ts),
  [YAML review](../frontend/features/workloads/yaml-apply.tsx) and
  [pod I/O](../frontend/features/workloads/pod-io.tsx), shared
  [provider schema form](../frontend/components/common/schema-form.tsx) and
  [CRD explorer](../frontend/features/custom-resources/explorer.tsx).
- [Architecture](architecture.md#workload-management),
  [API contract](api.md#workloads-and-resources),
  [CRD safeguards](custom-resources.md), and
  [existing workload tests](../backend/tests/test_workloads.py).

## Fourteen-step delivery plan

1. **Establish the Phase 2 acceptance checklist — complete**

   Completed December 8, 2026: [acceptance contract](phase-2-acceptance-checklist.md),
   with 56 unchecked product criteria. Source/test inspection and documentation
   checks only; no new runtime/test pass is claimed. The requirements below describe
   the delivered contract.

   Map each original item and both carryovers to current UI/backend/tests and
   concrete missing behavior. Create `documentation/phase-2-acceptance-checklist.md`.
   Define required create/read/edit/delete and controller-specific actions per kind,
   the guided-field contract, supported explorer/schema behavior and test ownership.
   Record which data is live, cached, partial, sensitive or controller-owned.

   Freeze capability boundaries before coding: a served API verb is not application
   authorization; controller ownership is not a blanket prohibition on inspection;
   and advanced-YAML fallback must not conceal a missing required common form.
   List baseline checks, disposable test prerequisites and environmental gates.

   **Done when:** every required item has a measurable acceptance test and known
   evidence owner, with optional extensions and production work identified separately.

2. **Make core resource workspaces consistent — complete**

   Completed December 8, 2026: [workspace behavior and evidence](phase-2-workspaces.md).
   P2-01a–01d verified through backend regressions and fixture browser checks for
   all ten kinds/three roles; final Linux checks and local UI/API readiness passed.
   Live Fedora workload qualification remains Step 13.

   Reconcile lists and detail dialogs for the ten resource kinds: namespace/name
   filtering, counts, loading/empty/error/forbidden/partial states, explicit refresh,
   owner links, current status and events. Carry pagination/truncation through to
   consumers and avoid implying that returned objects are an exhaustive inventory.

   Extend Phase 1's URL/identity patterns to the broader workload tables: direct
   links, reload/history, switching cluster/context and cancellation of obsolete
   reads. Missing/recreated resources must not retain cached action controls as
   though the old target still exists. Keep controller-managed ReplicaSets/Pods
   connected to the owning workload.

   **Done when:** list, detail, search and owner navigation agree on the intended
   cluster/namespace/object, with correct coverage and safe failed-target behavior.

3. **Finish shared review, edit and mutation safeguards — complete**

   Completed December 8, 2026: [mutation contract and evidence](phase-2-mutations.md).
   P2-02a–02d verified through backend authority/concurrency/race cases, UI intent/
   confirmation checks and the final Linux build. No new live Fedora mutation drill.

   Reuse and tighten the existing YAML plan/apply and action paths. Specify which
   safeguards the backend enforces and which are browser conveniences; do not
   describe a disabled Apply button as a server-enforced approval boundary.
   Invalidate a preview when text, target, namespace, context or relevant live
   identity/version changes. Where reviews carry execution authority, bind them
   server-side to actor/context, exact intent, target and expiry.

   Expose admission/validation errors, immutable-field restrictions and SSA field
   conflicts. Define an explicit field-ownership policy instead of silently forcing
   another manager's fields. Preserve status, unknown fields, finalizers and owner
   references in supported edits; avoid lossy form-to-YAML round trips. Use target
   identity/version preconditions where appropriate, especially deletes/replacements.
   Explain sequential multi-object partial outcomes; do not promise atomic rollback.

   Keep typed destructive confirmation, backend authorization/reserved-resource
   guards and value-free audit outcomes across forms, YAML and explorer routes.
   Plan API compatibility/migrations explicitly if contracts change. Reuse direct
   audited calls for current short mutations and existing orchestration for genuine
   long-running work.

   **Done when:** the same supported change has consistent review, conflict,
   authorization, audit and failure semantics regardless of its UI entry point.

4. **Complete shared container forms: Pods, Deployments and ReplicaSets — complete**

   Completed December 9, 2026: P2-03a–03d verified through builder/parser unit tests,
   backend shared-review regressions and fixture browser journeys for three roles.
   One shared form (`deployment-form.tsx`/`deployment-manifest.ts`) now creates Pods,
   Deployments and standalone ReplicaSets and edits existing ones from the detail
   dialog's **Edit form** tab. No live Fedora workload mutation; Step 13 owns that.

   Extract reusable container/pod-template inputs from the working Deployment form.
   Required common fields: name/namespace, image, labels/selectors, container ports,
   env literals and ConfigMap/Secret references, requests/limits, probes, supported
   volumes/mounts, image-pull references and basic scheduling settings. Support
   declared multi-container behavior explicitly rather than silently dropping it.

   Preserve Deployment strategy/replica/optional Service behavior. Provide direct
   Pod and standalone ReplicaSet creation where appropriate, while making
   owner-managed objects explicit and routing ordinary controller edits to their
   owner. Changes to immutable selectors or Pod fields must be refused or routed
   through an explicitly reviewed replacement, never a hidden delete/recreate.
   Advanced unsupported fields stay available through YAML without destructive
   simplification on returning to the form.

   **Done when:** all three supported common create/edit paths generate correct
   targets and manifests, preserve existing fields and share the review contract.

5. **Add StatefulSet and DaemonSet forms and lifecycle clarity — complete (live PVC evidence pending)**

   Completed December 9, 2026: P2-04a–04c verified through builder/parser/eligibility unit
   tests, backend rollout/prerequisite/review regressions and fixture browser journeys for
   three roles. The shared form now also creates and edits StatefulSets and DaemonSets;
   detail views report observed rollout, service identity and storage prerequisites.
   P2-04d needs a real bound disposable PVC and stays pending until Step 13.

   Reuse the pod-template inputs. Cover StatefulSet service identity, replicas,
   update behavior, existing claims/volume-claim templates and stable identity;
   cover DaemonSet node targeting and update behavior without a replica-count field.
   Validate selectors and expose the installed storage/scheduling prerequisites.

   Link StatefulSet identity to the headless Service configuration where needed.
   Warn about persistent data and PVC retention separately from Pod/controller
   deletion; do not imply that restarting a workload backs up or restores data.
   Preview unsupported/immutable storage changes rather than attempting automatic
   migration or claiming universal CSI behavior.

   **Done when:** each controller has a usable common form and truthful update/
   readiness/storage feedback, with persistent-data behavior explicitly tested.

6. **Add Job and CronJob forms and execution feedback — complete**

   Completed December 9, 2026: P2-05a–05d verified through builder/schedule-validation
   unit tests, backend outcome/trigger/suspend/review regressions and fixture browser
   journeys for three roles. The shared form now also creates and edits Jobs and
   CronJobs; detail views report the observed Job outcome (pending, running, succeeded,
   failed with reason, suspended), Run now links to the created Job and its CronJob
   owner, and suspend names the runs that keep going. No real Job was run.

   Cover pod templates, restart policy, completions/parallelism, retry/deadline/TTL
   settings and expected success/failure for Jobs. Add CronJob schedule validation,
   time-zone support only where served, concurrency/deadline/history settings and
   suspend/resume. Reuse trigger-now and link created Jobs back to their CronJob.

   Job pod templates are not generally mutable; distinguish edit of future
   CronJob runs from changing an existing Job. Show queued/running/completed/failed
   outcomes and delayed controller observation. Job/CronJob manifests must not be
   confused with platform workflow schedules.

   **Done when:** users can configure, trigger, observe and clean up supported batch
   workloads without a misleading successful-submit-equals-successful-job result.

7. **Complete the Service form and workload attachment — complete (live connectivity pending)**

   Completed December 9, 2026: P2-06a–06c verified through Service builder/validation unit
   tests, backend exposure/review regressions and fixture browser journeys for three roles.
   A standalone Service form (`service-form.tsx`) and the Deployment/StatefulSet companion
   Services now share one builder; edits keep the allocated cluster IP and node ports and
   refuse cluster IP changes rather than recreating. Service detail reports selected Pods,
   EndpointSlice endpoints and the assigned address, including a LoadBalancer with no
   controller; workload details list the Services selecting their Pods and offer a
   prefilled create link. P2-06d needs live selected-Pod connectivity and stays pending
   until Step 13. An authorized Level 1 live dry run against the Fedora cluster then covered
   Steps 2–7 with an owned temporary identity: reads, observed state, a lossless round trip
   of 58 live objects, and server dry runs of every form. It showed that Kubernetes'
   dry run does not check the node-port range, so the form's warning wording was corrected.
   Service names now follow the cluster version: a leading digit is allowed from 1.36.
   Nothing was applied, and cleanup left the cluster at its baseline.

   Add standalone Service creation/editing using the same builder as Deployment's
   optional Service. Cover selectors, named ports, target ports/protocols and
   ClusterIP/NodePort/LoadBalancer choices, with headless/external-name behavior
   supported or explicitly constrained by the Step 1 field contract.

   Preserve API-allocated fields, explain immutable/allocated port conflicts and
   show actual endpoint availability. A submitted Service does not prove DNS,
   external routing or load-balancer provisioning succeeded. Expose missing external
   controllers rather than installing infrastructure implicitly.

   **Done when:** standalone and Deployment-associated Services use one consistent
   review path and accurately report selector/endpoint/address outcomes.

8. **Add ConfigMap and Secret forms with safe editing — complete (live consumers pending)**

   Completed December 9, 2026: P2-07a–07c verified through builder/validation unit tests,
   backend per-key review regressions and fixture browser journeys for three roles.
   ConfigMaps and Secrets have create pages and an Edit form tab (`config-form.tsx`, on the
   pure `config-manifest.ts`). ConfigMaps take text and binary keys. Secrets cover Opaque,
   registry credentials and TLS, and other types stay in YAML. Every existing key needs an
   explicit keep, replace or delete. A Secret edit never loads values: the review endpoint
   accepts `secret_keys`, copies kept values from the live Secret inside the sealed review,
   and refuses undecided keys and vanished keys. Form edits of ConfigMaps and Secrets use a
   guarded replace: one PUT carrying the reviewed resourceVersion, so keys created by any
   tool can be replaced or deleted. The user chose this after the Level 1 live run showed
   server-side apply could not edit objects made by `POST` or `kubectl create`. Form edits
   need the `update` verb, and a Kubernetes 401/403 is now reported as a clear permission
   denial. The Secret review shows a preview with every value hidden, with no editable YAML
   or export, and entered values are cleared once applied. Immutable objects lock their data
   and type changes are refused. The final Level 1 live dry run (December 10, Kubernetes
   v1.37.2) passed with cleanup verified. P2-07d needs live consumers and stays pending
   until Step 13.

   Cover key/value and supported binary data, name/namespace, labels, immutable
   objects and clear key add/update/remove intent. Define common Secret-type fields
   (Opaque, registry credentials and TLS inputs) and validation; other types retain
   an explicit supported YAML path. No certificate issuance or registry login is
   implied by accepting a Secret manifest.

   Preserve redaction and explicit audited reveal permissions. Never submit masked
   placeholders or delete unchanged keys just because their values were withheld.
   Bind sensitive reviewed content safely and reuse encrypted storage abstractions
   if a server-held review is needed. Keep entered values transient: no browser
   storage, public audit details, error echoes, screenshots or default exports.
   Show safe/redacted previews without replacing the real submitted values with
   redaction text. Editing a key must clearly distinguish leave unchanged, replace
   and delete.

   **Done when:** common configuration and Secret changes are usable without
   accidental reveal, secret loss, placeholder overwrite or hidden key removal.

9. **Implement the generic explorer backend and policy boundary — complete**

   Completed December 10, 2026: P2-08a–08d verified through 20 API-level tests on a fake
   cluster with slow, oversized and failing sources, the full backend suite (1,526
   passed) and an authorized Level 1 live dry run on Kubernetes v1.37.2. `modules/kubernetes/explorer.py` serves a bounded catalog of every served
   top-level resource. It reports partial discovery, caches capability metadata for 60
   seconds (keyed to the connection; authorization and policy are never cached) and labels
   stale fallback. Reads are metadata-only, with an audited reveal (never Secrets). Create,
   guarded replace, merge patch and delete go through encrypted five-minute reviews, only
   for the workload-apply writable set and served, established CRD instances. Everything
   else is inspect-only with a reason, and there is no URL or subresource proxy. The
   ceilings match the acceptance contract unchanged. Reserved-runtime refusals are now
   reported as denials. The first live run found that the delete review's dry run was real,
   because Kubernetes ignores the dryRun query when a DeleteOptions body is sent; it deleted
   only the driver's own fixture. The flag now travels in the body, the test fake mirrors
   Kubernetes, and the final live run passed with cleanup verified (95 descriptors from 29
   requests, no partial sources, every review a dry run). The UI is Step 10.

   Add a bounded catalog of served groups, versions and resource types with scope,
   supported verbs and structural schema availability. Reuse `apply.Discovery` and
   existing CRD resolution rather than assuming the fixed workload registry is a
   full dynamic explorer. Define preferred/selected versions, cache age/invalidation,
   response/object/page/deadline limits and partial-discovery reporting in Step 1/9.

   Support authorized list/detail and the agreed create/edit/patch/delete paths
   through the common mutation contract. Validate group/version/resource/name and
   namespace against discovered data; do not accept arbitrary proxy URLs, status,
   scale, exec or other subresources merely because discovery lists them. Handle
   removed versions/CRDs, permission denial, nonstandard plurals and cluster scope.

   Reuse tenant scopes and cluster RBAC, reserved-runtime exclusions, CRD reveal/
   review rules and existing inspect-only restrictions (including sensitive security
   or controller resources). Treat unknown payloads/schema values as potentially
   sensitive; metadata discovery must not bypass explicit reveal or audit policy.
   Start unsupported mutations disabled with a reason, not an unrestricted API proxy.

   **Done when:** the catalog and declared dynamic operations are bounded, scoped
   and policy checked, including resources absent from the dedicated kind registry.

10. **Build the explorer UI and schema-driven editing — complete**

    Completed December 10, 2026: P2-09a–09c verified; P2-09d verified live on December 14. **Kubernetes → API explorer** lists
    the catalog with its coverage, partial sources and cache age, and supports search and
    type selection. URL identity covers the type, namespace, filter and a UID-pinned
    object, with Back/Forward history. A selection missing from the catalog is kept and
    explained, never switched. Lists load in pages up to the server ceiling, with
    distinct empty, denied, removed and last-known states. Details show owner links,
    audited reveal, and review-bound create/edit/merge-patch/delete with controller
    acknowledgement. A new audited schema endpoint returns a bounded, form-ready schema:
    CRD definitions, or built-in OpenAPI v3 with inlined references, with defaults,
    examples and CEL rules withheld. Recursive, union and free-form nodes are marked
    YAML-only. The generated form covers objects, maps, arrays, scalars, enums,
    integer-or-string, required, nullable and optional fields, and declared constraints,
    and pre-fills nothing beyond identity. It edits the manifest itself, so undescribed
    fields are kept, and it uses YAML 1.1 like the server's PyYAML. Missing or
    unavailable schemas and unsafe conversions stay in reviewed YAML with the reason.
    Evidence: 23 backend explorer tests, 16 new Vitest tests, a two-role browser fixture
    runner and green Phase 2 regressions. An authorized Level 1 live run on December 14
    executed create, edit, merge patch and delete on inert NetworkSets in the owned
    namespace, through the API and the browser form, and confirmed the live schemas fit the
    limits. It found two UI defects, both fixed: a stale resourceVersion after an executed
    change, and the create-button label plus an Unset button on fixed fields.

    Provide group/version/kind selection, cluster/namespace scope, bounded tables,
    detail/owner navigation and visible API/schema/permission coverage. Retain
    authorized selections missing from a partial catalog without silently switching
    to another group or version. Reuse Phase 1's identity/history/cancellation rules.

    Reuse applicable CRD schema guidance and shared form components. The current
    provider schema form is not a complete Kubernetes/OpenAPI form engine. Support
    declared structural types/required fields/enums/arrays/maps; identify unsupported
    schema constructs explicitly and retain a reviewed YAML fallback. Do not invent
    defaults, discard unknown fields or expose sensitive schema examples/defaults.
    Missing schema must not produce a falsely complete generated form. Keep CRD
    definition lifecycle/conversion/storage-migration controls in their existing
    workflows; this explorer must not create a bypass.

    **Done when:** a supported built-in and an already served custom resource can
    be discovered, inspected and managed through the agreed schema/YAML contract,
    with read-only/unsupported/denied actions clearly distinguished.

11. **Finish workload actions, logs, events and pod-terminal consistency — complete**

    Completed December 14, 2026: P2-10a–13d verified with API-level tests, unit tests and a
    two-role fixture browser runner (`scripts/check-phase2-operations.py`), and by a Level 1
    live run on December 14.
    Scale, restart, rollback, Run now and suspend report the generation Kubernetes accepted
    and, separately, whether the controller observed it. Autoscalers that target a workload
    are listed, and direct scaling is refused (409) or disabled while one exists or when
    autoscalers cannot be read. Run now is confirmed and carries a client run token, so a retry
    returns the same Job instead of starting a second. Logs choose exactly one regular, init or
    ephemeral container and give explicit states (not started, no previous instance,
    replaced, not running, denied, unavailable, empty). Follow is bounded (15 minutes, 16 MiB,
    16 KiB per line, 16 sessions, 4 per user), re-checks access every 30 seconds and closes the
    upstream on disconnect. Events are UID-scoped, with denied and failed sources distinct
    from empty, and no invented counts or sources. Terminals validate the Pod UID and a running
    regular container before the session opens, audit the container and Pod UID without
    contents, re-check access every 10 seconds and use distinct close codes; nothing
    reconnects automatically. Apply and review rejections name the field and an allowlisted
    reason (for example the node port range) without submitted values or raw messages. The
    Level 1 live run (owned scoped identity and namespace, UID-checked cleanup) passed. It
    verified the node-port case and fixed two defects: kubelet "log is gone" text shown as
    previous-log output, and terminal refusals that browsers could not read because they
    were sent before accept.
    Evidence: [checklist Step 11 section](phase-2-acceptance-checklist.md#step-11-completion-evidence--december-14-2026).


    Exercise scale/restart/history/rollback and CronJob trigger/suspend with the
    target controller generation and current status; ownership and HPA conflicts
    must be visible. Review/confirm the appropriate mutations using Step 3 rather
    than inventing a separate action contract.

    Reconcile current/previous/init/multi-container logs, tail/follow/timestamps and
    no-log versus unavailable states. Bound output and close streams on target,
    cluster, context or tab changes/disconnect. Events must remain tied to current
    object identity and distinguish unreadable from empty data. Verify terminal
    container selection, connection/resize/exit/reconnect errors, origin checks,
    session limits and permission enforcement; never expose cluster credentials.
    Do not promise arbitrary application logs are automatically secret-free.

    Show users why Kubernetes rejected an apply. The review and apply paths currently
    report only "Kubernetes rejected the change (validation or admission); values
    withheld". That is too little when a server dry run passes and the apply then fails.
    The Step 7 live dry run found one such case: a node port outside the cluster's range,
    which Kubernetes checks only when it allocates the port. Surface the structured,
    value-free parts of the rejection: the field path, the reason, and a safe explanation
    such as "spec.ports[0].nodePort: outside the valid node port range". Keep withholding
    submitted values and free-text messages that could echo them, especially for Secrets.

    **Done when:** supported actions and troubleshooting paths work for their
    intended object/container, terminate cleanly and respect viewer/exec boundaries,
    and a rejected apply (including an out-of-range node port that passed its dry run)
    tells the user which field failed and why, without revealing submitted values.

12. **Add targeted automated acceptance coverage**

    Map every criterion to existing/new parser/builder/service/API/UI tests. Focus
    on common-form round trips, unknown-field retention, immutable/concurrent edits,
    ownership, admission/conflict errors, partial multi-object results, sensitive
    values, discovery limits/version changes, authorization and stream cleanup.

    Use actual API authorization across organizations/projects and server-denied
    viewer writes/exec/reveal, not only hidden buttons. Test namespace and same-name
    target changes, obsolete previews/reads and keyboard/mobile usability. Reuse
    Phase 1 tests and maintain a fixture UI runner for repeatable negative cases;
    do not treat fixture transport success as a live workload qualification.

    **Done when:** meaningful automated coverage maps to every required acceptance
    group and relevant backend/frontend/static/build checks pass.

    Completed December 14, 2026: P2-14a–14b verified.
    [phase-2-automated-acceptance.md](phase-2-automated-acceptance.md) maps all 56
    criteria to named backend tests, frontend test titles and browser checks, with the
    open live gates. A test fails if any reference stops resolving.
    `backend/tests/test_phase2_acceptance.py` checks every workload and explorer route with
    real principals across two projects and two organizations (404 and no Kubernetes
    request from another scope) and for viewer, operator and platform-admin (viewer
    writes, reveal and terminal refused before Kubernetes). A route table that must equal
    the served routes keeps new routes from bypassing it.
    `scripts/check-phase2-acceptance.py` runs the four fixture browser runners for all three
    roles. No application code changed. The focused backend tests (270), static checks,
    frontend checks and the browser runners passed.
    Evidence: [checklist Step 12 section](phase-2-acceptance-checklist.md#step-12-completion-evidence--december-14-2026).

13. **Run isolated live workload validation and cleanup**

    Preflight local management services, both Fedora nodes, existing operations/
    sessions, storage prerequisites and backup pause state. Use owned disposable
    namespaces/resources with labels and UID-guarded cleanup; preserve the original
    platform, monitoring, networking and unrelated workloads. Assess VM headroom
    and choose bounded fixtures/images before applying anything.

    As administrator/operator/viewer, exercise form→review/dry run→apply, read/edit,
    scale/restart/rollback where supported, batch execution, Service endpoints,
    configuration/Secret behavior, logs/events/terminal and explorer paths. Test
    negative access/conflict cases with fixtures when disrupting the live cluster
    would be inappropriate. Never use production values or print Secret contents.

    StatefulSet claim behavior requires an isolated suitable storage fixture; do
    not present emptyDir as PVC persistence evidence. If a required environment
    fixture cannot be supplied, leave that acceptance item open. This is not a
    Velero restore or CSI/HA qualification campaign.

    Confirm workload outcomes rather than only HTTP acceptance, remove owned test
    workloads/PVCs/data as explicitly scoped, stop streams/sessions, and verify
    original workload/credential/settings health and paused backups afterward.

    **Done when:** the supported live journeys pass and cleanup/postflight restores
    the environment, with environmental gaps or simulations recorded honestly.

    Completed December 14, 2026: P2-04d, P2-06d, P2-07d and P2-14c verified (55 of 56).
    An isolated live run through the platform API, terminals and UI ran in an owned
    namespace under an owned namespace-scoped identity. It covered:
    - create, read, edit and confirmed delete of all ten kinds, using the real form builders;
    - batch apply, rollout and rollback, scale and restart, Run now and suspend;
    - live Service connectivity (selected Pods, no-endpoint and ExternalName);
    - ConfigMap/Secret consumers seeing form edits;
    - logs, events and terminals, plus explorer changes on an inert NetworkSet;
    - viewer denials.

    By Thomas's decision, StatefulSet persistence used a claim pre-bound to a disposable
    64Mi hostPath PersistentVolume. That is a real bound PVC, not CSI or dynamic-provisioning
    evidence. Cleanup used UID checks and restored the 17 baseline Pods, the original
    volumes, the connection and the paused schedules. The five empty host directories left
    on tsnode1 were later removed by Thomas. A repeat run (run 6) passed on the first attempt.

    The run found two real defects, and both are fixed with regression tests. Reviewed Pods
    with the default token mount, and reviewed Jobs, could never be applied, because each
    dry run regenerates the admission token volume name or the Job UID. The drift check now
    normalizes only those values.
    Evidence: [checklist Step 13 section](phase-2-acceptance-checklist.md#step-13-completion-evidence--december-14-2026).

14. **Close Phase 2 in documentation**

    Publish the final requirement/evidence matrix, supported resource/form/schema
    and mutation contracts, user instructions and explicit limits. Reconcile README,
    roadmap, loose ends and agent handoff; distinguish dedicated forms, schema forms,
    YAML-only advanced fields and unsupported operations.

    Mark Phase 2 complete only when no required item remains open. Any agreed scope
    change must be explicit, not a silent conversion of unfinished required work
    into an optional extension. Production release gates remain separately owned.

    **Done when:** Phase 2 has a reviewable closure record comparable to Phase 1's,
    with implemented behavior, evidence and remaining outside-phase work unambiguous.

    Completed December 14, 2026: P2-14d verified (56 of 56); Phase 2 is closed.
    [phase-2-closure.md](phase-2-closure.md) contains:
    - the requirement/evidence matrix for all fourteen groups;
    - the retained evidence;
    - the supported contract: dedicated forms, schema-generated forms, YAML-only advanced
      fields, explorer eligibility and unsupported operations, plus limits and authorization;
    - usage steps;
    - the work that remains outside Phase 2.

    README, loose ends, AGENTS, STATUS, the checklist and the automated map were reconciled.
    Two stale in-app Help statements were corrected, and Help was regenerated with
    `scripts/generate-help-guide.py`: the API explorer is no longer described as missing, and
    the persistence note no longer points to a future step. No other application code
    changed. No required item was deferred, and nothing is described as production, HA or
    CSI qualification.
    Evidence: [checklist Step 14 section](phase-2-acceptance-checklist.md#step-14-completion-evidence--december-14-2026).

## Boundaries and checkpoints

Step 1 is complete through the linked acceptance contract; creating the earlier
planning document alone did not complete that step. Steps 2–3 establish shared read/write behavior before expanding entry
points. Steps 4–8 deliver forms one family at a time. Steps 9–10 deliver discovery
and the generic workspace; reuse safe foundations, not a second resource stack.
Steps 11–14 complete existing troubleshooting/actions, coverage, live validation
and closure. Record evidence and remaining work after each authorized step.

Required common forms and dynamic supported actions are enumerated in the Step 1
acceptance contract.
Arbitrary bespoke operator wizards, full support for every OpenAPI construct,
plugin installation, new provider/distribution engines, workload auto-remediation,
new GitOps/Helm capabilities, CRD conversion changes, persistent writable Command
Center profiles, external notifications and backup/restore certification are not
added to Phase 2 by this plan. Existing implementations in those areas must keep
working and keep their own safeguards.

No existing production-readiness finding is closed by Phase 2 functionality.
Independent backup replication stays deferred and the validated monitoring backup
schedule stays paused. Thomas subsequently authorized Step 2 implementation and validation. It changed
shared read workspaces and reloaded the local test UI/idle API; it did not authorize
managed workload/host/access changes, a live drill, commit or push. Step 4 was subsequently authorized and completed without a live drill, then committed to branch `claude` on instruction. Step 5 was authorized and completed without a live drill, then committed to branch `claude` on instruction. Step 6 was authorized and completed without a live drill, then committed to branch `claude` on instruction. Step 7 was authorized and completed, then verified by an authorized Level 1 live dry run (Steps 2–7, nothing applied) and committed to branch `claude` on instruction (P2-06d live connectivity waits for Step 13). Step 8 was authorized and completed, then committed to branch `claude` on instruction. A later authorized Level 1 live dry run led to the guarded replace for ConfigMap/Secret form edits; that follow-up (Step 8b) was committed to branch `claude` on instruction (P2-07d live consumers wait for Step 13). Step 9 was authorized and completed (the explorer backend; no UI yet), then verified by an authorized Level 1 live dry run (nothing applied outside the owned temporary namespace) and committed to branch `claude` on instruction. Step 10 was authorized and completed (explorer UI and schema-driven editing), then verified by an authorized Level 1 live run that executed explorer changes on inert NetworkSets in the owned namespace, and committed and pushed to branch `claude` on instruction. Step 11 was authorized and completed (actions, logs, events, terminals and value-free apply rejections), then verified by an authorized Level 1 live run in an owned temporary namespace (which found and fixed two defects), and committed and pushed to branch `claude` on instruction. Step 12 was authorized and completed (criterion map, route-wide authorization tests and a combined browser runner; no application change, no live run), and committed and pushed to branch `claude` on instruction. Step 13 was authorized and completed (isolated live workload validation with a disposable hostPath PersistentVolume; two drift-check defects found and fixed), and committed and pushed to branch `claude` on instruction. Step 14 was authorized and completed (closure record; Phase 2 closed), and committed and pushed to branch `claude` on instruction. Await Thomas's instruction before any further work.
