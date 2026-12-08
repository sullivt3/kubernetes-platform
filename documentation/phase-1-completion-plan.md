# Phase 1 completion plan

Recorded December 7; closed December 8, 2026. **Status: all ten steps complete.**
See the [final Phase 1 scope/evidence/usage record](phase-1-closure.md).
Step 1's inspection/documentation deliverable is the
[Phase 1 acceptance checklist](phase-1-acceptance-checklist.md), including source/
test mapping, supported connection methods, gaps and measurable completion criteria.
Thomas subsequently authorized Steps 2–10, implemented and validated below.
Phase 1 is functionally closed. Await authorization before any next workstream;
preserve the existing implementation, environment and qualification limits.

The plan has **10 focused steps to close Phase 1 completely**. Most of its
foundation already exists; the work is finishing missing functionality, correcting
incomplete data handling, and proving the existing flows work together.

The original Phase 1 covers the dashboard, cluster registration/connectivity,
health, nodes, namespaces, pods, utilization, and cluster detail pages. This plan
also includes **global resource search** as an explicit carryover from the original
UI requirements. The original nine core items are:

- Build the dashboard.
- Implement cluster registration.
- Connect to existing Kubernetes clusters.
- Retrieve cluster health.
- Retrieve nodes.
- Retrieve namespaces.
- Retrieve pods.
- Display resource utilization.
- Build cluster detail pages.

## Ten-step delivery plan

1. **Establish the Phase 1 acceptance checklist**

   **Completed December 7, 2026 — documentation/inspection only.** See the
   [checklist and Step 1 completion record](phase-1-acceptance-checklist.md).

   Map each original requirement to its existing UI, backend implementation,
   tests, and remaining gaps. Define supported connection/authentication methods
   and what “complete” means for each item.

   **Done when:** every requirement has a concrete acceptance test, with optional
   extensions separated from required work.

