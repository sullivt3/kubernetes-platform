# Nodes, namespaces, Pods and cluster details

Phase 1 Step 4 completes the inventory consistency contract. These views read
Kubernetes objects visible to the platform's saved connection. Ordinary inventory
continues to exclude reserved Command Center runtime resources.

## Counts and coverage

Every current inventory view shows its latest read time and a Refresh action.
Read times continue aging when polling pauses. A view is a bounded observation,
not an atomic transaction across all Kubernetes resource kinds. The cluster
overview can show an earlier stored observation; separate views can legitimately
have different read times.

| View | Count meaning | Incomplete or unavailable source |
|---|---|---|
| Nodes | Active returned Pods, excluding Succeeded/Failed Pods; CPU/memory requests follow the same active set. Capacity and allocatable values come from the Node. | Node and Pod truncation are retained in coverage. A partial Pod rollup is a lower bound. Missing/denied metrics leave node facts and requests readable with measured usage unavailable. |
| Node detail | Selected Node, all returned Pods on that node, conditions, taints, labels and related events. | Pod truncation, unavailable metrics and limited/unavailable events are explicit. Missing/deleted Nodes show an error and cannot retain stale action controls. |
| Namespaces | All returned Pod phases in that namespace, with phase and problem counts. | Namespace truncation and Pod-rollup truncation are independently reported. No returned rows and an unreadable inventory have different states. |
| Pods | Returned Pods matching namespace, node and optional problem filters. | Truncation remains visible even if client-side problem filtering yields no rows. Invalid namespace/node filters fail safely; Clear filters recovers the selection. |
| Topology | One Pod collection read is reused for node rollups, tiles and unmapped/unscheduled groups. Headers count active Pods; tiles include all phases. | Node/Pod limits propagate. Pods assigned to nodes absent from the returned inventory appear in an explicit unmapped group. Nodes and Pods remain separate Kubernetes reads. |
| Events | Namespace-scoped and optionally warning-only events, sorted by latest observation. | Both the underlying enumeration cap and the displayed event limit count as incomplete coverage. Node/Pod detail identifies event-read failure separately from an empty event list. |

The number `0` in a truncated rollup means zero matching objects were observed in
that returned subset, not proof that no objects exist. An unavailable metrics API
does not make otherwise complete Node/Pod counts incomplete, but overall coverage
remains partial and identifies metrics as the missing source. Node and Pod detail
event selectors include object UID when available, so events from an older object
with the same name do not become the current object's history.

Deeper utilization aggregation, missing metric samples and measurement-age
qualification were subsequently completed in [Step 5](dashboard-utilization.md).
Neither step installs metrics-server, changes resource scheduling or creates
workload forms.

## Navigation and selection

- Cluster-detail tabs are URL-backed and support browser history. Direct URLs,
  reload and filter changes retain the explicit cluster/resource identity.
- Namespace names open that cluster's Pod tab filtered to the namespace. Pod
  names open the existing resource-detail dialog; Pod node links open the correct
  Node. Topology tiles and node-related Pod rows use the same pinned links.
- Node names are buttons that work with keyboard activation. Node detail and
  resource detail offer explicit refresh; deleted/failed targets show an error
  instead of retaining cached details and mutation controls as current.
- Namespace, node, problem and warning filters live in the URL. A selected option
  absent from a truncated option list remains labelled as not listed; it is not
  silently broadened to all namespaces. Option-read failures are visible.
- A filter URL on a standalone scoped page records its cluster owner. Filters
  from another selected cluster cannot be reused or resurrected by the next edit.
- Authorized direct cluster URLs synchronize the top-bar cluster selector.
  Switching clusters on a detail page navigates to the new cluster, retains the
  selected tab, and clears incompatible resource filters/dialogs. Scoped children
  remount by cluster ID, and obsolete reads use cancellation signals.
- Organization/project switching clears selected-cluster storage and reloads the
  application to discard query/router state. A changed user/context/permission
  signature discovered by the existing account refresh also requests a reload;
  this uses the account refresh cadence, not an instantaneous cross-tab guarantee.

Application roles and server tenant checks remain authoritative. Viewer mutation
controls stay hidden or disabled according to the existing feature policy. Pod
logs, terminal, deletion and workload mutation implementations are reused; this
step adds navigation to them without broadening permissions.

## API compatibility

`GET /clusters/{id}/nodes`, `/namespaces` and `/events` keep their existing array
response by default. Set `include_coverage=true` for:

```json
{
  "items": [],
  "truncated": false,
  "coverage": {
    "observed_at": "2026-12-07T12:00:00+00:00",
    "partial": false,
    "sources": { "pods": { "state": "complete", "truncated": false } }
  }
}
```

The shape above illustrates the envelope; each endpoint includes its actual
sources. Source states identify complete/partial enumeration or optional-source
availability/refusal. Legacy array callers can inspect `X-Inventory-Truncated`
and JSON `X-Inventory-Coverage` headers; Node/namespace rows also carry rollup
coverage. The UI requests envelopes while its existing shared hooks continue
exposing arrays to other feature consumers.

Pod collections retain their existing `{items, truncated}` fields and add
`coverage`. Node detail adds `coverage`; topology adds `coverage` and `unmapped`.
Resource detail adds event coverage. Health summaries now retain
`nodes_truncated` as well as `pods_truncated`, so incomplete node enumeration
cannot appear as complete health coverage.

Node, namespace, Pod, event and topology reads use explicit no-store headers and
bounded health transports for live enumeration. Core inventory errors remain errors; optional
metrics/events can be unavailable without concealing otherwise readable details.
The reserved-resource adapter enforces response limits while preserving custom
transport compatibility and its existing resource guards.

See the [Phase 1 acceptance checklist](phase-1-acceptance-checklist.md) for the
completed checks, live-versus-controlled validation boundaries and remaining work.