2. **Finish the cluster registration and connection experience**

   **Completed December 7, 2026.** Input/context validation, stale inspection
   handling, size limits, usable credential replacement, cache invalidation and
   connection/session/operation guards are covered. Normal unregister preserves
   shared credentials still in use. See the [registration guide](cluster-registration.md)
   and [Step 2 evidence](phase-1-acceptance-checklist.md#step-2-completion-record).
   Validation: 194 backend regressions, Ruff/Mypy, frontend type/lint/53 tests/
   production build, and bounded administrator/operator/viewer browser checks on
   temporary Fedora registrations. Fixtures and test access were removed; the
   original connection and two Ready nodes/17 healthy active pods were preserved.

   Review import through pasted/file-loaded kubeconfig, context selection,
   validation, encrypted storage, connection testing, address overrides,
   reconnecting, and unregistering. Verify the supported credential-update path
   and make connection failures understandable.

   Cover invalid configuration, rejected credentials, TLS failures, unreachable
   endpoints, duplicate registration behavior, and permission restrictions.

   **Done when:** users can connect, troubleshoot, update supported connection
   settings, and safely unregister a cluster without exposing credentials or
   changing the cluster itself.

3. **Make health and freshness reporting reliable**

   **Completed December 7, 2026.** Shared observation metadata distinguishes
   current/stale/unknown/unavailable health; cached browser data ages without a
   successful refresh. Saved/live source labels, last-known/error handling,
   optional-source coverage and bounded reads are implemented. Health saves
   preserve concurrent lifecycle transitions and reject results from superseded
   connections. See [cluster health](cluster-health.md) and the
   [Step 3 evidence](phase-1-acceptance-checklist.md#step-3-completion-record).
   Validation: 149 backend regressions, Ruff/Mypy, frontend type/lint/57 tests/
   production build, controlled-clock browser checks and real unreachable-fixture
   recovery with the original Fedora cluster preserved. Step 4 was subsequently
   authorized and completed below.

   Clearly distinguish current observations, stale observations, unavailable
   data, authentication failures, and network failures. Ensure an unreachable
   cluster does not delay other cluster views or make the platform unusable.

   Stored health currently retains earlier observations after failures; ensure
   those old figures cannot look like current healthy data.

   **Done when:** every health display communicates its source, age, and
   limitations accurately.

4. **Complete node, namespace, pod, and cluster-detail consistency**

   **Completed December 7, 2026.** Node/namespace/Pod/event limits reach rollups,
   API compatibility headers/envelopes and UI coverage notices. Missing metrics
   and detail events do not hide readable node/object facts. Topology reuses its
   Pod snapshot; count scopes are labelled. Tabs/filters/deep links, cluster and
   context changes, refresh, missing targets and obsolete responses are covered.
   See [inventory behavior](cluster-inventory.md) and the
   [Step 4 evidence](phase-1-acceptance-checklist.md#step-4-completion-record).
   Validation: 191 backend regressions plus 13 overlapping final inventory cases,
   Ruff/Mypy, frontend type/lint/61 tests/production build, and bounded Fedora/
   browser checks. Step 5 was subsequently authorized and completed below;
   broader search is still pending.

   Verify namespace/node filtering, selection changes, refresh behavior, counts,
   events, and navigation between related views.

   Correct incomplete-list handling: some node and namespace rollups currently
   discard truncation information. Partial inventories must not produce
   apparently complete totals.

   **Done when:** lists and summaries agree, or explicitly explain why their
   coverage differs.

5. **Finish the dashboard and utilization presentation**

   **Completed December 7, 2026.** Added registered-machine SSH health, current
   workload coverage, authorized audit activity, active/recent operations and
   selected-cluster measured filesystem utilization. CPU/memory views distinguish
   actual usage, requests, allocatable resources and capacity; missing/stale/
   invalid/partial measurements never become fabricated zeroes or complete totals.
   Cached observations age visibly, and optional sources remain independent.
   See [dashboard behavior](dashboard-utilization.md) and the
   [Step 5 evidence](phase-1-acceptance-checklist.md#step-5-completion-record).
   Validation: 151 backend regressions, 64 overlapping utilization cases and 24
   final overlapping storage/utilization cases; Ruff/Mypy; frontend type/lint/
   65 tests/production build; read-only Fedora and controlled browser checks.
   The real configured Prometheus query returned usable filesystem series.
   Steps 6–10 remain unstarted; no resource-search implementation or production
   qualification is implied.

   Reconcile the dashboard with the original overview requirements:
   cluster/infrastructure health, running workloads, alerts, recent activity,
   active operations, and resource utilization.

   Reuse existing infrastructure and monitoring data. Clearly distinguish actual
   CPU/memory usage from resource requests and capacity. Show storage utilization
   only where an appropriate source exists; missing data must remain visibly
   unavailable.

   **Done when:** dashboard figures are useful, traceable, and accurately labelled
   across healthy, empty, stale, and partially unavailable environments.

6. **Implement the resource-search backend**

   **Completed December 7, 2026.** Added the authenticated metadata-only
   `GET /search/resources` API for all seven entity types, selected registration
   or authorized organization/project scope, stable identities/ranking, fixed
   limits and source-specific partial coverage. Slow or rejected cluster sources
   retain independent results; bounded process admission avoids an unbounded
   executor queue. Existing credentials/reads and reserved-runtime filtering
   remain authoritative. See [resource search](resource-search.md) and the
   [Step 6 evidence](phase-1-acceptance-checklist.md#step-6-completion-record).
   Backend tests and real Fedora checks establish API behavior; the existing
   search dialog was still pages/operations only at this stage; Step 7 is completed
   below. No frontend work,
   schema migration or dependency change was needed.

   Support the originally requested searchable entities:

   - Clusters and registered infrastructure.
   - Nodes, pods, Deployments, namespaces, and Services.

   Use existing inventories and Kubernetes read APIs. Define selected-cluster and
   broader authorized-cluster search behavior, result limits, deadlines, bounded
   concurrency, and partial-result reporting.

   Enforce organization/project permissions and existing restrictions on reserved
   session resources. Search resource metadata rather than Secret values or
   arbitrary resource contents.

   **Done when:** search returns relevant, authorized results without letting a
   slow cluster stall the whole request.

7. **Complete global search and result navigation**

   **Completed December 7, 2026.** Existing pages/recent operations remain
   immediate; resource requests use a 300 ms debounce, explicit selected/broader
   scope, type controls, cancellation and grouped identity/status results.
   Coverage/limits, pending/empty/errors and retry are distinct. Destination
   routes pin machine UUID or cluster/kind/namespace/name/UID, reuse detail views
   and reject replaced targets without exposing their controls. Top-bar selection,
   reload and missing targets preserve scope. See [global search](global-search.md)
   and the [Step 7 evidence](phase-1-acceptance-checklist.md#step-7-completion-record).
   Validation: 60 backend search/inventory/workload tests, 71 frontend tests,
   type/lint/build/Ruff/Mypy and read-only Fedora/controlled browser checks.
   Steps 8–10 remain unstarted; broader Phase 1 qualification is still pending.

   Extend the existing search dialog while preserving page and recent-operation
   results. Add grouped resource results showing type, cluster, namespace, and
   relevant status.

   Include keyboard navigation, debounced requests, loading/error/partial-result
   states, and cancellation of obsolete requests. Selecting a result must open
   the correct cluster and resource—even when another cluster was previously
   selected.

   Remove the current misleading message suggesting connected resources already
   become searchable.

   **Done when:** users can find a resource and reliably reach its details using
   either keyboard or mouse.

8. **Add targeted automated acceptance coverage**

   **Completed December 7, 2026.** Mapped all acceptance groups to their existing
   automated evidence and added real OIDC/API tests across two organizations and
   two projects, direct-ID isolation before transport, viewer/operator permissions,
   namespace search refusal/recovery and complete empty results. Added a maintained
   fixture-based UI runner for three roles, debounce/cancellation/context changes,
   partial/error/retry states, pinned keyboard navigation and replaced/deleted
   targets. A new cross-group limit test found and fixed reliance on the backend
   for the overall 50-result UI cap. See [automated acceptance](phase-1-automated-acceptance.md)
   and [Step 8 evidence](phase-1-acceptance-checklist.md#step-8-completion-record).
   Fresh verification: 247 backend cases, Ruff/format/Mypy, 72 frontend tests,
   type/lint/production build and the maintained UI runner. Step 9's real Fedora
   import/connection/failure-isolation qualification has not started.

   Test the completed Phase 1 flows, concentrating on meaningful boundaries:

   - Cross-organization/project isolation and viewer/operator permissions.
   - Connection failures, missing metrics, stale observations, and partial inventories.
   - Search limits, timeouts, context changes, and correct navigation.
   - Empty states and failure recovery.

   **Done when:** the acceptance checklist is covered and relevant
   backend/frontend checks pass.

9. **Run live end-to-end validation**

   **Completed December 8, 2026.** Administrator certificate paste import and
   operator read-only token file import succeeded as disposable registrations
   through a verified TLS pass-through endpoint. Four real worker operations
   covered import and reconnect. Administrator/operator/viewer live reads,
   overview/utilization/search/navigation, namespace/Pod filters, refresh/reload,
   events/topology and mobile checks passed. Stopping only the temporary relay
   produced unavailable/last-known views while direct original access, platform
   readiness and partial search remained usable; restoring it recovered both
   registrations. Fixtures, credentials, owned RBAC and relay were removed.
   Original settings and active Pod identities were preserved; two Ready nodes/
   17 healthy active Pods and paused backups verified. See
   [live evidence and limits](phase-1-live-validation.md). Metrics-server was
   unavailable; measured filesystem data and honest CPU/memory fallback passed.
   No application change or broader production/HA approval. Step 10 was subsequently
   completed below.

   Validate the complete experience against Fedora using administrator, operator,
   and viewer accounts. Exercise registration, dashboard observations, resource
   views, utilization, search, and navigation.

   Use disposable registrations and isolated fixtures where necessary. Simulate
   connectivity failures through a temporary forwarding endpoint, preserving
   the original registration and node networking.

   **Done when:** the real browser/API/worker flows pass, fixtures are removed,
   and the environment returns to its original healthy state.

10. **Close Phase 1 in the documentation**

    **Completed December 8, 2026.** All 39 acceptance criteria reviewed and
    linked to implementation, automated and live/fixture evidence. Published the
    [completed requirement matrix, supported behavior, limits and usage](phase-1-closure.md).
    Reconciled current checklist/roadmap/guides/README/handoff; dated historical
    entries remain explicitly historical. No required Phase 1 feature is deferred.
    This closes functional Phase 1, not production hardening or HA/provider/storage
    qualification. No new suite/drill or application change was necessary; only
    documentation consistency checks ran. Further work needs Thomas's instruction.

    Publish the completed requirement/evidence matrix, supported behavior,
    remaining explicit limitations, and usage instructions. Update the roadmap
    and handoff, removing stale statements about functionality that has now been
    completed.

    **Done when:** Phase 1 can be marked complete with supporting evidence,
    without implying that production hardening or every provider integration
    is finished.

## Boundaries and checkpoints

**The largest new feature is Steps 6–7: resource search.** Steps 2–5 are primarily
completion and consistency work around existing functionality. These are ten
focused delivery steps, not a promise to finish in ten tool calls or a single
session. Record implementation, checks, evidence and remaining work at each
checkpoint when work is later authorized.

This plan excludes new workload-creation forms, provider implementations, CSI
installers, production deployment packaging, and HA certification. Those remain
separate workstreams. It does not authorize changes to host networking, production
systems, backup schedules or archive destinations, or committing/pushing changes.

The [Phases 1–8 loose-ends table](phases-1-8-loose-ends.md) gives the broader
functional context. The [production readiness review](production-readiness-review.md)
remains authoritative for unresolved dependency findings and release gates.
Completing this plan does not by itself grant production approval. Independent
repository replication remains deferred and the monitoring backup schedule stays
paused until Thomas directs otherwise.
